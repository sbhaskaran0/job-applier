"""Applyer backend app: REST data API + chat WebSocket + built-frontend hosting.

Dev:  uvicorn server.app:app --port 8765 --reload   (+ `npm run dev` in frontend/)
Prod: npm run build in frontend/, then just this server — it serves frontend/dist.
"""

import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from src import sync

from . import assist, chat, data_api, drafts_api, guard


@asynccontextmanager
async def _lifespan(_app):
    stop = threading.Event()
    threading.Thread(target=_prepare, args=(stop,), daemon=True).start()
    yield
    stop.set()


def _prepare(stop: threading.Event) -> None:
    """In the background, so pages open on the local copy straight away. The
    sync does nothing unless this checkout uses the hosted database; there it
    repeats for as long as the app runs, to pick up the daily cloud refresh."""
    data_api.warm()
    sync.refresh_if_stale()
    data_api.warm()
    sync.keep_fresh(stop, data_api.warm)


app = FastAPI(title="Applyer — Job Applier web wrapper", lifespan=_lifespan)

# The Vite dev server (5173) proxies /api and /ws here, but allow direct
# cross-origin calls too so either wiring works during development.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Added last, so it runs first.
app.add_middleware(guard.LocalOnly)

app.include_router(data_api.router)
app.include_router(drafts_api.router)
app.include_router(assist.router)


@app.websocket("/ws/chat")
async def ws_chat(ws: WebSocket):
    await chat.chat_session(ws)


_DIST = Path(__file__).parent.parent / "frontend" / "dist"
if _DIST.exists():
    app.mount("/assets", StaticFiles(directory=_DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        candidate = _DIST / path
        if path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(_DIST / "index.html")
