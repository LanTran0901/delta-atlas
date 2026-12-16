"""Local chat interface. Serve on loopback, keep the Gemini client server-side."""

from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Annotated

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from google.genai.errors import APIError
from pydantic import BaseModel, Field, StringConstraints
from starlette.middleware.trustedhost import TrustedHostMiddleware

from optibot.articles import CORE, HOST
from optibot.assistant import Reply, ask
from optibot.store import connect, open_store

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class Turn(BaseModel):
    question: Question
    answer: str = Field(min_length=1, max_length=5000)


class Message(BaseModel):
    question: Question
    history: list[Turn] = Field(default_factory=list, max_length=3)


@asynccontextmanager
async def lifespan(app: FastAPI):
    with connect() as client:
        app.state.client = client
        app.state.store = open_store(client)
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


@app.get("/api/articles")
def library() -> list[dict]:
    docs = {}
    for path in (ROOT / "data/articles").glob("*.md"):
        if not path.stem.isdigit():
            continue
        with path.open(encoding="utf-8") as file:
            title = file.readline().removeprefix("# ").strip()
            file.readline()
            url = file.readline().removeprefix("Article URL: ").strip()
        if url.startswith(f"https://{HOST}/hc/en-us/articles/{path.stem}"):
            docs[int(path.stem)] = {"title": title, "url": url}
    order = dict.fromkeys([*CORE, *sorted(docs, reverse=True)])
    return [docs[key] for key in order if key in docs]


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
    try:
        return ask(
            state.client,
            state.store,
            message.question,
            [(t.question, t.answer) for t in message.history],
        )
    except APIError as exc:
        if exc.code == 429:
            raise HTTPException(429, "Gemini quota reached. Please try again later.") from None
        raise HTTPException(502, "Gemini couldn't answer right now. Please try again.") from None
    except Exception:
        raise HTTPException(503, "The assistant is unavailable. Please try again.") from None
