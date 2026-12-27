"""Keeps data/retailiq.db permanent on the free Render plan by syncing it to Supabase Storage.
Needs env vars SUPABASE_URL and SUPABASE_SERVICE_KEY (optional SUPABASE_BUCKET). Without them it does nothing."""
import logging
import os
import sqlite3
import tempfile
import threading
import time
from pathlib import Path

import httpx

log = logging.getLogger("retailiq-persist")
DB = Path(__file__).resolve().parent / "data" / "retailiq.db"
URL = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
KEY = os.getenv("SUPABASE_SERVICE_KEY", "").strip()
BUCKET = os.getenv("SUPABASE_BUCKET", "retailiq").strip()
OBJ = "retailiq.db"
_state = {"safe": False, "mtime": 0.0, "stop": False, "thread": None}


def enabled():
    return bool(URL and KEY)


def _h(extra=None):
    h = {"Authorization": "Bearer " + KEY, "apikey": KEY}
    h.update(extra or {})
    return h


def _obj():
    return f"{URL}/storage/v1/object/{BUCKET}/{OBJ}"


def _snapshot():
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
    tmp.close()
    try:
        s, d = sqlite3.connect(str(DB)), sqlite3.connect(tmp.name)
        s.backup(d)
        d.close()
        s.close()
        return Path(tmp.name).read_bytes()
    finally:
        os.unlink(tmp.name)


def push():
    if not (enabled() and _state["safe"] and DB.exists()):
        return False
    try:
        mt = DB.stat().st_mtime
        r = httpx.post(_obj(), headers=_h({"x-upsert": "true", "Content-Type": "application/octet-stream"}),
                       content=_snapshot(), timeout=60)
        if r.status_code in (200, 201):
            _state["mtime"] = mt
            return True
        log.warning("Supabase upload failed: %s %s", r.status_code, r.text[:200])
    except Exception as e:
        log.warning("Supabase upload error: %s", e)
    return False


def restore():
    """Call once at startup, before anything opens the database."""
    if not enabled():
        log.info("Supabase not configured: data resets when Render restarts")
        return "off"
    try:
        r = httpx.get(_obj(), headers=_h(), timeout=60)
    except Exception as e:
        log.warning("Supabase unreachable (%s). Uploads disabled this run to protect saved data.", e)
        return "error"
    if r.status_code == 200 and r.content[:15] == b"SQLite format 3":
        DB.parent.mkdir(exist_ok=True)
        DB.write_bytes(r.content)
        _state["safe"] = True
        _state["mtime"] = DB.stat().st_mtime
        log.info("Database restored from Supabase (%d bytes)", len(r.content))
        return "restored"
    missing = r.status_code == 404 or (r.status_code == 400 and "not" in r.text.lower() and "found" in r.text.lower())
    if not missing:
        log.warning("Supabase answered %s. Uploads disabled this run.", r.status_code)
        return "error"
    try:
        httpx.post(f"{URL}/storage/v1/bucket", headers=_h({"Content-Type": "application/json"}),
                   json={"id": BUCKET, "name": BUCKET, "public": False}, timeout=30)
    except Exception:
        pass
    _state["safe"] = True
    if DB.exists() and push():
        log.info("First run: database uploaded to Supabase")
        return "seeded"
    return "empty"


def _loop():
    while not _state["stop"]:
        time.sleep(20)
        try:
            if DB.exists() and DB.stat().st_mtime != _state["mtime"]:
                push()
        except Exception as e:
            log.warning("persist loop: %s", e)


def start():
    if enabled() and _state["safe"] and not _state["thread"]:
        t = threading.Thread(target=_loop, daemon=True)
        t.start()
        _state["thread"] = t


def stop():
    _state["stop"] = True
    try:
        if DB.exists() and DB.stat().st_mtime != _state["mtime"]:
            push()
    except Exception:
        pass
