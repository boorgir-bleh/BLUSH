"""
Blush on the web: the server (FastAPI).

Same pipeline as the desktop app (loaders.py -> chunk -> Nomic embeddings ->
ChromaDB -> search -> cutoff -> core.py). What's new for a website:

  Sessions      Each visitor gets a random id in a cookie. Their files and their
                ChromaDB collection belong to that id only: nobody sees anyone else's.
  Temporary     A session's files are deleted after SESSION_HOURS without activity
                (checked every 10 minutes), or when the visitor clicks "Delete my files".
  Your key      GEMINI_API_KEY is set on the server and never sent to the browser.
  Limits        Questions per visitor, per IP address and in total per day, so strangers
                can't use up your free Gemini quota. Upload size limits protect the disk.
  Security      Headers, rate limits, upload checks and more: see web/security.py and
                "docs/05 Security guide.md".

Run locally (from the doc_qa folder):
    $env:GEMINI_API_KEY = "..."      (or the server will use the key saved by the desktop app)
    .venv\\Scripts\\python -m uvicorn web.server:app --reload
then open http://127.0.0.1:8000
"""

import os
import re
import secrets
import shutil
import sys
import threading
import time
from collections import defaultdict
from datetime import date
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent.parent        # the doc_qa folder: the shared pipeline lives there
sys.path.insert(0, str(ROOT))

import chromadb                                       # noqa: E402
import core                                           # noqa: E402
from core import MODEL_NAME, SUPPORTED, build_prompt, load_file  # noqa: E402
from web.security import (RateLimiter, check_file_contents, client_ip, is_https,  # noqa: E402
                          limit_body_size, safe_filename, security_headers)

# ---------- settings (change them with environment variables when you deploy) ----------
def env_int(name, default):
    return int(os.environ.get(name, default))

DATA = Path(os.environ.get("BLUSH_WEB_DATA", ROOT / "web_data"))
SESSION_HOURS = float(os.environ.get("SESSION_HOURS", 3))
QUESTIONS_PER_VISITOR = env_int("QUESTIONS_PER_VISITOR", 20)     # per day
QUESTIONS_TOTAL = env_int("QUESTIONS_TOTAL", 300)                # per day, whole site
MAX_FILE_MB = env_int("MAX_FILE_MB", 10)
MAX_SESSION_MB = env_int("MAX_SESSION_MB", 30)
MAX_FILES = env_int("MAX_FILES", 20)
QUESTIONS_PER_IP = env_int("QUESTIONS_PER_IP", 40)              # per day: stops cookie-clearing tricks
REQUESTS_PER_MINUTE = env_int("REQUESTS_PER_MINUTE", 30)        # questions + uploads, per IP
MAX_TOTAL_MB = env_int("MAX_TOTAL_MB", 2000)                    # all visitors together: protects the disk
MAX_TEXT_CHARS = env_int("MAX_TEXT_CHARS", 500_000)             # per file: about 1,100 chunks to embed
CHUNK_SIZE, OVERLAP, STRATEGY = 800, 80, "parent_child"          # measured best in Step 7 (35/36, MRR 0.98)
core.GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
COOKIE = "blush_session"
# Where visitors download the desktop app (which saves documents and chats on their own computer).
# Put the .exe somewhere built for big downloads, e.g. GitHub Releases, and set this to its link.
DESKTOP_DOWNLOAD_URL = os.environ.get("DESKTOP_DOWNLOAD_URL", "")

if not os.environ.get("GEMINI_API_KEY"):              # local testing: reuse the desktop app's key
    try:
        import keyring
        saved = keyring.get_password("Blush", "gemini")
        if saved:
            os.environ["GEMINI_API_KEY"] = saved
    except Exception:
        pass
core.use("gemini")

SESSIONS = DATA / "sessions"
SESSIONS.mkdir(parents=True, exist_ok=True)
client = chromadb.PersistentClient(path=str(DATA / "db"))
lock = threading.Lock()          # one embed/index/search at a time: the model and DB aren't shared safely
embedder = None                  # loaded once at startup
last_seen: dict[str, float] = {}
asked = defaultdict(int)         # (day, session) / (day, "ip:..") / (day, "ALL") -> questions asked
per_minute = RateLimiter(REQUESTS_PER_MINUTE, 60)

# docs_url etc. = None: don't publish an automatic list of every API endpoint.
app = FastAPI(title="Blush", docs_url=None, redoc_url=None, openapi_url=None)
app.middleware("http")(security_headers)
app.middleware("http")(limit_body_size((MAX_SESSION_MB + 1) * 1_000_000))


def slow_down(request: Request):
    if not per_minute.allow(client_ip(request)):
        raise HTTPException(429, "Too many requests. Wait a minute and try again.")


# ---------- sessions ----------

def session_id(request: Request, response: Response) -> str:
    """Read the visitor's id from their cookie, or give them a new one."""
    sid = request.cookies.get(COOKIE, "")
    if not re.fullmatch(r"[a-f0-9]{32}", sid):
        sid = secrets.token_hex(16)
    # httponly: page scripts can't read it. samesite=lax: other sites can't send it with their
    # requests (stops cross-site request forgery). secure: only sent over https once online.
    response.set_cookie(COOKIE, sid, httponly=True, samesite="lax", secure=is_https(request),
                        max_age=int(SESSION_HOURS * 3600))
    last_seen[sid] = time.time()
    return sid


def library_dir(sid: str) -> Path:
    folder = SESSIONS / sid
    folder.mkdir(exist_ok=True)
    return folder


def collection(sid: str):
    return client.get_or_create_collection(f"s_{sid}", metadata={"hnsw:space": "cosine"},
                                           embedding_function=None)


def delete_session(sid: str) -> None:
    shutil.rmtree(SESSIONS / sid, ignore_errors=True)
    try:
        client.delete_collection(f"s_{sid}")
    except Exception:
        pass
    last_seen.pop(sid, None)


def cleanup_loop():
    """Every 10 minutes, delete sessions nobody has used for SESSION_HOURS."""
    while True:
        cutoff = time.time() - SESSION_HOURS * 3600
        for folder in SESSIONS.iterdir():
            seen = last_seen.get(folder.name, folder.stat().st_mtime)
            if seen < cutoff:
                with lock:
                    delete_session(folder.name)
        for key in [k for k in asked if k[0] != date.today().isoformat()]:
            del asked[key]                             # forget yesterday's counts
        time.sleep(600)


@app.on_event("startup")
def startup():
    global embedder
    from fastembed import TextEmbedding
    embedder = TextEmbedding(MODEL_NAME)
    threading.Thread(target=cleanup_loop, daemon=True).start()


# ---------- library ----------

def library_info(sid: str) -> dict:
    counts = defaultdict(int)
    for meta in collection(sid).get(include=["metadatas"])["metadatas"]:
        counts[meta["source"]] += 1
    used = sum(f.stat().st_size for f in library_dir(sid).iterdir())
    return {"files": [{"name": n, "chunks": counts[n]} for n in sorted(counts, key=str.lower)],
            "used_mb": round(used / 1e6, 1), "max_mb": MAX_SESSION_MB, "session_hours": SESSION_HOURS}


@app.get("/api/library")
def get_library(request: Request, response: Response):
    return library_info(session_id(request, response))


@app.post("/api/upload")
def upload(request: Request, response: Response, files: list[UploadFile] = File(...)):
    slow_down(request)
    sid = session_id(request, response)
    folder = library_dir(sid)
    skipped = []
    for f in files[:MAX_FILES]:
        name = safe_filename(f.filename or "")            # no "../" tricks or odd characters
        if not name or Path(name).suffix.lower() not in SUPPORTED:
            skipped.append(f"{(f.filename or '?')[:60]} (unsupported type or name)")
            continue
        data = f.file.read(MAX_FILE_MB * 1_000_000 + 1)
        used = sum(p.stat().st_size for p in folder.iterdir() if p.name != name)
        problem = check_file_contents(name, data) if len(data) <= MAX_FILE_MB * 1_000_000 else None
        if len(data) > MAX_FILE_MB * 1_000_000:
            skipped.append(f"{name} (over {MAX_FILE_MB} MB)")
        elif problem:
            skipped.append(f"{name} ({problem})")
        elif used + len(data) > MAX_SESSION_MB * 1_000_000:
            skipped.append(f"{name} (your {MAX_SESSION_MB} MB space is full)")
        elif len(list(folder.iterdir())) >= MAX_FILES and not (folder / name).exists():
            skipped.append(f"{name} (limit of {MAX_FILES} files)")
        elif disk_used() + len(data) > MAX_TOTAL_MB * 1_000_000:
            skipped.append(f"{name} (Blush is full right now, try later)")
        else:
            (folder / name).write_bytes(data)
            try:                                           # refuse files with huge amounts of text
                chars = sum(len(s["text"]) for s in load_file(folder / name))
            except Exception:
                chars = -1
            if chars < 0 or chars > MAX_TEXT_CHARS:
                (folder / name).unlink(missing_ok=True)
                skipped.append(f"{name} ({'could not be read' if chars < 0 else 'too much text'})")
    with lock:
        core.index_folder(collection(sid), folder, embedder, CHUNK_SIZE, OVERLAP, STRATEGY)
    return {**library_info(sid), "skipped": skipped}


def disk_used() -> int:
    return sum(p.stat().st_size for p in SESSIONS.rglob("*") if p.is_file())


@app.delete("/api/library/{name}")
def remove_file(name: str, request: Request, response: Response):
    sid = session_id(request, response)
    clean = safe_filename(name)
    if clean:
        (library_dir(sid) / clean).unlink(missing_ok=True)
    with lock:
        core.index_folder(collection(sid), library_dir(sid), embedder, CHUNK_SIZE, OVERLAP, STRATEGY)
    return library_info(sid)


@app.post("/api/reset")
def reset(request: Request, response: Response):
    """The visitor's "Delete my files" button."""
    sid = session_id(request, response)
    with lock:
        delete_session(sid)
    return library_info(session_id(request, response))


@app.get("/api/source")
def source(file: str, request: Request, response: Response):
    """The whole document as sections, for the source pane."""
    clean = safe_filename(file)
    path = library_dir(session_id(request, response)) / clean if clean else None
    if not path or not path.is_file():
        raise HTTPException(404, "This file is no longer in your library.")
    return {"sections": [{"location": s["location"], "text": s["text"]} for s in load_file(path)]}


# ---------- asking ----------

class Question(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    sources: list[str] = Field(max_length=50)
    top_k: int = Field(3, ge=1, le=10)
    min_score: float = Field(0.58, ge=0, le=1)
    answer_length: str = Field("medium", pattern="^(short|medium|long)$")


def limits(sid: str, ip: str) -> dict:
    today = date.today().isoformat()
    return {"left_today": max(0, min(QUESTIONS_PER_VISITOR - asked[(today, sid)],
                                     QUESTIONS_PER_IP - asked[(today, "ip:" + ip)],
                                     QUESTIONS_TOTAL - asked[(today, "ALL")])),
            "per_day": QUESTIONS_PER_VISITOR}


@app.get("/api/info")
def info():
    return {"download_url": DESKTOP_DOWNLOAD_URL}


@app.get("/api/limits")
def get_limits(request: Request, response: Response):
    return limits(session_id(request, response), client_ip(request))


@app.post("/api/ask")
def ask(q: Question, request: Request, response: Response):
    slow_down(request)
    sid = session_id(request, response)
    ip = client_ip(request)
    if not q.sources:
        raise HTTPException(400, "Tick at least one file first.")
    with lock:
        hits = core.search(collection(sid), embedder, q.question, q.top_k, q.sources)
    result = {"hits": hits, "cutoff": q.min_score}
    if not hits or hits[0]["score"] < q.min_score:
        # Guardrail 1: below the cutoff we don't call the AI, so it doesn't count against the limit.
        return {**result, "kind": "idk", "text": "I don't know. The documents don't cover that.",
                "limits": limits(sid, ip)}
    if limits(sid, ip)["left_today"] <= 0:
        return {**result, "kind": "passages", "limits": limits(sid, ip),
                "text": "You've used today's free questions, so here are the matching passages. Come back tomorrow for written answers."}
    today = date.today().isoformat()
    for key in (sid, "ip:" + ip, "ALL"):
        asked[(today, key)] += 1
    try:
        text = core.ask_llm(core.system_prompt(q.answer_length), build_prompt(q.question, hits))
        return {**result, "kind": "answer", "text": text, "limits": limits(sid, ip)}
    except core.LLMError as e:
        for key in (sid, "ip:" + ip, "ALL"):         # failed answers don't use up a question
            asked[(today, key)] -= 1
        return {**result, "kind": "passages", "text": f"{e}\n\nHere are the matching passages.",
                "limits": limits(sid, ip)}


# ---------- the web page ----------

STATIC = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")
