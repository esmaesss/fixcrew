"""A small web server for the dashboard. It listens on this computer only."""

import json
import queue
import threading
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from fixcrew.config import ConfigError
from fixcrew.local import ConsentNeeded, NotAllowed, Workspace
from fixcrew.ports import ServiceError

STATIC = Path(__file__).parent / "static"
POLICY = (
    "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)


class Question(BaseModel):
    question: Annotated[str, Field(min_length=1, max_length=4000)]
    chat_id: str | None = None


class Bug(BaseModel):
    title: Annotated[str, Field(max_length=300)] = ""
    body: Annotated[str, Field(max_length=20_000)] = ""
    demo: bool = False
    may_edit_tests: bool = False


class Token(BaseModel):
    token: str


def create_app(workspace: Workspace, port: int = 8765) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    @app.middleware("http")
    async def protect(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Stop other websites from using the dashboard through the user's browser."""
        allowed = request.headers.get("host") in hosts
        if request.method not in ("GET", "HEAD"):
            origin = request.headers.get("origin")
            allowed = (
                allowed
                and request.headers.get("x-fixcrew") == "1"
                and (origin is None or origin.removeprefix("http://") in hosts)
            )
        if not allowed:
            return JSONResponse({"error": "Not allowed from here"}, 403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = POLICY
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-cache"
        return response

    @app.exception_handler(ConsentNeeded)
    async def consent_needed(request: Request, error: ConsentNeeded) -> Response:
        return JSONResponse({"error": str(error), "consent": True}, 409)

    @app.exception_handler(NotAllowed)
    async def not_allowed(request: Request, error: NotAllowed) -> Response:
        return JSONResponse({"error": str(error)}, 409)

    @app.exception_handler(ConfigError)
    async def bad_config(request: Request, error: ConfigError) -> Response:
        return JSONResponse({"error": str(error)}, 400)

    @app.exception_handler(KeyError)
    async def not_found(request: Request, error: KeyError) -> Response:
        return JSONResponse({"error": "Not found"}, 404)

    @app.get("/api/status")
    def status() -> dict[str, Any]:
        return workspace.status()

    @app.post("/api/consent")
    def consent() -> dict[str, bool]:
        workspace.give_consent()
        threading.Thread(target=workspace.prepare_index, daemon=True).start()
        return {"consent": True}

    @app.get("/api/chats")
    def chats() -> list[dict[str, Any]]:
        return [chat.model_dump(exclude={"turns"}) for chat in workspace.conversations()]

    @app.get("/api/chats/{chat_id}")
    def chat(chat_id: str) -> dict[str, Any]:
        return workspace.conversation(chat_id).model_dump()

    @app.delete("/api/chats/{chat_id}")
    def delete_chat(chat_id: str) -> dict[str, bool]:
        workspace.delete_conversation(chat_id)
        return {"deleted": True}

    @app.post("/api/ask")
    def ask(question: Question) -> StreamingResponse:
        """Send one JSON object per line: progress first, then the answer or an error."""
        if not workspace.consent:
            raise ConsentNeeded("Agree first that parts of the code are sent to the models")
        if question.chat_id:
            workspace.conversation(question.chat_id)  # A 404 now, not in the middle.
        events: queue.Queue[dict[str, Any] | None] = queue.Queue()

        def work() -> None:
            # Goes on when the page is closed: the answer is waiting in the history.
            try:
                chat, answer = workspace.ask(
                    question.question,
                    question.chat_id,
                    lambda kind, detail: events.put({"progress": kind, "detail": detail}),
                )
                sources = [source.model_dump() for source in answer.sources]
                events.put({"chat_id": chat.id, "answer": {**asdict(answer), "sources": sources}})
            except (ServiceError, NotAllowed, ConfigError) as error:
                events.put({"error": str(error)})
            except Exception as error:
                events.put({"error": f"Unexpected {type(error).__name__}"})
                raise
            finally:
                events.put(None)

        threading.Thread(target=work, daemon=True).start()

        def lines() -> Iterator[str]:
            while (event := events.get()) is not None:
                yield json.dumps(event, ensure_ascii=False) + "\n"

        return StreamingResponse(lines(), media_type="application/x-ndjson")

    @app.get("/api/runs")
    def runs() -> list[dict[str, Any]]:
        fields = {
            "id", "issue", "started_at", "finished_at", "status", "demo", "active", "outcome",
            "reason", "tokens", "attempts", "commit", "undone_by",
        }  # fmt: skip
        return [run.model_dump(include=fields) for run in workspace.runs()]

    @app.get("/api/runs/{run_id}")
    def run(run_id: str) -> dict[str, Any]:
        return workspace.run(run_id).model_dump()

    @app.post("/api/runs")
    def start(bug: Bug) -> dict[str, str]:
        title = "Demo" if bug.demo else bug.title
        run = workspace.start_run(title, bug.body, demo=bug.demo, may_edit_tests=bug.may_edit_tests)
        return {"id": run.id}

    @app.post("/api/runs/{run_id}/approve-plan")
    def approve(run_id: str) -> dict[str, str]:
        return {"id": workspace.approve_plan(run_id).id}

    @app.post("/api/runs/{run_id}/prepare/{action}")
    def prepare(run_id: str, action: Literal["apply", "undo"]) -> dict[str, Any]:
        return workspace.prepare(action, run_id)

    @app.post("/api/confirm")
    def confirm(token: Token) -> dict[str, Any]:
        return workspace.confirm(token.token).model_dump()

    @app.get("/")
    def page() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def serve(workspace: Workspace, port: int) -> None:
    import uvicorn

    print(f"FixCrew is open at http://localhost:{port} (stop it with Ctrl+C)")
    threading.Thread(target=workspace.prepare_index, daemon=True).start()
    workspace.client.warm_up()
    uvicorn.run(create_app(workspace, port), host="127.0.0.1", port=port, log_level="warning")
