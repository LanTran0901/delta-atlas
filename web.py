"""Local chat interface. Serve on loopback, keep the Gemini client server-side."""

import logging
from collections import deque
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Annotated

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from google.genai.errors import APIError
from pydantic import BaseModel, Field, StringConstraints
from starlette.middleware.trustedhost import TrustedHostMiddleware

from optibot.assistant import NO_ANSWER, Reply, ask
from optibot.library import Library
from optibot.store import MODEL, connect, open_store

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class Turn(BaseModel):
    question: Question
    answer: str = Field(min_length=1, max_length=5000)


class Message(BaseModel):
    question: Question
    history: list[Turn] = Field(default_factory=list, max_length=3)
    local: bool = False


@asynccontextmanager
async def lifespan(app: FastAPI):
    with ExitStack() as stack:
        app.state.store = None
        try:
            app.state.client = stack.enter_context(connect())
            app.state.store = open_store(app.state.client)
        except (ValueError, RuntimeError, APIError, httpx.TransportError) as exc:
            logging.getLogger("uvicorn.error").warning(
                "Gemini unavailable (%s). Using local guide search.", type(exc).__name__
            )
        app.state.requests = deque()
        app.state.lock = Lock()
        yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]"])
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def headers(request: Request, call_next):
    if request.method == "POST":
        size = request.headers.get("content-length", "")
        if not size.isdigit() or len(size) > 8 or int(size) > 80000:
            return JSONResponse({"detail": "Message too large."}, status_code=413)
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            return JSONResponse({"detail": "Expected JSON."}, status_code=415)
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/")
def home():
    return FileResponse(STATIC / "index.html")


def snapshot() -> Library:
    return Library.load(ROOT / "data/articles")


@app.get("/api/status")
def status(request: Request) -> dict:
    library = snapshot()
    return {
        "model": MODEL if request.app.state.store else None,
        "articles": len(library.articles),
        "chunks": library.chunk_count,
        "exported_at": library.exported_at,
    }


@app.get("/api/articles")
def library() -> list[dict]:
    return [{"title": a.title, "url": a.url} for a in snapshot().articles]


@app.post("/api/ask")
def answer(message: Message, request: Request) -> Reply:
    state = request.app.state
    with state.lock:
        now = monotonic()
        while state.requests and now - state.requests[0] >= 60:
            state.requests.popleft()
        if len(state.requests) >= 12:
            raise HTTPException(429, "Please wait a minute before asking another question.")
        state.requests.append(now)
    guides = snapshot()
    if message.local or state.store is None:
        return guides.search(message.question)
    try:
        reply = ask(
            state.client,
            state.store,
            message.question,
            [(t.question, t.answer) for t in message.history],
        )
        # Older Gemini versions may still be searchable during a replacement or removal.
        if guides.exported_at:
            allowed = {a.url for a in guides.articles}
            if any(source.url not in allowed for source in reply.sources):
                return Reply(NO_ANSWER, [])
        return reply
    except APIError as exc:
        if exc.code in {403, 404, 408, 429, 500, 502, 503, 504} and guides.articles:
            return guides.search(message.question)
        raise HTTPException(502, "Gemini couldn't answer right now. Please try again.") from None
    except httpx.TransportError:
        return guides.search(message.question)
    except Exception:
        raise HTTPException(503, "The assistant is unavailable. Please try again.") from None
