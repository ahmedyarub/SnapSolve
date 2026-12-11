import asyncio
import json
import logging
import os
import threading
from typing import Any

import uvicorn
from fastapi import (
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

import core.remote_control_server as rc_server
from core.remote_auth import key_matches, redact_secrets
from core.remote_control_server import (
    _handle_action,
    _handle_connect,
    _handle_disconnect,
    _handle_keyboard_type,
    _handle_mouse_click,
    _handle_mouse_double_click,
    _handle_mouse_drag_end,
    _handle_mouse_drag_start,
    _handle_mouse_move,
    _handle_mouse_scroll,
    _handle_set_transcription_language,
    _response_image_lock,
    mouse_blocker,
)

logger = logging.getLogger(__name__)

app = FastAPI(title="SnapSolve API Server", docs_url="/")

# Application config dependency
_app_config: dict[str, Any] = {}
_api_key: str = ""


def _no_status() -> dict[str, str]:
    return {}


# Set by the app (start_api_server): live engine names for /health.
_status_provider = _no_status


def verify_api_key(x_api_key: str | None = Header(None, alias="Authorization")):
    # No configured key means no access (see core.remote_auth); startup always
    # sets one before the server runs.
    if not key_matches(x_api_key, _api_key):
        raise HTTPException(status_code=401, detail="Invalid API Key")
    return True


@app.get("/health", dependencies=[Depends(verify_api_key)])
def health_check():
    # Plain def: FastAPI runs it in a worker thread, so the blocking HTTP probe
    # below does not stall the event loop that serves the remote-control socket.
    import requests

    from core.sources.whisperlive_manager import is_whisperlive_service_online

    ocr_status = _status_provider().get("ocr", "None")

    whisperlive_status = "online" if is_whisperlive_service_online() else "offline"

    antigravity_status = "offline"
    try:
        if requests.get("http://localhost:8200/health", timeout=1).status_code == 200:
            antigravity_status = "online"
    except requests.RequestException:
        pass

    return {
        "status": "running",
        "server": "SnapSolve API Server",
        "downstream_services": {
            "ocr": ocr_status,
            "whisperlive": whisperlive_status,
            "antigravity": antigravity_status,
        },
    }


@app.get("/config", dependencies=[Depends(verify_api_key)])
async def get_config():
    return redact_secrets(_app_config)


@app.get("/status", dependencies=[Depends(verify_api_key)])
async def server_status():
    # The Android client's connection check; it also proves the key is right.
    return {"status": "running", "server": "SnapSolve Remote Control"}


@app.get("/response_image", dependencies=[Depends(verify_api_key)])
def get_response_image():
    # Used by the Android client
    with _response_image_lock:
        image_path = rc_server.response_image_path

    if not image_path or not os.path.exists(image_path):
        return JSONResponse(
            status_code=404, content={"error": "No response image available"}
        )
    return FileResponse(image_path, media_type="image/png")


# REST endpoints for actions and mouse/keyboard
class ActionRequest(BaseModel):
    action: str


@app.post("/action", dependencies=[Depends(verify_api_key)])
def trigger_action(req: ActionRequest):
    result = _handle_action({"action": req.action}, _app_config)
    if result and result.get("type") == "error":
        raise HTTPException(status_code=400, detail=result.get("message"))
    return result


class MouseMoveRequest(BaseModel):
    dx: float
    dy: float


@app.post("/mouse/move", dependencies=[Depends(verify_api_key)])
def mouse_move(req: MouseMoveRequest):
    result = _handle_mouse_move({"dx": req.dx, "dy": req.dy}, _app_config)
    if result and result.get("type") == "error":
        raise HTTPException(status_code=400, detail=result.get("message"))
    return {"status": "success"}


class MouseClickRequest(BaseModel):
    button: str = "left"


@app.post("/mouse/click", dependencies=[Depends(verify_api_key)])
def mouse_click(req: MouseClickRequest):
    result = _handle_mouse_click({"button": req.button}, _app_config)
    if result and result.get("type") == "error":
        raise HTTPException(status_code=400, detail=result.get("message"))
    return result


@app.post("/mouse/double_click", dependencies=[Depends(verify_api_key)])
def mouse_double_click(req: MouseClickRequest):
    result = _handle_mouse_double_click({"button": req.button}, _app_config)
    if result and result.get("type") == "error":
        raise HTTPException(status_code=400, detail=result.get("message"))
    return result


@app.post("/mouse/drag/start", dependencies=[Depends(verify_api_key)])
def mouse_drag_start():
    result = _handle_mouse_drag_start(_app_config)
    if result and result.get("type") == "error":
        raise HTTPException(status_code=400, detail=result.get("message"))
    return result


@app.post("/mouse/drag/end", dependencies=[Depends(verify_api_key)])
def mouse_drag_end():
    result = _handle_mouse_drag_end(_app_config)
    if result and result.get("type") == "error":
        raise HTTPException(status_code=400, detail=result.get("message"))
    return result


class MouseScrollRequest(BaseModel):
    delta: float


@app.post("/mouse/scroll", dependencies=[Depends(verify_api_key)])
def mouse_scroll(req: MouseScrollRequest):
    result = _handle_mouse_scroll({"delta": req.delta}, _app_config)
    if result and result.get("type") == "error":
        raise HTTPException(status_code=400, detail=result.get("message"))
    return result


class KeyboardTypeRequest(BaseModel):
    text: str


@app.post("/keyboard/type", dependencies=[Depends(verify_api_key)])
def keyboard_type(req: KeyboardTypeRequest):
    result = _handle_keyboard_type({"text": req.text}, _app_config)
    if result and result.get("type") == "error":
        raise HTTPException(status_code=400, detail=result.get("message"))
    return result


@app.post("/response_image/ack", dependencies=[Depends(verify_api_key)])
def response_image_ack():
    result = rc_server.handle_response_image_ack()
    if result and result.get("type") == "error":
        raise HTTPException(status_code=400, detail=result.get("message"))
    return result


class SetTranscriptionLanguageRequest(BaseModel):
    language: str


@app.post("/config/transcription_language", dependencies=[Depends(verify_api_key)])
def set_transcription_language(req: SetTranscriptionLanguageRequest):
    result = _handle_set_transcription_language({"language": req.language}, _app_config)
    if result and result.get("type") == "error":
        raise HTTPException(status_code=400, detail=result.get("message"))
    return result


# Screenpipe-like endpoints
@app.get("/search", dependencies=[Depends(verify_api_key)])
def search_sessions(
    q: str | None = None,
    limit: int = 20,
    offset: int = 0,
    semantic: bool = False,
    types: str | None = None,
):
    from core.sessions import index, store

    allowed_types = set(types.split(",")) if types else index.SEARCHABLE_TYPES

    if not semantic or not q:
        # Standard text search across chunks
        all_chunks = index.get_all_embeddings()

        results_map = {}
        q_lower = q.lower() if q else ""

        for c in all_chunks:
            if c.get("type") in allowed_types:
                if q_lower and q_lower not in c.get("text", "").lower():
                    continue

                s_id = c.get("session_id")
                if s_id not in results_map:
                    results_map[s_id] = {"id": s_id, "timestamp": 0, "tags": []}

        # Populate session metadata
        sessions = store.list_sessions()
        final_results = []
        for s in sessions:
            s_id = s.get("id")
            if not q_lower:
                # If no query, return all sessions
                final_results.append(
                    {
                        "id": s_id,
                        "name": s.get("name") or s.get("title") or s_id,
                        "timestamp": s.get("updated_at", 0),
                        "tags": s.get("tags", []),
                    }
                )
            elif s_id in results_map:
                res = results_map[s_id]
                res["name"] = s.get("name") or s.get("title") or s_id
                res["timestamp"] = s.get("updated_at", 0)
                res["tags"] = s.get("tags", [])
                final_results.append(res)

        final_results.sort(key=lambda x: x["timestamp"], reverse=True)
        return {
            "data": final_results[offset : offset + limit],
            "total": len(final_results),
        }

    # Semantic search logic
    try:
        import numpy as np

        from core.llm.embeddings import get_embedding_engine

        engine = get_embedding_engine(_app_config)
        query_embedding = engine.embed_texts([q])[0]
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Embedding failed: {e}") from e

    all_chunks = index.get_all_embeddings()
    if not all_chunks:
        return {"data": [], "total": 0}

    filtered_chunks = []
    chunk_embeddings = []
    other_model = 0

    for c in all_chunks:
        if c.get("type") in allowed_types:
            emb = c.get("embedding")
            if not emb:
                continue
            # Vectors of another model (or size) cannot be compared with the query.
            if index.chunk_model(c) != engine.model_id:
                other_model += 1
                continue
            filtered_chunks.append(c)
            chunk_embeddings.append(emb)

    if other_model:
        logger.warning(
            "Semantic search skipped %d chunks indexed with another embedding model; "
            "re-indexing them in the background.",
            other_model,
        )
        index.start_auto_reindex(_app_config)
    if not filtered_chunks:
        return {"data": [], "total": 0}

    chunk_embeddings_np = np.array(chunk_embeddings, dtype=np.float32)
    norms = np.linalg.norm(chunk_embeddings_np, axis=1)
    q_norm = np.linalg.norm(query_embedding)

    norms[norms == 0] = 1.0
    if q_norm == 0:
        q_norm = 1.0

    similarities = np.dot(chunk_embeddings_np, query_embedding) / (norms * q_norm)
    top_indices = np.argsort(similarities)[::-1]

    results = []
    for idx in top_indices:
        sim = float(similarities[idx])
        if sim < 0.15:  # lower threshold to allow more results
            continue

        c = filtered_chunks[idx]
        results.append(
            {
                "session_id": c["session_id"],
                "type": c["type"],
                "index": c["index"],
                "text": c["text"],
                "score": sim,
            }
        )

    sliced_results = results[offset : offset + limit]
    return {"data": sliced_results, "total": len(results)}


@app.get("/tags", dependencies=[Depends(verify_api_key)])
def get_tags():
    from core.sessions import store

    all_tags = {tag for s in store.list_sessions() for tag in s.get("tags", [])}
    return {"data": sorted(all_tags)}


@app.get("/sessions", dependencies=[Depends(verify_api_key)])
def get_sessions(limit: int = 20, offset: int = 0):
    from core.sessions import store

    sessions = store.list_sessions()  # newest first
    results = [
        {
            "id": s.get("id"),
            "name": s.get("name") or s.get("title") or "",
            "timestamp": s.get("updated_at"),
            "tags": s.get("tags", []),
        }
        for s in sessions[offset : offset + limit]
    ]
    return {"data": results, "total": len(sessions)}


@app.get("/sessions/{session_id}", dependencies=[Depends(verify_api_key)])
def get_session(session_id: str):
    from core.sessions import store

    session_data = store.read_session(session_id)
    if not session_data:
        raise HTTPException(status_code=404, detail="Session not found")

    history = session_data.get("history", [])
    return {
        "id": session_id,
        "name": session_data.get("name") or session_data.get("title") or "",
        "tags": session_data.get("tags", []),
        "history": [
            msg if isinstance(msg, dict) else msg.model_dump_json() for msg in history
        ],
    }


@app.get("/sessions/{session_id}/export", dependencies=[Depends(verify_api_key)])
def export_session_route(session_id: str, fmt: str = Query("md", alias="format")):
    from fastapi.responses import PlainTextResponse

    from core.sessions.export import EXPORT_FORMATS, export_session

    if fmt not in EXPORT_FORMATS:
        raise HTTPException(
            status_code=400, detail=f"format must be one of {EXPORT_FORMATS}"
        )
    content = export_session(session_id, fmt)
    if content is None:
        raise HTTPException(status_code=404, detail="Session not found")
    media_type = "application/json" if fmt == "json" else "text/markdown"
    return PlainTextResponse(content, media_type=media_type)


# Active websocket connections list for push updates
_active_websockets: list[WebSocket] = []


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    # Same key as the HTTP routes: in the Authorization header (the Android app)
    # or as ?key= for clients that cannot set headers on a WebSocket.
    supplied = websocket.headers.get("authorization") or websocket.query_params.get(
        "key"
    )
    if not key_matches(supplied, _api_key):
        # Closing before accept() rejects the handshake (HTTP 403).
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    await websocket.accept()

    _active_websockets.append(websocket)
    # Trigger handle connect
    resp = _handle_connect(_app_config)
    await websocket.send_text(json.dumps(resp))

    try:
        while True:
            data_str = await websocket.receive_text()
            try:
                data = json.loads(data_str)
            except json.JSONDecodeError as exc:
                await websocket.send_text(
                    json.dumps({"type": "error", "message": f"Invalid JSON: {exc}"})
                )
                continue

            msg_type = data.get("type")
            if not msg_type:
                await websocket.send_text(
                    json.dumps({"type": "error", "message": "Missing 'type' field"})
                )
                continue

            # Called within this iteration; d=data binds the current message explicitly.
            handlers = {
                "action": lambda d=data: _handle_action(d, _app_config),
                "mouse_move": lambda d=data: _handle_mouse_move(d, _app_config),
                "mouse_click": lambda d=data: _handle_mouse_click(d, _app_config),
                "mouse_double_click": lambda d=data: _handle_mouse_double_click(
                    d, _app_config
                ),
                "mouse_drag_start": lambda d=data: _handle_mouse_drag_start(
                    _app_config
                ),
                "mouse_drag_end": lambda d=data: _handle_mouse_drag_end(_app_config),
                "mouse_scroll": lambda d=data: _handle_mouse_scroll(d, _app_config),
                "keyboard_type": lambda d=data: _handle_keyboard_type(d, _app_config),
                "response_image_ack": lambda d=data: (
                    rc_server.handle_response_image_ack()
                ),
                "set_transcription_language": lambda d=data: (
                    _handle_set_transcription_language(d, _app_config)
                ),
            }

            handler = handlers.get(msg_type)
            if handler is None:
                await websocket.send_text(
                    json.dumps(
                        {
                            "type": "error",
                            "message": f"Unknown message type: {msg_type}",
                        }
                    )
                )
                continue

            # Handlers block (pyautogui, keyboard, disk); keep the loop free for
            # other clients. Awaiting each one keeps this client's events in order.
            response = await asyncio.to_thread(handler)
            if response:
                await websocket.send_text(json.dumps(response))

    except WebSocketDisconnect:
        logger.info("WebSocket client disconnected")
    except Exception as exc:
        logger.debug("WebSocket connection error: %s", exc)
    finally:
        _active_websockets.remove(websocket)
        if len(_active_websockets) == 0:
            _handle_disconnect()


async def broadcast_state(state: dict[str, dict[str, bool]]):
    with _response_image_lock:
        has_image = rc_server.has_new_response_image

    message = json.dumps(
        {
            "type": "state_update",
            "buttons": state,
            "has_new_response_image": has_image,
            "transcription_language": _app_config.get("transcription_language", "en"),
            "periodic_screenshots_enabled": _app_config.get(
                "periodic_screenshots_enabled", False
            ),
        }
    )

    for ws in list(_active_websockets):
        try:
            await ws.send_text(message)
        except Exception as exc:
            # The receive loop removes it once the disconnect surfaces there.
            logger.debug("State push to a WebSocket client failed: %s", exc)


class APIServer:
    def __init__(
        self, host: str = "127.0.0.1", port: int = 3031, config: dict | None = None
    ):
        self.host = host
        self.port = port
        global _app_config, _api_key
        _app_config = config or {}
        _api_key = _app_config.get("api_server_key", "")
        self.is_running = False
        self._server_thread: threading.Thread | None = None
        self._uvicorn_server: uvicorn.Server | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def start(self):
        if self.is_running:
            return

        self.is_running = True
        self._server_thread = threading.Thread(
            target=self._run_server, daemon=True, name="APIServer"
        )
        self._server_thread.start()
        logger.info("API server starting on http://%s:%s", self.host, self.port)

    def _run_server(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)

        config = uvicorn.Config(
            app=app, host=self.host, port=self.port, log_level="warning"
        )
        self._uvicorn_server = uvicorn.Server(config)

        try:
            self._loop.run_until_complete(self._uvicorn_server.serve())
        except Exception as exc:
            logger.error("API Server error: %s", exc)
        finally:
            self.is_running = False

    def schedule_push_state(self, state: dict[str, dict[str, bool]]):
        if self._loop and self.is_running:
            asyncio.run_coroutine_threadsafe(broadcast_state(state), self._loop)

    def stop(self):
        if not self.is_running:
            return

        mouse_blocker.unblock()
        self.is_running = False

        if self._uvicorn_server and self._loop:
            self._uvicorn_server.should_exit = True

        if self._server_thread:
            self._server_thread.join(timeout=5)

        logger.info("API server stopped")


api_server_instance: APIServer | None = None


def start_api_server(
    host: str = "127.0.0.1",
    port: int = 3031,
    config: dict | None = None,
    status_provider=None,
) -> APIServer:
    """Start the server; ``status_provider`` returns live engine names for /health."""
    global api_server_instance, _status_provider
    if status_provider is not None:
        _status_provider = status_provider
    if api_server_instance is None:
        api_server_instance = APIServer(host, port, config)

    assert api_server_instance is not None

    api_server_instance.start()
    return api_server_instance


def stop_api_server() -> None:
    global api_server_instance
    if api_server_instance:
        api_server_instance.stop()
        api_server_instance = None


def current_pairing() -> dict[str, Any]:
    """What a phone needs to connect to the running server (for the pairing dialog)."""
    from core.remote_auth import pairing_address, pairing_uri

    server = api_server_instance
    if server is None or not server.is_running:
        return {"running": False}
    address = pairing_address(server.host)
    return {
        "running": True,
        "bind_host": server.host,
        "address": address,
        "port": server.port,
        "key": _api_key,
        "uri": pairing_uri(address, server.port, _api_key) if address else None,
    }
