# core/control/prompts.py
"""The agents' prompts as the owner's console shows and changes them. The code holds version 0 of each prompt; a text written
in the console becomes a stored version. It goes live only after a try worked, and it can go back at any time. The locked
part (the safety rule against instructions in the data) is not editable and is always sent first."""
import hashlib
import json
from dataclasses import dataclass

MIN_CHARS, MAX_CHARS, KEEP = 40, 12_000, 30
SCHEMA = """
CREATE TABLE IF NOT EXISTS control_prompts(id INTEGER PRIMARY KEY AUTOINCREMENT, prompt TEXT NOT NULL, version INTEGER NOT NULL,
  text TEXT NOT NULL, base TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', at REAL NOT NULL, tried TEXT, ok INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS control_prompt_live(prompt TEXT PRIMARY KEY, version INTEGER NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS control_trials(run_id TEXT PRIMARY KEY, prefix TEXT NOT NULL, models TEXT NOT NULL, prompts TEXT NOT NULL,
  before TEXT NOT NULL, source TEXT NOT NULL DEFAULT '', at REAL NOT NULL);
"""


@dataclass(frozen=True)
class Entry:
    id: str                 # "<agent prefix>.<name>"
    title: str
    step: str
    text: str               # exactly what the code sends as the start of the system message
    locked: str = ""        # the part of `text` the owner cannot change

    @property
    def editable(self) -> str:
        return " ".join(self.text.replace(self.locked, "", 1).split()) if self.locked else self.text

    @property
    def base(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()[:12]

    def compose(self, editable: str) -> str:
        return f"{self.locked.strip()} {editable.strip()}" if self.locked else editable.strip()


CATALOG: dict[str, Entry] = {}


def register(entries) -> None:
    for e in entries:
        if e.locked and e.locked not in e.text:
            raise ValueError(f"{e.id}: the locked part is not in the prompt")
        CATALOG[e.id] = e


def ensure(conn) -> None:
    for statement in SCHEMA.split(";"):
        if statement.strip():
            conn.execute(statement)


def entry(prompt: str) -> Entry:
    if prompt not in CATALOG:
        raise ValueError(f"unknown prompt {prompt!r}")
    return CATALOG[prompt]


def check(text) -> str:
    text = (text or "").strip() if isinstance(text, str) else ""
    if not MIN_CHARS <= len(text) <= MAX_CHARS:
        raise ValueError(f"a prompt needs {MIN_CHARS} to {MAX_CHARS} characters")
    return text


def _row(conn, prompt: str, version: int):
    r = conn.execute("SELECT * FROM control_prompts WHERE prompt=? AND version=?", (prompt, version)).fetchone()
    if r is None:
        raise ValueError(f"{prompt} has no version {version}")
    return r


def live_version(conn, prompt: str) -> int:
    r = conn.execute("SELECT version FROM control_prompt_live WHERE prompt=?", (prompt,)).fetchone()
    return r["version"] if r else 0


def text_of(conn, prompt: str, version: int) -> str:
    """The whole text sent to the model: locked part first."""
    e = entry(prompt)
    return e.text if version == 0 else e.compose(_row(conn, prompt, version)["text"])


def live(conn, prompt: str) -> tuple[int, str]:
    ensure(conn)
    version = live_version(conn, prompt)
    return version, text_of(conn, prompt, version)


def find(system: str) -> Entry | None:
    """The prompt a system message starts with (its longest match); code adds the reply format after it."""
    return max((e for e in CATALOG.values() if system.startswith(e.text)), key=lambda e: len(e.text), default=None)


def swap(system: str, chosen: dict) -> tuple[str, str | None, int]:
    """The system message with the owner's text in place of the code's, the prompt's id and the version sent."""
    e = find(system)
    if e is None:
        return system, None, 0
    use = chosen.get(e.id)
    return (system, e.id, 0) if use is None else (use["text"] + system[len(e.text):], e.id, use["version"])


def for_run(conn, prefix: str, run_id: str) -> tuple[dict, dict]:
    """The models a repeated run was given, and the prompt texts this run uses instead of the code's."""
    ensure(conn)
    trial = conn.execute("SELECT models, prompts FROM control_trials WHERE run_id=?", (run_id,)).fetchone()
    versions = {r["prompt"]: r["version"] for r in conn.execute("SELECT prompt, version FROM control_prompt_live")}
    if trial:
        versions |= json.loads(trial["prompts"])
    mine = {p: v for p, v in versions.items() if p in CATALOG and p.startswith(prefix + ".") and v}
    return json.loads(trial["models"]) if trial else {}, {p: {"version": v, "text": text_of(conn, p, v)} for p, v in mine.items()}


def save(conn, prompt: str, text: str, note: str, now: float) -> int:
    """Store a text as a new version, not live. The same text again keeps its version. Old unused versions go."""
    e, text = entry(prompt), check(text)
    if e.compose(text) == e.compose(e.editable):
        return 0
    same = conn.execute("SELECT version FROM control_prompts WHERE prompt=? AND text=?", (prompt, text)).fetchone()
    if same:
        return same["version"]
    version = (conn.execute("SELECT max(version) FROM control_prompts WHERE prompt=?", (prompt,)).fetchone()[0] or 0) + 1
    conn.execute("INSERT INTO control_prompts(prompt, version, text, base, note, at) VALUES (?,?,?,?,?,?)",
                 (prompt, version, text, e.base, (note or "")[:300], now))
    conn.execute("DELETE FROM control_prompts WHERE prompt=? AND version<=? AND version!=?", (prompt, version - KEEP, live_version(conn, prompt)))
    return version


def record_try(conn, prompt: str, version: int, result: dict) -> None:
    """A version that worked once stays allowed; a later failed try is shown but does not take that away."""
    conn.execute("UPDATE control_prompts SET tried=?, ok=max(ok, ?) WHERE prompt=? AND version=?",
                 (json.dumps(result, ensure_ascii=False), int(bool(result.get("ok"))), prompt, version))


def make_live(conn, prompt: str, version: int, note: str, now: float) -> None:
    from core.control import store
    entry(prompt)
    old = live_version(conn, prompt)
    if version == old:
        return
    if version and not _row(conn, prompt, version)["ok"]:
        raise ValueError("try this version first: it goes live only after a try worked")
    if version:
        conn.execute("INSERT INTO control_prompt_live(prompt, version, at) VALUES (?,?,?) ON CONFLICT(prompt) DO UPDATE SET "
                     "version=excluded.version, at=excluded.at", (prompt, version, now))
    else:
        conn.execute("DELETE FROM control_prompt_live WHERE prompt=?", (prompt,))
    store.ensure(conn)
    store.record(conn, f"prompt {prompt}", f"version {old}", f"version {version}", note, now)


def listing(conn, prefixes) -> list[dict]:
    ensure(conn)
    out = []
    for e in CATALOG.values():
        if e.id.split(".", 1)[0] not in prefixes:
            continue
        at = live_version(conn, e.id)
        rows = conn.execute("SELECT * FROM control_prompts WHERE prompt=? ORDER BY version DESC", (e.id,)).fetchall()
        out.append({"id": e.id, "agent": e.id.split(".", 1)[0], "title": e.title, "step": e.step, "locked": e.locked.strip(),
                    "live": at, "code_text": e.editable,
                    "versions": [{"version": r["version"], "text": r["text"], "note": r["note"], "at": r["at"], "ok": bool(r["ok"]),
                                  "tried": json.loads(r["tried"]) if r["tried"] else None, "code_changed": r["base"] != e.base} for r in rows]})
    return out
