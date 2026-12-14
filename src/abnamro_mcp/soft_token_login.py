"""One-use, browser-local credential entry for read-only soft-token imports."""

import asyncio
import socket
import webbrowser
from contextlib import suppress
from importlib.resources import files
from secrets import token_urlsafe
from typing import Literal
from uuid import uuid4

import uvicorn
from pydantic import BaseModel, ConfigDict, StrictBool, TypeAdapter, ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from .app_code_client import AppCodeSession
from .app_code_preferences import AppCodePreferenceStore
from .credential_store import (
    LEGACY_PROFILE_ID,
    AppCodeCredentialStore,
    AppCodeProfileSelectionRequired,
    keychain_available,
)
from .endpoint_checks import probe_app_code_session
from .local_server import LocalServer
from .models.common import AccountId
from .models.diagnostics import EndpointProbeScope
from .models.mutations import BankAmountSearch
from .models.soft_token import (
    AppCodeAccountChoice,
    AppCodeCredentialAction,
    AppCodeLiveBalance,
    AppCodePreferences,
    AppCodeProfileId,
    SoftTokenCredentials,
    SoftTokenLoginPhase,
    SoftTokenLoginStatus,
    SoftTokenReceipt,
)
from .mutations import BankAmountSearchMismatch
from .soft_token import SoftTokenStore, fetch_with_credentials, save_app_code_snapshot
from .statements import StatementError

_HOST = "127.0.0.1"
_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
}


class _EnteredCredentials(SoftTokenCredentials):
    model_config = ConfigDict(extra="forbid")
    remember: StrictBool = False
    preferences: AppCodePreferences | None = None


class _UseSavedCredentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    use_saved: StrictBool
    preferences: AppCodePreferences | None = None
    profile_id: AppCodeProfileId | None = None


class _DisablePreferredLogin(BaseModel):
    model_config = ConfigDict(extra="forbid")

    disable_preferred_login: StrictBool


class _ForgetSavedCredentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    forget_saved: StrictBool
    profile_id: AppCodeProfileId | None = None


class _ListSavedProfiles(BaseModel):
    model_config = ConfigDict(extra="forbid")

    list_saved_profiles: StrictBool


class _AfterLogin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    after_login: Literal["accounts", "fetch", "probe", "done"]
    account_id: AccountId | None = None


_SUBMISSION = TypeAdapter(
    _EnteredCredentials
    | _UseSavedCredentials
    | _ForgetSavedCredentials
    | _ListSavedProfiles
    | _AfterLogin
    | _DisablePreferredLogin
)


class SoftTokenLogin:
    def __init__(self, store: SoftTokenStore) -> None:
        self._store = store
        self._preferences = AppCodePreferenceStore(store.directory.parent / ".app-code-settings")
        self._status = SoftTokenLoginStatus(phase=SoftTokenLoginPhase.CLOSED)
        self._server: LocalServer | None = None
        self._task: asyncio.Task[None] | None = None
        self._expiry: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._selection: (
            tuple[
                int,
                AppCodeCredentialAction | None,
                bool,
                EndpointProbeScope | None,
                bool,
                bool,
                bool,
                BankAmountSearch | None,
                bool,
            ]
            | None
        ) = None

    def status(self) -> SoftTokenLoginStatus:
        preferences = self._preferences.read() if keychain_available() else AppCodePreferences()
        return self._status.model_copy(update={"preferences": preferences})

    async def start(
        self,
        pages: int = 1,
        action: AppCodeCredentialAction | None = None,
        *,
        include_payment_models: bool = False,
        endpoint_probe: EndpointProbeScope | None = None,
        choose_after_login: bool = False,
        probe_only: bool = False,
        use_preferred: bool = False,
        bank_amount_search: BankAmountSearch | None = None,
        balance_only: bool = False,
    ) -> SoftTokenLoginStatus:
        if balance_only and (
            pages != 1
            or choose_after_login
            or use_preferred
            or probe_only
            or include_payment_models
            or bank_amount_search is not None
            or endpoint_probe is not None
        ):
            raise StatementError("A balance-only sign-in cannot also import or probe.")
        if probe_only and (endpoint_probe is None or choose_after_login or include_payment_models):
            raise StatementError(
                "A route-only sign-in requires a probe scope and runs immediately after sign-in."
            )
        if probe_only and bank_amount_search is not None:
            raise StatementError("Bank amount search requires a transaction import.")
        async with self._lock:
            if self._status.phase is SoftTokenLoginPhase.READING:
                return self.status()
            automatic = (
                use_preferred
                and choose_after_login
                and action is None
                and self.status().preferences.enabled
            )
            selection = (
                pages,
                action,
                include_payment_models,
                endpoint_probe,
                choose_after_login,
                probe_only,
                automatic,
                bank_amount_search,
                balance_only,
            )
            if (
                self._status.phase
                not in {SoftTokenLoginPhase.WAITING, SoftTokenLoginPhase.AUTHENTICATED}
                or (automatic and self._status.phase is SoftTokenLoginPhase.WAITING)
                or self._selection != selection
            ):
                await self.close()
                await self._listen(*selection)
                self._selection = selection
            url = self._status.url
            assert url is not None
            with suppress(OSError, webbrowser.Error):
                await asyncio.to_thread(webbrowser.open, url, new=1)
            return self.status()

    async def _listen(
        self,
        pages: int,
        action: AppCodeCredentialAction | None,
        include_payment_models: bool,
        endpoint_probe: EndpointProbeScope | None,
        choose_after_login: bool,
        probe_only: bool,
        automatic: bool,
        bank_amount_search: BankAmountSearch | None,
        balance_only: bool,
    ) -> None:
        html = files("abnamro_mcp").joinpath("soft_token_login.html").read_text(encoding="utf-8")
        has_keychain = keychain_available()
        can_save = has_keychain and action in {None, AppCodeCredentialAction.REMEMBER}
        can_use_saved = has_keychain and action in {None, AppCodeCredentialAction.USE_SAVED}
        preferences = self.status().preferences
        preferred_profile = (
            (preferences.profile_id or LEGACY_PROFILE_ID) if preferences.enabled else ""
        )
        can_configure = has_keychain and choose_after_login and not automatic
        if automatic:
            include_payment_models = preferences.read_payment_models
            endpoint_probe = (endpoint_probe or "core") if preferences.probe_endpoints else None
        html = html.replace(
            '<html lang="nl">',
            f'<html lang="nl" data-can-save="{int(can_save)}" '
            f'data-can-use-saved="{int(can_use_saved)}" data-has-keychain="{int(has_keychain)}" '
            f'data-payment-models="{int(include_payment_models)}" '
            f'data-choose-after-login="{int(choose_after_login)}" '
            f'data-probe-only="{int(probe_only)}" '
            f'data-balance-only="{int(balance_only)}" '
            f'data-can-configure="{int(can_configure)}" data-auto-login="{int(automatic)}" '
            f'data-use-preferred="{int(automatic)}" '
            f'data-preferred-login="{int(preferences.enabled)}" '
            f'data-preferred-profile="{preferred_profile}" '
            f'data-allow-save="{int(preferences.save_transactions)}" '
            f'data-allow-models="{int(preferences.read_payment_models)}" '
            f'data-allow-probe="{int(preferences.probe_endpoints)}" '
            f'data-bank-amount="{format(bank_amount_search.amount, ".2f") if bank_amount_search else ""}" '
            f'data-bank-direction="{bank_amount_search.direction if bank_amount_search else ""}" '
            f'data-endpoint-probe="{int(endpoint_probe is not None)}" '
            f'data-extended-probe="{int(endpoint_probe == "extended")}">',
            1,
        )
        listener = socket.socket()
        try:
            listener.bind((_HOST, 0))
        except OSError:
            listener.close()
            raise StatementError("The local sign-in page could not start.") from None
        host = f"{_HOST}:{listener.getsockname()[1]}"
        path = "/" + token_urlsafe(24)
        url = f"http://{host}{path}"
        authenticated: tuple[AppCodeSession, str] | None = None
        account_options: dict[str, str] = {}
        attempted_automatic = False

        def finish_import(
            receipt: SoftTokenReceipt, keychain_save: Literal["saved", "failed"] | None
        ) -> Response:
            self._status = SoftTokenLoginStatus(
                phase=SoftTokenLoginPhase.SAVED, receipt=receipt, keychain_save=keychain_save
            )
            return JSONResponse(
                {
                    "result": "saved",
                    "entry_count": receipt.entry_count,
                    "account_last_four": receipt.account_last_four,
                    "has_more": receipt.has_more,
                    **(
                        {"endpoint_report_available": True}
                        if receipt.endpoint_report_available
                        else {}
                    ),
                    **({"keychain_save": keychain_save} if keychain_save is not None else {}),
                },
                headers=_HEADERS,
            )

        def fail_import(error: OSError | StatementError) -> Response:
            mismatch = isinstance(error, BankAmountSearchMismatch)
            self._status = SoftTokenLoginStatus(
                phase=SoftTokenLoginPhase.FAILED,
                error_code="bank_amount_search_mismatch" if mismatch else None,
            )
            result = "bank_amount_search_mismatch" if mismatch else "failed"
            return JSONResponse({"result": result}, status_code=409, headers=_HEADERS)

        async def finish_probe(
            session: AppCodeSession, iban: str, keychain_save: Literal["saved", "failed"] | None
        ) -> Response:
            try:
                report = await asyncio.to_thread(
                    probe_app_code_session, session, iban, extended=endpoint_probe == "extended"
                )
            except (OSError, StatementError):
                self._status = SoftTokenLoginStatus(phase=SoftTokenLoginPhase.FAILED)
                return JSONResponse({"result": "failed"}, status_code=409, headers=_HEADERS)
            self._status = SoftTokenLoginStatus(
                phase=SoftTokenLoginPhase.PROBED,
                endpoint_report=report,
                keychain_save=keychain_save,
            )
            server.should_exit = True
            return JSONResponse(
                {"result": "probed", **({"keychain_save": keychain_save} if keychain_save else {})},
                headers=_HEADERS,
            )

        async def finish_balance(
            session: AppCodeSession, iban: str, keychain_save: Literal["saved", "failed"] | None
        ) -> Response:
            balance = await asyncio.to_thread(session.read_account_balance, iban)
            server.should_exit = True
            if balance is None:
                self._status = SoftTokenLoginStatus(
                    phase=SoftTokenLoginPhase.FAILED,
                    error_code="balance_unavailable",
                    keychain_save=keychain_save,
                )
                return JSONResponse(
                    {"result": "balance_unavailable", "keychain_save": keychain_save},
                    status_code=409,
                    headers=_HEADERS,
                )
            self._status = SoftTokenLoginStatus(
                phase=SoftTokenLoginPhase.BALANCE_READ,
                live_balance=AppCodeLiveBalance(
                    account_last_four=iban[-4:], **balance.model_dump()
                ),
                keychain_save=keychain_save,
            )
            return JSONResponse(
                {"result": "balance_read", "keychain_save": keychain_save}, headers=_HEADERS
            )

        async def page(request: Request) -> Response:
            if request.headers.get("host") != host:
                return Response(status_code=403, headers=_HEADERS)
            content = html
            if attempted_automatic:
                content = content.replace('data-auto-login="1"', 'data-auto-login="0"', 1)
            if self._status.phase is SoftTokenLoginPhase.AUTHENTICATED:
                sign_in_suffix = authenticated[1][-4:] if authenticated is not None else ""
                content = content.replace(
                    '<html lang="nl" ',
                    f'<html lang="nl" data-authenticated="1" data-sign-in-account="{sign_in_suffix}" ',
                    1,
                )
            return HTMLResponse(content, headers=_HEADERS)

        async def submit(request: Request) -> Response:
            nonlocal authenticated, attempted_automatic
            if (
                request.headers.get("host") != host
                or request.headers.get("origin") != f"http://{host}"
                or request.headers.get("x-abn-amro-soft-token") != "1"
            ):
                return Response(status_code=403, headers=_HEADERS)
            body = bytearray()
            async for data in request.stream():
                if len(body) + len(data) > 1024:
                    return Response(status_code=413, headers=_HEADERS)
                body.extend(data)
            try:
                submitted = _SUBMISSION.validate_json(body)
            except ValidationError:
                return JSONResponse({"result": "invalid"}, status_code=400, headers=_HEADERS)
            finally:
                body.clear()

            if isinstance(submitted, _DisablePreferredLogin):
                if (
                    not submitted.disable_preferred_login
                    or not has_keychain
                    or self._status.phase
                    not in {SoftTokenLoginPhase.WAITING, SoftTokenLoginPhase.AUTHENTICATED}
                ):
                    return JSONResponse({"result": "invalid"}, status_code=400, headers=_HEADERS)
                try:
                    self._preferences.write(AppCodePreferences())
                except (OSError, StatementError):
                    return JSONResponse(
                        {"result": "preferences_failed"}, status_code=409, headers=_HEADERS
                    )
                return JSONResponse({"result": "preferences_disabled"}, headers=_HEADERS)

            if isinstance(submitted, _AfterLogin):
                if (
                    self._status.phase is not SoftTokenLoginPhase.AUTHENTICATED
                    or authenticated is None
                ):
                    return JSONResponse({"result": "closed"}, status_code=409, headers=_HEADERS)
                if submitted.after_login == "probe" and endpoint_probe is None:
                    return JSONResponse({"result": "invalid"}, status_code=400, headers=_HEADERS)
                if submitted.account_id is not None and submitted.after_login != "fetch":
                    return JSONResponse({"result": "invalid"}, status_code=400, headers=_HEADERS)
                if automatic and submitted.after_login != "done":
                    permitted = self._preferences.read()
                    allowed = (
                        permitted.save_transactions
                        if submitted.after_login in {"accounts", "fetch"}
                        else permitted.probe_endpoints
                    )
                    if (
                        not permitted.enabled
                        or (permitted.profile_id or LEGACY_PROFILE_ID) != preferred_profile
                        or not allowed
                    ):
                        return JSONResponse(
                            {"result": "not_permitted"}, status_code=403, headers=_HEADERS
                        )
                session, sign_in_iban = authenticated
                if submitted.after_login == "accounts":
                    previous = self._status
                    self._status = SoftTokenLoginStatus(phase=SoftTokenLoginPhase.READING)
                    account_options.clear()
                    try:
                        choices = await asyncio.to_thread(session.transaction_accounts)
                    except (OSError, StatementError):
                        return JSONResponse(
                            {"result": "accounts_unavailable"}, status_code=409, headers=_HEADERS
                        )
                    finally:
                        self._status = previous
                    choices = {sign_in_iban: choices.get(sign_in_iban), **choices}
                    masked_accounts = []
                    for iban, kind in choices.items():
                        account_id = uuid4().hex
                        account_options[account_id] = iban
                        masked_accounts.append(
                            AppCodeAccountChoice(
                                account_id=account_id,
                                account_last_four=iban[-4:],
                                kind=kind,
                                sign_in_account=iban == sign_in_iban,
                            ).model_dump()
                        )
                    return JSONResponse(
                        {"result": "accounts", "accounts": masked_accounts}, headers=_HEADERS
                    )
                iban = sign_in_iban
                if submitted.account_id is not None:
                    selected_iban = account_options.get(submitted.account_id)
                    if selected_iban is None:
                        return JSONResponse(
                            {"result": "unknown_account"}, status_code=400, headers=_HEADERS
                        )
                    iban = selected_iban
                previous = self._status
                authenticated = None
                if submitted.after_login == "done":
                    self._status = SoftTokenLoginStatus(phase=SoftTokenLoginPhase.CLOSED)
                    server.should_exit = True
                    return JSONResponse({"result": "finished"}, headers=_HEADERS)
                keychain_save = self._status.keychain_save
                self._status = SoftTokenLoginStatus(phase=SoftTokenLoginPhase.READING)
                if submitted.after_login == "probe":
                    return await finish_probe(session, iban, keychain_save)
                try:
                    receipt = await asyncio.to_thread(
                        save_app_code_snapshot,
                        self._store,
                        session,
                        iban,
                        pages,
                        include_payment_models=(
                            include_payment_models and permitted.read_payment_models
                            if automatic
                            else include_payment_models
                        ),
                        endpoint_probe=None if automatic else endpoint_probe,
                        bank_amount_search=bank_amount_search,
                    )
                except (OSError, StatementError) as error:
                    if iban != sign_in_iban and not isinstance(error, BankAmountSearchMismatch):
                        authenticated = (session, sign_in_iban)
                        self._status = previous
                        return JSONResponse(
                            {"result": "account_import_failed"}, status_code=409, headers=_HEADERS
                        )
                    return fail_import(error)
                return finish_import(receipt, keychain_save)

            if self._status.phase is not SoftTokenLoginPhase.WAITING:
                return JSONResponse({"result": "closed"}, status_code=409, headers=_HEADERS)
            if isinstance(submitted, _ListSavedProfiles):
                if not has_keychain or not submitted.list_saved_profiles:
                    return JSONResponse(
                        {"result": "keychain_unavailable"}, status_code=403, headers=_HEADERS
                    )
                try:
                    profiles = await asyncio.to_thread(
                        lambda: AppCodeCredentialStore().list_profiles()
                    )
                except StatementError:
                    return JSONResponse(
                        {"result": "profiles_failed"}, status_code=409, headers=_HEADERS
                    )
                return JSONResponse(
                    {
                        "result": "profiles",
                        "profiles": [profile.model_dump() for profile in profiles],
                    },
                    headers=_HEADERS,
                )
            if isinstance(submitted, _ForgetSavedCredentials):
                return await self._forget(submitted, has_keychain)
            use_saved = isinstance(submitted, _UseSavedCredentials)
            remember = isinstance(submitted, _EnteredCredentials) and submitted.remember
            if isinstance(submitted, _UseSavedCredentials) and not submitted.use_saved:
                return JSONResponse({"result": "invalid"}, status_code=400, headers=_HEADERS)
            if (use_saved and not can_use_saved) or (remember and not can_save):
                return JSONResponse(
                    {"result": "keychain_unavailable"}, status_code=403, headers=_HEADERS
                )
            requested_preferences = submitted.preferences
            if requested_preferences is not None and (
                not can_configure or (requested_preferences.enabled and not (remember or use_saved))
            ):
                return JSONResponse(
                    {"result": "preferences_require_saved_login"}, status_code=400, headers=_HEADERS
                )
            if automatic and use_saved:
                configured = self._preferences.read()
                if (
                    not configured.enabled
                    or (configured.profile_id or LEGACY_PROFILE_ID) != preferred_profile
                    or submitted.profile_id not in {None, preferred_profile}
                ):
                    return JSONResponse(
                        {"result": "not_permitted"}, status_code=403, headers=_HEADERS
                    )
                attempted_automatic = True
            self._status = SoftTokenLoginStatus(phase=SoftTokenLoginPhase.READING)
            keychain_save = None
            selected_profile = None
            try:
                if isinstance(submitted, _UseSavedCredentials):
                    profile_id = preferred_profile if automatic else submitted.profile_id
                    selected = await asyncio.to_thread(
                        lambda: AppCodeCredentialStore().read(profile_id)
                    )
                    if selected is None:
                        self._status = SoftTokenLoginStatus(
                            phase=SoftTokenLoginPhase.WAITING, url=url
                        )
                        return JSONResponse(
                            {"result": "no_saved_credentials"}, status_code=404, headers=_HEADERS
                        )
                    selected_profile, credentials = selected
                else:
                    credentials = submitted
                if choose_after_login or probe_only or balance_only:
                    session = AppCodeSession()
                    await asyncio.to_thread(session.sign_in, credentials)
                    authenticated = (session, credentials.iban)
                else:
                    receipt = await asyncio.to_thread(
                        fetch_with_credentials,
                        self._store,
                        None,
                        pages,
                        credentials,
                        include_payment_models=include_payment_models,
                        endpoint_probe=endpoint_probe,
                        bank_amount_search=bank_amount_search,
                    )
            except AppCodeProfileSelectionRequired as selection:
                self._status = SoftTokenLoginStatus(phase=SoftTokenLoginPhase.WAITING, url=url)
                return self._select_profile_response(selection)
            except (OSError, StatementError) as error:
                if automatic and use_saved:
                    self._status = SoftTokenLoginStatus(phase=SoftTokenLoginPhase.WAITING, url=url)
                    return JSONResponse(
                        {"result": "saved_login_failed"}, status_code=409, headers=_HEADERS
                    )
                return fail_import(error)

            if remember:
                try:
                    selected_profile = await asyncio.to_thread(
                        lambda: AppCodeCredentialStore().save(credentials)
                    )
                    keychain_save = "saved"
                except (OSError, StatementError):
                    keychain_save = "failed"
            preferences_saved = None
            if requested_preferences is not None:
                try:
                    if selected_profile is not None:
                        self._preferences.write(
                            requested_preferences.model_copy(
                                update={"profile_id": selected_profile.profile_id}
                            )
                        )
                        preferences_saved = True
                    else:
                        preferences_saved = False
                except (OSError, StatementError):
                    preferences_saved = False
            if authenticated is not None:
                if probe_only or balance_only:
                    session, iban = authenticated
                    authenticated = None
                    if balance_only:
                        return await finish_balance(session, iban, keychain_save)
                    return await finish_probe(session, iban, keychain_save)
                self._status = SoftTokenLoginStatus(
                    phase=SoftTokenLoginPhase.AUTHENTICATED, url=url, keychain_save=keychain_save
                )
                return JSONResponse(
                    {
                        "result": "authenticated",
                        "keychain_save": keychain_save,
                        "preferences_saved": preferences_saved,
                        "profile_id": selected_profile.profile_id if selected_profile else None,
                        "account_last_four": authenticated[1][-4:],
                    },
                    headers=_HEADERS,
                )
            return finish_import(receipt, keychain_save)

        app = Starlette(routes=[Route(path, page), Route(path, submit, methods=["POST"])])
        server = self._server = LocalServer(
            uvicorn.Config(
                app,
                access_log=False,
                log_level="warning",
                proxy_headers=False,
            )
        )

        async def serve() -> None:
            nonlocal authenticated
            try:
                with listener:
                    await server.serve(sockets=[listener])
            finally:
                authenticated = None

        self._task = asyncio.create_task(serve())
        try:
            await server.wait_until_started(self._task)
        except (StatementError, TimeoutError):
            await self.close()
            raise StatementError("The local sign-in page could not start.") from None
        self._status = SoftTokenLoginStatus(phase=SoftTokenLoginPhase.WAITING, url=url)
        self._expiry = asyncio.create_task(self._expire(server))

    async def _forget(self, submitted: _ForgetSavedCredentials, has_keychain: bool) -> Response:
        if not submitted.forget_saved:
            return JSONResponse({"result": "invalid"}, status_code=400, headers=_HEADERS)
        if not has_keychain:
            return JSONResponse(
                {"result": "keychain_unavailable"}, status_code=403, headers=_HEADERS
            )
        waiting = self._status
        self._status = SoftTokenLoginStatus(phase=SoftTokenLoginPhase.READING)
        try:
            deleted = await asyncio.to_thread(
                lambda: AppCodeCredentialStore().delete(submitted.profile_id)
            )
            preferences = self._preferences.read()
            if deleted is not None and (preferences.profile_id or LEGACY_PROFILE_ID) == deleted:
                self._preferences.write(AppCodePreferences())
        except AppCodeProfileSelectionRequired as selection:
            return self._select_profile_response(selection)
        except (OSError, StatementError):
            return JSONResponse({"result": "forget_failed"}, status_code=409, headers=_HEADERS)
        finally:
            self._status = waiting
        return JSONResponse(
            {"result": "forgotten" if deleted else "already_absent", "profile_id": deleted},
            headers=_HEADERS,
        )

    @staticmethod
    def _select_profile_response(error: AppCodeProfileSelectionRequired) -> Response:
        return JSONResponse(
            {
                "result": "profile_required",
                "profiles": [profile.model_dump() for profile in error.profiles],
            },
            status_code=409,
            headers=_HEADERS,
        )

    async def _expire(self, server: LocalServer) -> None:
        await asyncio.sleep(300)
        while self._status.phase is SoftTokenLoginPhase.READING:
            await asyncio.sleep(0.25)
        if self._status.phase in {SoftTokenLoginPhase.WAITING, SoftTokenLoginPhase.AUTHENTICATED}:
            self._status = SoftTokenLoginStatus(phase=SoftTokenLoginPhase.EXPIRED)
        server.should_exit = True

    async def close(self) -> None:
        if self._expiry is not None:
            self._expiry.cancel()
            with suppress(asyncio.CancelledError):
                await self._expiry
            self._expiry = None
        if self._server is not None:
            self._server.should_exit = True
        if self._task is not None:
            await self._task
            self._task = None
        self._server = None
        if self._status.phase in {SoftTokenLoginPhase.WAITING, SoftTokenLoginPhase.AUTHENTICATED}:
            self._status = SoftTokenLoginStatus(phase=SoftTokenLoginPhase.CLOSED)
