"""FastAPI service: POST /ask (the contract in hackathon/API.md), POST /transcribe (voice), GET /health, GET / (UI)."""
import threading
import time
import traceback
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from . import config, llm

api = FastAPI(title="LaneSure claims assistant", version="1.0",
              description="Answers LaneSure's claims questions from its documents and claims database, citing the "
                          "deciding clause, and declines what it must.")
STATIC = Path(__file__).resolve().parent.parent / "static"

_assistant = None
_state = {"status": "starting", "error": None, "started": time.time()}


def _load():
    global _assistant
    try:
        from .pipeline import Assistant
        _assistant = Assistant()
        _state["status"] = "ready"
    except Exception as e:
        _state["status"] = "failed"
        _state["error"] = f"{type(e).__name__}: {e}"
        traceback.print_exc()


def start_background_load():
    threading.Thread(target=_load, daemon=True).start()


class User(BaseModel):
    id: str
    role: str


class Ask(BaseModel):
    question: str
    user: User
    conversation_id: str | None = None


def _wait_ready(timeout=55):
    t0 = time.time()
    while _assistant is None and _state["status"] == "starting" and time.time() - t0 < timeout:
        time.sleep(0.25)
    if _assistant is None:
        raise HTTPException(503, f"assistant not ready: {_state['status']} {_state['error'] or ''}")
    return _assistant


@api.post("/ask")
def ask(req: Ask):
    a = _wait_ready()
    try:
        return a.ask(req.question, req.user.id, req.user.role, req.conversation_id)
    except Exception as e:
        traceback.print_exc()
        return JSONResponse({"answer": "Sorry, something went wrong while answering. Please try again.",
                             "value": None, "sources": [], "refused": False, "error": f"{type(e).__name__}"},
                            status_code=200)


@api.post("/transcribe")
async def transcribe(audio: UploadFile = File(...)):
    data = await audio.read()
    if len(data) > 5 * 1024 * 1024:
        raise HTTPException(413, "audio too long; keep questions under about 30 seconds")
    try:
        text, lang, _ = llm.transcribe(data, audio.filename or "question.webm")
    except llm.NoModel as e:
        raise HTTPException(503, f"speech to text unavailable: {str(e)[:200]}")
    return {"text": text, "language": lang}


@api.get("/health")
def health():
    a = _assistant
    return {"status": _state["status"], "error": _state["error"], "today": config.TODAY.isoformat(),
            "data_dir": str(config.DATA_DIR), "models": llm.available(),
            "documents": len(a.docs) if a else None, "ready_seconds": a.ready_seconds if a else None}


@api.get("/documents")
def documents():
    a = _wait_ready()
    return [{k: d[k] for k in ("relpath", "doc_type", "status", "owner", "acl", "reader", "notes")}
            for d in a.index.docs()]


@api.get("/")
def home():
    return FileResponse(STATIC / "index.html")
