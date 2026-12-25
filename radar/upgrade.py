"""The data behind upgrade.json: per tracked package, the versions Radar has API data for, the diffs between them,
advisories with the known versions they affect, and migration snippets from published digests. No model involved."""
import json

from radar.affected import alias_groups, closed, evaluate, fixed_versions, for_package
from radar.changes import api_changes
from radar.distinct import distinct
from radar.versions import sorted_stable

MAX_ADVISORIES = 100
MAX_MIGRATIONS = 10


def _diff(step: dict) -> dict:
    """One release step with every name in it: the reader searches these lists for names their own code uses."""
    out = {k: [{"symbol": c["symbol"], "detail": c["detail"]} for c in step[k]] for k in ("breaking", "deprecations")}
    counts = {**{k: len(v) for k, v in out.items()}, "changes": len(distinct(out["breaking"]))}
    return {"from": step["from"], "to": step["to"], **out, "counts": counts}


def _migrations(digests: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for digest in digests:
        for cluster in digest.get("clusters") or []:
            if not isinstance(cluster, dict):
                continue
            migration = (cluster.get("synthesis") or {}).get("migration") if isinstance(cluster.get("synthesis"), dict) else None
            facts = cluster.get("facts") if isinstance(cluster.get("facts"), dict) else {}
            if not isinstance(migration, dict):
                continue
            for fact in facts.get("api_breaking") or []:
                if isinstance(fact, dict) and fact.get("package"):
                    out.setdefault(fact["package"], []).append({
                        "from": fact.get("from"), "to": fact.get("to"), "title": cluster.get("title"),
                        "date": digest.get("date"), "cluster": cluster.get("id"), "language": migration.get("language"),
                        "before": migration.get("before"), "after": migration.get("after")})
    return {k: sorted(v, key=lambda m: (m["date"] or "", m["cluster"] or ""), reverse=True)[:MAX_MIGRATIONS] for k, v in out.items()}


def upgrade_facts(conn, now: float, digests: list[dict], api: dict | None = None) -> dict:
    """`api` is api_changes()["packages"] when the caller already has it. The steps come from there and not from the stored
    diffs: those are cut at 100 names and start with the first release after collection began."""
    api = api_changes(conn, now)["packages"] if api is None else api
    versions: dict[str, list[str]] = {}
    for r in conn.execute("SELECT ecosystem, package, version FROM radar_api_snapshots"):
        versions.setdefault(f"{r['ecosystem']}:{r['package']}", []).append(r["version"])
    migrations = _migrations(digests)
    packages = {}
    for key, found in sorted(versions.items()):
        ecosystem, _, name = key.partition(":")
        stable = sorted_stable(ecosystem, found) if key in api else []       # unreadable snapshots: say "no data", never "no change"
        diffs = [_diff(step) for step in (api.get(key) or {}).get("steps") or []]
        rows = conn.execute("SELECT id, severity, summary, published, affected, aliases FROM radar_advisories WHERE package=? "
                            "ORDER BY published DESC, id", (key,)).fetchall()
        groups = alias_groups(rows)
        advisories = []
        for group in groups[:MAX_ADVISORIES]:
            lead = sorted(group, key=lambda r: (not r["id"].startswith("GHSA-"), -(r["published"] or 0), r["id"]))[0]
            affected = [e for r in group for e in for_package(json.loads(r["affected"]), ecosystem, name)]
            states = {v: evaluate(ecosystem, v, affected) for v in stable}
            advisories.append({"id": lead["id"], "severity": lead["severity"], "summary": lead["summary"],
                               "published": lead["published"],
                               "affected_versions": [v for v in stable if states[v] == "affected"],
                               "undetermined_versions": [v for v in stable if states[v] == "undetermined"],
                               "closed": closed(affected, ecosystem), "fixed_in": fixed_versions(affected, ecosystem)})
        packages[key] = {"ecosystem": ecosystem, "name": name, "versions": stable, "latest_stable": stable[-1] if stable else None,
                         "diffs": diffs, "advisories": advisories, "advisories_omitted": max(0, len(groups) - MAX_ADVISORIES),
                         "migrations": migrations.get(key, [])}
    return {"generated_at": now, "packages": packages}
