"""Serve the same login card locally when the MCP App is unavailable in a chat."""

import asyncio
import json
import socket
from contextlib import asynccontextmanager, suppress
from importlib.resources import files
from secrets import token_urlsafe

import uvicorn
from anyio import CancelScope
from pydantic import BaseModel, ConfigDict, StrictBool, ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from .local_server import LocalServer
from .login import LoginSession
from .models import ExportRequest
from .models.browser import SessionExtensionRequest
from .soft_token import SoftTokenStore
from .soft_token_login import SoftTokenLogin
from .statements import StatementError, StatementStore

_HOST = "127.0.0.1"
_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'"
    ),
}


class _CardAppCodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    choose_after_login: StrictBool = True
    use_preferred: StrictBool = False


class _CardOpenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    retry_checking: StrictBool = False


def create_card(
    session: LoginSession,
    host: str,
    prefix: str,
    soft_login: SoftTokenLogin | None = None,
    *,
    manage_sessions: bool = True,
) -> Starlette:
    html = files("abnamro_mcp").joinpath("login_card.html").read_text(encoding="utf-8")
    html = html.replace('<html lang="nl">', '<html lang="nl" data-local-card>', 1)
    operations = {
        "abnamro_login_status": session.status,
        "abnamro_continue_session": session.continue_session,
        "abnamro_sign_out": session.sign_out,
        "abnamro_open_pdf_download": session.open_pdf_download,
        "abnamro_list_download_accounts": session.accounts,
    }

    @asynccontextmanager
    async def lifespan(_app: Starlette):
        try:
            yield
        finally:
            if manage_sessions:
                await session.close()
                if soft_login is not None:
                    await soft_login.close()

    async def page(request: Request) -> Response:
        if request.headers.get("host") != host:
            return Response(status_code=403)
        return HTMLResponse(html, headers=_HEADERS)

    async def call(request: Request) -> Response:
        if (
            request.headers.get("host") != host
            or request.headers.get("origin") != f"http://{host}"
            or request.headers.get("x-abn-amro-card") != "1"
        ):
            return Response(status_code=403)

        name = request.path_params["name"]
        try:
            if name in operations:
                result = await operations[name]()
            elif name == "abnamro_soft_token_login_status" and soft_login is not None:
                result = soft_login.status()
            elif name in {
                "abnamro_open_login",
                "abnamro_export_transactions",
                "abnamro_set_session_extension",
            } or (name == "abnamro_open_soft_token_login" and soft_login is not None):
                body = bytearray()
                async for chunk in request.stream():
                    if len(body) + len(chunk) > 1024:
                        return Response(status_code=413)
                    body.extend(chunk)
                if name == "abnamro_open_login":
                    options = _CardOpenRequest.model_validate_json(body or b"{}")
                    result = await session.open(retry_checking=options.retry_checking)
                elif name == "abnamro_export_transactions":
                    result = await session.export(ExportRequest.model_validate_json(body))
                elif name == "abnamro_set_session_extension":
                    result = await session.set_session_extension(
                        SessionExtensionRequest.model_validate_json(body)
                    )
                else:
                    assert soft_login is not None
                    options = _CardAppCodeRequest.model_validate_json(body or b"{}")
                    result = await soft_login.start(
                        choose_after_login=options.choose_after_login,
                        use_preferred=options.use_preferred,
                    )
            else:
                return Response(status_code=404)
        except ValidationError:
            return JSONResponse({"isError": True}, status_code=400, headers=_HEADERS)
        except StatementError:
            return JSONResponse({"isError": True}, status_code=409, headers=_HEADERS)
        return JSONResponse(result.model_dump(mode="json"), headers=_HEADERS)

    return Starlette(
        routes=[Route(prefix, page), Route(prefix + "/{name}", call, methods=["POST"])],
        lifespan=lifespan,
    )


class LocalLoginCard:
    def __init__(self, login: LoginSession, soft_login: SoftTokenLogin) -> None:
        self._login = login
        self._soft_login = soft_login
        self._lock = asyncio.Lock()
        self._server: LocalServer | None = None
        self._task: asyncio.Task[None] | None = None
        self._url: str | None = None

    async def open(self) -> str:
        async with self._lock:
            if self._task is not None and not self._task.done() and self._url is not None:
                return self._url
            await self._stop()
            listener = socket.socket()
            try:
                listener.bind((_HOST, 0))
            except OSError:
                listener.close()
                raise StatementError("The local sign-in page could not start.") from None
            host = f"{_HOST}:{listener.getsockname()[1]}"
            prefix = "/" + token_urlsafe(24)
            app = create_card(self._login, host, prefix, self._soft_login, manage_sessions=False)
            server = self._server = LocalServer(
                uvicorn.Config(
                    app,
                    access_log=False,
                    log_level="warning",
                    proxy_headers=False,
                    timeout_graceful_shutdown=3,
                )
            )

            async def serve() -> None:
                with listener:
                    await server.serve(sockets=[listener])

            self._task = asyncio.create_task(serve())
            try:
                await server.wait_until_started(self._task)
            except asyncio.CancelledError:
                with CancelScope(shield=True):
                    await self._stop()
                raise
            except (StatementError, TimeoutError, OSError):
                with suppress(OSError):
                    await self._stop()
                raise StatementError("The local sign-in page could not start.") from None
            self._url = f"http://{host}{prefix}"
            return self._url

    async def close(self) -> None:
        async with self._lock:
            await self._stop()

    async def _stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        try:
            if self._task is not None:
                await self._task
        finally:
            self._task = None
            self._server = None
            self._url = None


async def serve_card(store: StatementStore) -> None:
    with socket.socket() as listener:
        listener.bind((_HOST, 0))
        host = f"{_HOST}:{listener.getsockname()[1]}"
        prefix = "/" + token_urlsafe(24)
        soft_login = SoftTokenLogin(SoftTokenStore(store.directory.parent / "soft-token"))
        app = create_card(LoginSession(store), host, prefix, soft_login)
        print(json.dumps({"url": f"http://{host}{prefix}"}), flush=True)
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning"))
        await server.serve(sockets=[listener])
