"""MCP over HTTPS: POST /mcp on each app's own host, read-only, off unless MCP_ENABLED=1.

A planet offers tools by having a `mcp_server` module. Stateless with plain JSON replies: no sessions to keep, and a
restart loses nothing. The session managers start in the app's lifespan and are new on every start, because the SDK
allows one start per manager."""
import importlib
import importlib.util
import math
from contextlib import AsyncExitStack, asynccontextmanager

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from web.ratelimit import RateLimiter
from web.security import client_ip

MAX_BODY = 600_000


def _servers(app, settings) -> dict:
    """planet -> MCP server object, for the enabled planets that have one."""
    found = {}
    for planet in settings.enabled_planets:
        if importlib.util.find_spec(planet) and importlib.util.find_spec(f"{planet}.mcp_server"):
            build = importlib.import_module(f"{planet}.mcp_server").build_server
            found[planet] = build(app.state.radar_data) if planet == "radar" else build()
    return found


def wire(app, settings) -> None:
    """Add the route. `lifespan` below must be the app's lifespan."""
    app.state.mcp_servers = lambda: _servers(app, settings)
    app.state.mcp_managers = {}
    app.state.mcp_limiter = RateLimiter(per_minute=60, burst=20)
    # A class instance is served as a raw ASGI app; app.mount would answer /mcp with a redirect to http:// behind the proxy.
    app.router.routes.append(Route("/mcp", _Endpoint(app, settings), methods=["POST"]))


@asynccontextmanager
async def lifespan(app):
    from mcp.server.transport_security import TransportSecuritySettings
    hosts = app.state.settings.hosts
    async with AsyncExitStack() as stack:
        for planet, server in app.state.mcp_servers().items():
            server.streamable_http_app(stateless_http=True, json_response=True, max_request_body_size=MAX_BODY,
                                       transport_security=TransportSecuritySettings(
                                           allowed_hosts=[hosts[planet], f"{hosts[planet]}:*"], allowed_origins=[]))
            await stack.enter_async_context(server.session_manager.run())
            app.state.mcp_managers[planet] = server.session_manager
        yield
        app.state.mcp_managers.clear()


class _Endpoint:
    def __init__(self, app, settings):
        self.app, self.settings = app, settings

    async def __call__(self, scope, receive, send) -> None:
        request = Request(scope)
        manager = self.app.state.mcp_managers.get(request.state.planet)
        wait = self.app.state.mcp_limiter.check(client_ip(request, self.settings.trust_proxy)) if manager else 0
        if manager is None:
            await JSONResponse({"error": "this app has no MCP server"}, status_code=404)(scope, receive, send)
        elif wait > 0:
            await JSONResponse({"error": "rate limited"}, status_code=429,
                               headers={"Retry-After": str(math.ceil(wait))})(scope, receive, send)
        else:
            await manager.handle_request(scope, receive, send)
