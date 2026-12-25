"""The console's view into the runs, prompts and models of this app (core.control.runs, .prompts, .tryout). Same guard as
web.control: the console's token over the internal network, a 404 for anyone else."""
import time
from contextlib import contextmanager

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from core.control import prompts, runs, store, tryout
from core.db import connect
from web.control import _clash, _guard

router = APIRouter()


class Mark(BaseModel):
    mark: str = ""
    note: str = ""


class Case(BaseModel):
    note: str = ""
    own: bool = False


class Again(BaseModel):
    ref: str = ""
    case: int = 0
    models: dict[str, str] = {}
    prompts: dict[str, int] = {}


class Try(BaseModel):
    prompt: str
    text: str
    note: str = ""


class Live(BaseModel):
    prompt: str
    version: int
    note: str = ""


class ModelTest(BaseModel):
    prefix: str
    model: str
    label: str = ""
    usd_in: float = 0.0
    usd_out: float = 0.0


def _views(request: Request) -> list[dict]:
    return getattr(request.app.state, "control_views", [])


@contextmanager
def _open(request: Request):
    """The database, with the owner's mistakes (ValueError) as a 400 that says what to do."""
    _guard(request)
    conn = connect(request.app.state.settings.db_path)
    try:
        runs.ensure(conn)
        yield conn
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    finally:
        conn.close()


def _item(request: Request, prefix: str) -> dict:
    found = next((v for v in _views(request) if v["prefix"] == prefix), None)
    if found is None:
        raise HTTPException(404)
    return found


def _maker(request: Request, conn, item: dict):
    cfg = item["store"].effective_config(conn, getattr(request.app.state, item["config_attr"]))
    if not cfg.api_key:
        raise ValueError("this app has no OpenRouter key")
    return tryout.factory(request.app, item, cfg), cfg.prices


@router.get("/internal/runs")
def listing(request: Request):
    with _open(request) as conn:
        return {"agents": [runs.listing(conn, v) for v in _views(request)]}


@router.get("/internal/runs/{prefix}/{ref}")
def detail(request: Request, prefix: str, ref: str):
    with _open(request) as conn:
        return runs.detail(conn, _item(request, prefix), ref)


@router.post("/internal/runs/{prefix}/{ref}/mark")
def mark(request: Request, prefix: str, ref: str, body: Mark):
    with _open(request) as conn:
        runs.set_mark(conn, _item(request, prefix), ref, body.mark, body.note, time.time())
        return {"ok": True}


@router.post("/internal/runs/{prefix}/{ref}/case")
def save_case(request: Request, prefix: str, ref: str, body: Case):
    with _open(request) as conn:
        return {"case": runs.save_case(conn, _item(request, prefix), ref, body.note, body.own, time.time())}


@router.post("/internal/cases/{prefix}/{case_id}/delete")
def delete_case(request: Request, prefix: str, case_id: int):
    with _open(request) as conn:
        runs.delete_case(conn, _item(request, prefix), case_id)
        return {"ok": True}


@router.post("/internal/again/{prefix}")
def again(request: Request, prefix: str, body: Again):
    with _open(request) as conn:
        item = _item(request, prefix)
        cfg = getattr(request.app.state, item["config_attr"])
        ref = runs.again(conn, request.app, item, {"ref": body.ref, "case": body.case}, body.models, body.prompts,
                         lambda changes: _clash(conn, item, cfg, changes), time.time())
        return {"ref": ref}


@router.get("/internal/prompts")
def prompt_list(request: Request):
    with _open(request) as conn:
        views = _views(request)
        labels = {v["prefix"]: v["label"] for v in views}
        out = prompts.listing(conn, labels)
        for p in out:
            p["label"] = labels[p["agent"]]
            p["tryable"] = conn.execute("SELECT 1 FROM agent_details WHERE kind='model' AND json_extract(payload, '$.prompt')=? AND "
                                        "json_extract(payload, '$.error') IS NULL LIMIT 1", (p["id"],)).fetchone() is not None
        return {"prompts": out}


@router.post("/internal/prompts/try")
def prompt_try(request: Request, body: Try):
    with _open(request) as conn:
        item = _item(request, prompts.entry(body.prompt).id.split(".", 1)[0])
        make, prices = _maker(request, conn, item)
        hosted = getattr(request.app.state.settings, "ask_model", "") if item["prefix"] == "ask" else ""
        return tryout.try_prompt(conn, make, prices, body.prompt, body.text, body.note, time.time(),
                                 hosted and (store.get(conn, "ask.model") or hosted))


@router.post("/internal/prompts/live")
def prompt_live(request: Request, body: Live):
    with _open(request) as conn:
        _item(request, prompts.entry(body.prompt).id.split(".", 1)[0])
        prompts.make_live(conn, body.prompt, body.version, body.note, time.time())
        return {"live": prompts.live_version(conn, body.prompt)}


@router.post("/internal/models/test")
def model_test(request: Request, body: ModelTest):
    with _open(request) as conn:
        make, prices = _maker(request, conn, _item(request, body.prefix))
        return tryout.check_model(conn, make, prices, body.model, body.label, body.usd_in, body.usd_out, time.time())
