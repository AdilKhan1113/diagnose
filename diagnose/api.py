"""Local web API for the UI. Binds to 127.0.0.1 only (see `diagnose serve`).

Security for a localhost service:
  * Host header must be localhost/127.0.0.1: blocks DNS-rebinding attacks, where a malicious website
    points its own domain at 127.0.0.1 to reach local services from the browser.
  * State-changing requests must carry JSON and, when the browser sends an Origin, it must be this server:
    a random website can't start diagnoses through the user's browser (cross-site request forgery).
  * No CORS headers are sent, so other origins can't read responses.
Even so, the worst a request could do is run the same read-only tests the user can run themselves.

Endpoints
  GET  /api/health                      liveness
  GET  /api/meta                        hypotheses, tests and demo scenarios
  POST /api/sessions                    start a diagnosis {mode, scenario, target, allow_slow, lam, threshold}
  GET  /api/sessions/{id}/events        server-sent events: started, chose, observed, finished, error
  GET  /api/sessions/{id}/report        ticket report (?format=md|html|json&redact=true)
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import uuid
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from diagnose import __version__
from diagnose.engine.policy import PolicyConfig
from diagnose.engine.session import Session, SessionResult
from diagnose.knowledge import KnowledgeBase, load_knowledge
from diagnose.probes import get_prober
from diagnose.probes.base import Prober
from diagnose.probes.fake import FakeProber, list_scenarios, load_scenario
from diagnose.report import build, render


def _web_dist() -> Path:
    """The built UI: $DIAGNOSE_WEB_DIST, else the copy inside the package (wheel), else web/dist (checkout)."""
    override = os.environ.get("DIAGNOSE_WEB_DIST")
    if override:
        return Path(override).resolve()
    packaged = Path(__file__).parent / "web_dist"
    return packaged if packaged.is_dir() else Path(__file__).resolve().parents[1] / "web" / "dist"


WEB_DIST = _web_dist()
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]", "testserver"}
MAX_SESSIONS = 20


class StartRequest(BaseModel):
    mode: Literal["demo", "live"] = "demo"
    scenario: str | None = None
    target: str | None = Field(default=None, max_length=500)
    allow_slow: bool = False
    lam: float = Field(default=1.0, ge=0.0, le=4.0)
    threshold: float = Field(default=0.90, ge=0.5, le=1.0)
    pace: float = Field(default=0.6, ge=0.0, le=2.0)


@dataclass
class Run:
    id: str
    events: list[dict[str, Any]] = field(default_factory=list)
    done: bool = False
    result: SessionResult | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)


def _host_only(value: str) -> str:
    value = value.strip().lower()
    if value.startswith("["):
        return value.split("]")[0] + "]"
    return value.split(":")[0]


def create_app(kb: KnowledgeBase | None = None, live_prober: Callable[[], Prober] = get_prober) -> FastAPI:
    knowledge = kb or load_knowledge()
    app = FastAPI(title="Diagnose", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    runs: OrderedDict[str, Run] = OrderedDict()

    @app.middleware("http")
    async def local_only(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        if _host_only(request.headers.get("host", "")) not in LOCAL_HOSTS:
            return PlainTextResponse("Diagnose only answers on localhost.", status_code=400)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin is not None and _host_only(origin.split("://")[-1]) not in LOCAL_HOSTS:
                return PlainTextResponse("Cross-site requests are not allowed.", status_code=403)
            if not request.headers.get("content-type", "").startswith("application/json"):
                return PlainTextResponse("Send JSON.", status_code=415)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/api/meta")
    def meta() -> dict[str, Any]:
        return {
            "version": __version__,
            "hypotheses": [{"id": h.id, "name": h.name} for h in knowledge.hypotheses],
            "tests": [
                {"id": t.id, "name": t.name, "cost": t.cost, "opt_in": t.opt_in} for t in knowledge.tests
            ],
            "scenarios": [
                {
                    "id": s.id,
                    "title": s.title,
                    "story": " ".join(s.story.split()),
                    "truth": s.truth,
                    "os": s.os,
                }
                for s in list_scenarios()
            ],
        }

    def _worker(run: Run, session: Session) -> None:
        try:
            for ev in session.events():
                with run.lock:
                    run.events.append(ev.model_dump(mode="json"))
            run.result = session.result
        except Exception as exc:  # report, don't crash the server
            with run.lock:
                run.events.append({"type": "error", "message": f"{type(exc).__name__}: {exc}"})
        finally:
            run.done = True

    @app.post("/api/sessions", status_code=201)
    def start(req: StartRequest) -> dict[str, str]:
        prober: Prober
        target = req.target
        if req.mode == "demo":
            if not req.scenario:
                raise HTTPException(422, "a demo needs a scenario")
            try:
                scenario = load_scenario(req.scenario)
            except (FileNotFoundError, ValueError) as exc:
                raise HTTPException(404, f"no scenario {req.scenario!r}") from exc
            prober = FakeProber(scenario, knowledge, pace=req.pace)
            target = target or scenario.target
        else:
            prober = live_prober()
        try:
            session = Session(
                knowledge,
                prober,
                target=target,
                config=PolicyConfig(threshold=req.threshold, lam=req.lam, allow_opt_in=req.allow_slow),
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        run = Run(id=uuid.uuid4().hex)
        runs[run.id] = run
        while len(runs) > MAX_SESSIONS:
            runs.popitem(last=False)
        threading.Thread(
            target=_worker, args=(run, session), daemon=True, name=f"diagnose-{run.id[:6]}"
        ).start()
        return {"id": run.id}

    def _get(run_id: str) -> Run:
        run = runs.get(run_id)
        if run is None:
            raise HTTPException(404, "unknown session")
        return run

    @app.get("/api/sessions/{run_id}/events")
    async def events(run_id: str, request: Request) -> StreamingResponse:
        run = _get(run_id)
        start_at = int(request.headers.get("last-event-id", "-1")) + 1

        async def stream() -> AsyncIterator[str]:
            i = start_at
            yield "retry: 1000\n\n"
            while True:
                with run.lock:
                    pending = run.events[i:]
                for ev in pending:
                    yield f"id: {i}\nevent: {ev['type']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
                    i += 1
                if run.done and i >= len(run.events):
                    return
                if await request.is_disconnected():
                    return
                await asyncio.sleep(0.05)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/sessions/{run_id}/report")
    def report(run_id: str, format: Literal["md", "html", "json"] = "md", redact: bool = False) -> Response:
        run = _get(run_id)
        if run.result is None:
            raise HTTPException(409, "the diagnosis hasn't finished yet")
        text = render(build(run.result, redact=redact), format)
        media = {"md": "text/markdown", "html": "text/html", "json": "application/json"}[format]
        return Response(text, media_type=f"{media}; charset=utf-8")

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)

    web_dist = _web_dist()
    if web_dist.is_dir():

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> FileResponse:
            candidate = (web_dist / path).resolve()
            if path and candidate.is_file() and web_dist.resolve() in candidate.parents:
                return FileResponse(candidate)
            return FileResponse(web_dist / "index.html")

    else:

        @app.get("/", include_in_schema=False)
        def no_ui() -> PlainTextResponse:
            return PlainTextResponse("The web UI isn't built. Run `make web` (or `npm run build` in web/).")

    return app
