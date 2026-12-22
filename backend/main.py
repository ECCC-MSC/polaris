"""FastAPI: GDPS MGLB frames and the deck.gl globe."""

from __future__ import annotations

import asyncio
import json
import re
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from backend import catalog
from backend.gdps import GDPSStore

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
VECTORS = ROOT / "data" / "vectors"

app = FastAPI(title="Polaris GDPS globe", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


_SID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_sessions: dict[str, GDPSStore] = {}
_viewers: dict[str, int] = {}
_warm: dict[str, asyncio.Task] = {}
_session_lock = threading.Lock()


def _sid(raw: str | None) -> str:
    text = (raw or "").strip()
    return text if _SID.fullmatch(text) else "default"


def store_for(raw: str | None) -> tuple[str, GDPSStore]:
    sid = _sid(raw)
    with _session_lock:
        store = _sessions.get(sid)
        if store is None:
            store = GDPSStore()
            _sessions[sid] = store
        return sid, store


def _attach(raw: str | None) -> str:
    sid, _store = store_for(raw)
    with _session_lock:
        _viewers[sid] = _viewers.get(sid, 0) + 1
    return sid


def _release(sid: str) -> None:
    with _session_lock:
        left = _viewers.get(sid, 0) - 1
        if left > 0:
            _viewers[sid] = left
            return
        _viewers.pop(sid, None)
        _sessions.pop(sid, None)
    task = _warm.pop(sid, None)
    if task is not None and not task.done():
        task.cancel()


def _meta(raw: str | None) -> dict:
    _sid_key, store = store_for(raw)
    meta = store.describe()
    meta["vectors"] = ["coastlines", "countries", "states", "graticules"]
    meta["sid"] = _sid_key
    return meta


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/meta")
def meta(sid: str = Query("")) -> JSONResponse:
    try:
        return JSONResponse(_meta(sid))
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)


@app.get("/api/vectors/{name}")
def vectors(name: str) -> FileResponse:
    path = VECTORS / f"{name}.geojson"
    if name not in {"coastlines", "countries", "states", "graticules"} or not path.is_file():
        raise HTTPException(status_code=404, detail="unknown vector layer")
    return FileResponse(path, media_type="application/geo+json")


@app.get("/api/fst/suites")
def fst_suites() -> dict:
    return {"suites": catalog.list_suites()}


@app.get("/api/fst/products")
def fst_products(suite: str) -> JSONResponse:
    try:
        return JSONResponse({"suite": suite, "products": catalog.list_products(suite)})
    except KeyError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)


@app.get("/api/fst/samples")
def fst_samples(suite: str, product: str) -> JSONResponse:
    try:
        return JSONResponse(catalog.list_samples(suite, product))
    except KeyError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)


@app.get("/api/fst/resolve")
def fst_resolve(suite: str, product: str, sample: str) -> JSONResponse:
    try:
        path = catalog.resolve_sample(suite, product, sample)
        return JSONResponse({"ok": True, "path": str(path)})
    except (KeyError, FileNotFoundError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)


@app.post("/api/fst/peek")
async def fst_peek(request: Request) -> JSONResponse:
    body = await request.json()
    path = body.get("path")
    if not path:
        return JSONResponse({"error": "path is required"}, status_code=400)
    try:
        families = await asyncio.to_thread(catalog.peek_families, path)
    except FileNotFoundError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)
    return JSONResponse({"ok": True, "path": str(path), "families": families})


@app.post("/api/fst/open")
async def fst_open(request: Request) -> JSONResponse:
    body = await request.json()
    path = body.get("path")
    meta = body.get("var_meta") or []
    if not path:
        return JSONResponse({"error": "path is required"}, status_code=400)
    if not meta:
        meta = [{"nomvar": name, "long_name": name, "units": ""} for name in (body.get("vars") or [])]
    try:
        _sid_key, store = store_for(body.get("sid"))
        info = await asyncio.to_thread(store.use_directory, Path(path).parent, meta)
        info["sid"] = _sid_key
        task = _warm.pop(_sid_key, None)
        if task is not None and not task.done():
            task.cancel()
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)
    return JSONResponse(info)


@app.get("/api/grid/binary")
def grid_binary(
    variable: str = Query("TT"),
    fhour: int = Query(0),
    slot: int = Query(0),
    include_float: bool = Query(True),
    cmap: str = Query("jet"),
    sid: str = Query(""),
) -> Response:
    try:
        _sid_key, store = store_for(sid)
        payload = store.packet(variable, fhour, slot, include_float, cmap)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)
    return Response(
        content=payload,
        media_type="application/octet-stream",
        headers={"Cache-Control": "no-store", "X-Meteo-Protocol": "MGLB-v1"},
    )


@app.post("/api/precache")
async def precache(request: Request) -> JSONResponse:
    body = await request.json()
    sid, store = store_for(body.get("sid"))
    variables = [str(item) for item in (body.get("variables") or []) if item]
    fhours = [int(item) for item in (body.get("fhours") or [])]
    epoch = store.epoch()
    previous = _warm.pop(sid, None)
    if previous is not None and not previous.done():
        previous.cancel()

    async def run() -> None:
        await asyncio.to_thread(store.warm, variables, fhours, epoch)

    _warm[sid] = asyncio.create_task(run())
    return JSONResponse({"ok": True, "sid": sid, "epoch": epoch})


@app.websocket("/ws/stream")
async def ws_stream(ws: WebSocket) -> None:
    await ws.accept()
    held: str | None = None
    try:
        while True:
            req = json.loads(await ws.receive_text())
            action = req.get("action", "request_layer")
            if held is None and req.get("sid"):
                held = _attach(req.get("sid"))
            _sid_key, store = store_for(held or req.get("sid"))
            if action == "hello":
                continue
            if action == "request_bundle":
                fhour = int(req.get("fhour", 0))
                layers = req.get("layers") or []
                for idx, layer in enumerate(layers):
                    pkt = await asyncio.to_thread(
                        store.packet,
                        str(layer.get("variable", "TT")),
                        int(layer.get("fhour", fhour)),
                        int(layer.get("slot", idx)),
                        bool(layer.get("include_float", idx == 0)),
                        str(layer.get("cmap") or req.get("cmap") or "jet"),
                    )
                    await ws.send_bytes(pkt)
            else:
                pkt = await asyncio.to_thread(
                    store.packet,
                    str(req.get("variable", "TT")),
                    int(req.get("fhour", 0)),
                    int(req.get("slot", 0)),
                    bool(req.get("include_float", True)),
                    str(req.get("cmap") or "jet"),
                )
                await ws.send_bytes(pkt)
    except WebSocketDisconnect:
        return
    except Exception:
        return
    finally:
        if held is not None:
            _release(held)


app.mount("/static", StaticFiles(directory=str(FRONTEND)), name="static")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(FRONTEND / "index.html")
