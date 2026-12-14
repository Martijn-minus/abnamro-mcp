"""Track the visible bank login and local download receipts for the MCP card."""

import asyncio
import re
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit
from uuid import uuid4

from .browser import BANK_DOWNLOAD_URL, BrowserEvent, browse_statements
from .endpoint_checks import probe_chrome_session
from .export_receipts import record_export_receipt
from .exports import bank_accounts, download_transactions, open_transactions, select_camt_format
from .live_balances import PRODUCTS_URL, read_live_balance
from .live_transactions import read_live_transactions
from .models import (
    DownloadAccount,
    DownloadAccounts,
    ExportReceipt,
    ExportRequest,
    ImportReceipt,
    LiveBalance,
    LiveTransactions,
    LoginPhase,
    LoginStatus,
    PaymentStatusView,
    StatementFile,
    TransferDraft,
    TransferDraftRequest,
)
from .models.browser import (
    SessionContinuation,
    SessionExtensionRequest,
    SignOutStatus,
    TaskListView,
)
from .models.diagnostics import EndpointProbeReport
from .models.mutations import BankAmountSearch
from .models.payments import (
    DirectDebitInstructionsView,
    DirectDebitsView,
    LivePaymentEvidence,
    OwnAccountTransferDraftRequest,
    PaymentEvidence,
    PaymentEvidenceRequest,
    PaymentModelsPage,
    PaymentScheduleKind,
    PaymentScheduleView,
    RecentPaymentEvidence,
    ScheduledPaymentsView,
    TransferFormInspection,
)
from .models.soft_token import SoftTokenSnapshot
from .models.statements import PdfStatementFile
from .origins import bank_host
from .payment_evidence import (
    archived_payment_evidence,
    live_payment_evidence,
    recent_mutation_evidence,
)
from .payment_models import read_chrome_payment_models
from .payment_status import (
    direct_debit_instructions,
    open_direct_debits,
    open_payment_schedule,
    pending_and_rejected,
    scheduled_payments,
)
from .statements import StatementError, StatementStore
from .transfers import fill_own_account_transfer_draft, fill_transfer_draft, inspect_transfer_form

if TYPE_CHECKING:
    from playwright.async_api import BrowserContext, Download, Page

LOGIN_HEADING = re.compile(
    r"log in with a qr code|inloggen met (?:een |de )?qr-code", re.IGNORECASE
)
LOGGED_OUT = re.compile(
    r"you (?:have been|are) logged out|je bent uitgelogd|u bent uitgelogd", re.IGNORECASE
)
BANK_NAVIGATION = 'a[href*="/my-abnamro/my-overview/overview/"]'
_BANK_SESSION_MODAL = 'aab-modal#session-modal[role="alertdialog"][is-open]'
SESSION_WARNING = re.compile(
    r"session.{0,60}(?:expire|end|time.?out|inactive)|"
    r"(?:stay|remain) (?:logged|signed) in|"
    r"(?:logged|signed) out (?:automatically|in \d)|"
    r"sessie.{0,60}(?:verloop|verstrijk|beëindig|inactief)|"
    r"ingelogd (?:te )?blijven|automatisch uitgelogd|(?:u|je) wordt bijna uitgelogd",
    re.IGNORECASE | re.DOTALL,
)
CONTINUE_SESSION = re.compile(r"^(?:continue|doorgaan|sessie verlengen)$", re.IGNORECASE)
_SESSION_EXTENSION_LEASE_SECONDS = 150
_SESSION_EXTENSION_CHECK_SECONDS = 4
SIGN_OUT = re.compile(r"^(?:uitloggen|afmelden|log\s?out|sign out)$", re.IGNORECASE)
PDF_DOWNLOAD_URL = "https://www.abnamro.nl/mijn-abnamro/betalen/download-overzichten/"
TASK_LIST_URL = "https://www.abnamro.nl/mijn-abnamro/taken/overzicht/index.html"
_TASK_LIST_HEADING = re.compile(r"^(?:takenlijst|task list|tasks)$", re.IGNORECASE)
_TASK_LIST_PATH = urlsplit(TASK_LIST_URL).path.removesuffix("/index.html")
_PDF_DOWNLOAD_PATHS = {
    urlsplit(PDF_DOWNLOAD_URL).path.rstrip("/"),
    urlsplit(BANK_DOWNLOAD_URL).path.rstrip("/"),
}


def _is_pdf_download_page(url: str) -> bool:
    if bank_host(url) not in {"abnamro.nl", "www.abnamro.nl"}:
        return False
    location = urlsplit(url)
    return location.path.rstrip("/") in _PDF_DOWNLOAD_PATHS and location.fragment != "/transactions"


def _is_task_list_page(url: str) -> bool:
    return (
        bank_host(url) in {"abnamro.nl", "www.abnamro.nl"}
        and urlsplit(url).path.rstrip("/").removesuffix("/index.html") == _TASK_LIST_PATH
    )


async def _bank_phase(page: "Page") -> LoginPhase:
    if bank_host(page.url) not in {"abnamro.nl", "www.abnamro.nl"}:
        return LoginPhase.CHECKING
    title = (await page.title()).casefold()
    if (
        "log in internet banking" in title
        or "inloggen internet bankieren" in title
        or await page.get_by_role("heading", name=LOGIN_HEADING).first.is_visible()
    ):
        return LoginPhase.WAITING
    if LOGGED_OUT.search(title) or await page.get_by_text(LOGGED_OUT).first.is_visible():
        return LoginPhase.EXPIRED
    if urlsplit(page.url).path.startswith(("/my-abnamro/", "/mijn-abnamro/")):
        if await page.locator(BANK_NAVIGATION).first.is_visible():
            return LoginPhase.SIGNED_IN
        if await page.locator(_BANK_SESSION_MODAL).first.is_visible():
            return LoginPhase.SIGNED_IN
    return LoginPhase.CHECKING


async def _open_task_list(page: "Page") -> TaskListView:
    if not _is_task_list_page(page.url):
        await page.goto(TASK_LIST_URL, wait_until="domcontentloaded", timeout=15000)
    if not _is_task_list_page(page.url):
        raise StatementError(
            "The bank redirected away from its task list. Check the Chrome sign-in."
        )
    await page.get_by_role("heading", name=_TASK_LIST_HEADING).first.wait_for(
        state="visible", timeout=8000
    )
    if not _is_task_list_page(page.url) or await _bank_phase(page) in {
        LoginPhase.WAITING,
        LoginPhase.EXPIRED,
    }:
        raise StatementError("The bank's signed-in task list could not be verified.")
    return TaskListView(observed_at=datetime.now(UTC))


async def _change_window(page: "Page", state: Literal["normal", "minimized"]) -> bool:
    """Change only the Playwright-owned Chrome window, when supported."""
    from playwright.async_api import Error

    try:
        connection = await page.context.new_cdp_session(page)
        try:
            window = await connection.send("Browser.getWindowForTarget")
            if window["bounds"]["windowState"] != state:
                await connection.send(
                    "Browser.setWindowBounds",
                    {"windowId": window["windowId"], "bounds": {"windowState": state}},
                )
        finally:
            await connection.detach()
    except Error:
        return False
    return True


async def _continue_session_warning(page: "Page") -> bool:
    if bank_host(page.url) not in {"abnamro.nl", "www.abnamro.nl"} or not urlsplit(
        page.url
    ).path.startswith(("/my-abnamro/", "/mijn-abnamro/")):
        return False
    bank_modal = page.locator(_BANK_SESSION_MODAL)
    bank_warning = bank_modal.filter(has_text=SESSION_WARNING, visible=True)
    has_bank_warning = await bank_warning.count() > 0
    warning = bank_warning
    if not has_bank_warning:
        warning = (
            page.locator("aab-session-modal")
            .or_(page.get_by_role("dialog"))
            .or_(page.get_by_role("alertdialog"))
        ).filter(has_text=SESSION_WARNING, visible=True)
    button = warning.locator("#renew-session-button button").filter(visible=True)
    if not await button.count():
        button = warning.get_by_role("button", name=CONTINUE_SESSION).filter(visible=True)
    if await button.count() != 1:
        return False
    await button.click(timeout=3000)
    await (bank_modal if has_bank_warning else button).wait_for(state="hidden", timeout=3500)
    return True


class LoginSession:
    def __init__(self, store: StatementStore) -> None:
        self._store = store
        self._task: asyncio.Task[None] | None = None
        self._context: BrowserContext | None = None
        self._open_lock = asyncio.Lock()
        self._continuation_lock = asyncio.Lock()
        self._extension_leases: dict[str, float] = {}
        self._extension_watch: asyncio.Task[None] | None = None
        self._failed = False
        self._signed_in = False
        self._last_session_extension_at: datetime | None = None
        self._minimized = False
        self._offered_accounts = False
        self._last_import: ImportReceipt | None = None
        self._last_pdf_import: PdfStatementFile | None = None
        self._download_failed = False
        self._account_ids: dict[str, str] = {}
        self._automatic_page: Page | None = None
        self._draft_page: Page | None = None
        self._pdf_page: Page | None = None
        self._payment_overview_page: Page | None = None
        self._task_list_tab: Page | None = None

    def _page(self) -> "Page | None":
        if self._context is None:
            return None
        pages = [page for page in self._context.pages if not page.is_closed()]
        return max(
            reversed(pages),
            key=lambda page: (bool(bank_host(page.url)), not self._is_dedicated_page(page)),
            default=None,
        )

    def _remember_context(self, page: "Page") -> None:
        self._context = page.context

    def _is_dedicated_page(self, page: "Page") -> bool:
        return (
            page is self._draft_page
            or page is self._pdf_page
            or page is self._payment_overview_page
            or page is self._task_list_tab
        )

    def _accept_manual_download(self, download: "Download") -> bool:
        return download.page is not self._automatic_page

    def _is_pdf_download(self, download: "Download") -> bool:
        return download.page is self._pdf_page

    def _report(self, event: BrowserEvent) -> None:
        if isinstance(event, StatementFile):
            self._last_import = ImportReceipt(
                statements=len(event.statements),
                transactions=sum(item.entry_count for item in event.statements),
            )
        elif isinstance(event, PdfStatementFile):
            self._last_pdf_import = event
        self._download_failed = isinstance(event, str)

    async def _run(self) -> None:
        try:
            await browse_statements(
                self._store,
                trace=False,
                report=self._report,
                on_page=self._remember_context,
                accept_download=self._accept_manual_download,
                pdf_download=self._is_pdf_download,
                start_url=PRODUCTS_URL,
            )
        except StatementError:
            self._failed = True
        finally:
            self._context = None
            self._draft_page = None
            self._pdf_page = None
            self._payment_overview_page = None
            self._task_list_tab = None

    def _snapshot(self, phase: LoginPhase) -> LoginStatus:
        return LoginStatus(
            phase=phase,
            last_session_extension_at=self._last_session_extension_at,
            last_import=self._last_import,
            download_failed=self._download_failed,
            last_pdf_import=self._last_pdf_import,
        )

    async def status(self) -> LoginStatus:
        if self._task is None or self._task.done():
            return self._snapshot(LoginPhase.ERROR if self._failed else LoginPhase.CLOSED)
        page = self._page()
        if page is None:
            return self._snapshot(LoginPhase.OPENING)

        from playwright.async_api import Error

        try:
            async with asyncio.timeout(3):
                phase = await _bank_phase(page)
        except (Error, TimeoutError):
            phase = LoginPhase.CHECKING
        if phase is LoginPhase.SIGNED_IN:
            self._signed_in = True
        elif phase is LoginPhase.WAITING and self._signed_in:
            phase = LoginPhase.EXPIRED
        return self._snapshot(phase)

    async def continue_session(self) -> SessionContinuation:
        async with self._continuation_lock:
            state = await self.status()
            continued = False
            if self._context is not None and (
                state.phase is LoginPhase.SIGNED_IN
                or (self._signed_in and state.phase is LoginPhase.CHECKING)
            ):
                from playwright.async_api import Error

                try:
                    for page in reversed(self._context.pages):
                        if not page.is_closed() and await _continue_session_warning(page):
                            continued = True
                            break
                except Error:
                    raise StatementError(
                        "Chrome could not confirm the bank session continuation."
                    ) from None
                if continued:
                    state = await self.status()
                    continued = state.phase is LoginPhase.SIGNED_IN
                    if continued:
                        self._last_session_extension_at = datetime.now(UTC)
                        state.last_session_extension_at = self._last_session_extension_at
            return SessionContinuation(**state.model_dump(), continued=continued)

    async def set_session_extension(self, request: SessionExtensionRequest) -> LoginStatus:
        if request.enabled:
            loop = asyncio.get_running_loop()
            self._extension_leases[request.card_id] = loop.time() + _SESSION_EXTENSION_LEASE_SECONDS
            if self._extension_watch is None or self._extension_watch.done():
                self._extension_watch = asyncio.create_task(self._watch_session_extension())
        else:
            self._extension_leases.pop(request.card_id, None)
            if not self._extension_leases:
                await self._stop_session_extension()
        return await self.status()

    async def _watch_session_extension(self) -> None:
        loop = asyncio.get_running_loop()
        while self._extension_leases:
            now = loop.time()
            self._extension_leases = {
                card: deadline
                for card, deadline in self._extension_leases.items()
                if deadline > now
            }
            if not self._extension_leases:
                return
            try:
                state = await self.continue_session()
            except StatementError:
                pass
            else:
                if state.phase in {LoginPhase.CLOSED, LoginPhase.EXPIRED, LoginPhase.ERROR}:
                    self._extension_leases.clear()
                    return
            await asyncio.sleep(_SESSION_EXTENSION_CHECK_SECONDS)

    async def _stop_session_extension(self) -> None:
        self._extension_leases.clear()
        watch, self._extension_watch = self._extension_watch, None
        if watch is not None:
            watch.cancel()
            with suppress(asyncio.CancelledError):
                await watch

    async def open(self, *, retry_checking: bool = False) -> LoginStatus:
        async with self._open_lock:
            if self._task is None or self._task.done():
                self._failed = False
                self._signed_in = False
                self._last_session_extension_at = None
                self._minimized = False
                self._offered_accounts = False
                self._download_failed = False
                self._account_ids.clear()
                self._task = asyncio.create_task(self._run())
                return self._snapshot(LoginPhase.OPENING)

            page = self._page()
            if page is None:
                return self._snapshot(LoginPhase.OPENING)

            from playwright.async_api import Error

            current = await self.status()
            try:
                if self._is_dedicated_page(page) and current.phase is not LoginPhase.SIGNED_IN:
                    page = await page.context.new_page()
                if self._minimized and await _change_window(page, "normal"):
                    self._minimized = False
                await page.bring_to_front()
                if (
                    current.phase is LoginPhase.EXPIRED
                    or (retry_checking and current.phase is LoginPhase.CHECKING)
                    or not bank_host(page.url)
                ):
                    self._signed_in = False
                    self._last_session_extension_at = None
                    self._offered_accounts = False
                    self._account_ids.clear()
                    await page.goto(PRODUCTS_URL, wait_until="commit", timeout=8_000)
            except Error:
                return self._snapshot(LoginPhase.CHECKING)
            return await self.status()

    async def _signed_in_page(self) -> "Page":
        state = await self.status()
        if self._signed_in and state.phase is LoginPhase.CHECKING:
            try:
                async with asyncio.timeout(4):
                    while state.phase is LoginPhase.CHECKING:
                        await asyncio.sleep(0.2)
                        state = await self.status()
            except TimeoutError:
                pass
        page = self._page()
        if page is None or state.phase is not LoginPhase.SIGNED_IN:
            raise StatementError("Open the login card and sign in to ABN AMRO first.")
        if self._is_dedicated_page(page):
            from playwright.async_api import Error

            try:
                page = await page.context.new_page()
                await page.goto(BANK_DOWNLOAD_URL, wait_until="domcontentloaded", timeout=15000)
            except Error:
                raise StatementError("Chrome could not open a bank tab for this request.") from None
        return page

    async def accounts(self) -> DownloadAccounts:
        from playwright.async_api import Error

        async with self._open_lock:
            page = await self._signed_in_page()
            try:
                await open_transactions(page)
                available = await bank_accounts(page)
            except Error:
                raise StatementError(
                    "Chrome could not read the available CAMT.053 accounts."
                ) from None
            accounts = [
                DownloadAccount(
                    account_id=self._account_ids.setdefault(number, uuid4().hex),
                    name=item.name,
                    last_four=number[-4:],
                )
                for number, item in available.items()
            ]
            if accounts and not self._offered_accounts:
                self._offered_accounts = True
                if self._pdf_page is None or self._pdf_page.is_closed():
                    self._minimized = await _change_window(page, "minimized")
            return DownloadAccounts(accounts=accounts)

    async def open_pdf_download(self) -> LoginStatus:
        from playwright.async_api import Error

        async with self._open_lock:
            page = await self._signed_in_page()
            try:
                if self._pdf_page is None or self._pdf_page.is_closed():
                    self._pdf_page = await page.context.new_page()
                pdf_page = self._pdf_page
                if self._minimized and await _change_window(pdf_page, "normal"):
                    self._minimized = False
                await pdf_page.bring_to_front()
                if not _is_pdf_download_page(pdf_page.url):
                    await pdf_page.goto(
                        PDF_DOWNLOAD_URL, wait_until="domcontentloaded", timeout=8000
                    )
                if not _is_pdf_download_page(pdf_page.url) or await _bank_phase(pdf_page) in {
                    LoginPhase.WAITING,
                    LoginPhase.EXPIRED,
                }:
                    raise StatementError("The ABN AMRO PDF download page did not open.")
            except Error:
                raise StatementError(
                    "Chrome could not open the ABN AMRO PDF download page."
                ) from None
            return self._snapshot(LoginPhase.SIGNED_IN)

    async def export(self, request: ExportRequest) -> ExportReceipt:
        from playwright.async_api import Error

        async with self._open_lock:
            page = await self._signed_in_page()
            number = self._account_number(request.account_id)
            self._automatic_page = page
            restore_minimized = self._minimized
            try:
                if restore_minimized and await _change_window(page, "normal"):
                    self._minimized = False
                await page.bring_to_front()
                await _continue_session_warning(page)
                await open_transactions(page)
                await select_camt_format(page)
                account = (await bank_accounts(page)).get(number)
                if account is None:
                    raise StatementError(
                        "The selected account is no longer available for CAMT.053."
                    )
                path = await download_transactions(page, account, request)
                imported = self._store.import_file(path, expected_account=number)
                self._report(imported)
                receipt = record_export_receipt(
                    self._store.directory, imported, number[-4:], request
                )
                if restore_minimized:
                    self._minimized = await _change_window(page, "minimized")
            except Error:
                raise StatementError(
                    "Chrome could not complete the CAMT.053 download. Check the bank page."
                ) from None
            finally:
                self._automatic_page = None
            return receipt

    def _account_number(self, account_id: str) -> str:
        number = next(
            (number for number, id_ in self._account_ids.items() if id_ == account_id), None
        )
        if number is None:
            raise StatementError("Select an account from the current ABN AMRO session.")
        return number

    async def live_balance(self, account_id: str) -> LiveBalance:
        from playwright.async_api import Error

        async with self._open_lock:
            page = await self._signed_in_page()
            number = self._account_number(account_id)
            try:
                return await read_live_balance(page, number)
            except Error:
                raise StatementError(
                    "Chrome could not read the ABN AMRO Products balance."
                ) from None

    async def live_transactions(
        self, account_id: str, pages: int, *, bank_amount_search: BankAmountSearch | None = None
    ) -> LiveTransactions:
        from playwright.async_api import Error

        async with self._open_lock:
            page = await self._signed_in_page()
            number = self._account_number(account_id)
            try:
                return await read_live_transactions(
                    page, number, pages, bank_amount_search=bank_amount_search
                )
            except Error:
                raise StatementError("Chrome could not read the ABN AMRO transactions.") from None

    async def payment_status(self, account_id: str) -> PaymentStatusView:
        from playwright.async_api import Error

        async with self._open_lock:
            page = await self._signed_in_page()
            number = self._account_number(account_id)
            try:
                return await pending_and_rejected(page, number)
            except Error:
                raise StatementError(
                    "Chrome could not read the ABN AMRO payment status page."
                ) from None

    async def open_payment_schedule(
        self, account_id: str, schedule: PaymentScheduleKind
    ) -> PaymentScheduleView:
        from playwright.async_api import Error

        async with self._open_lock:
            page = await self._signed_in_page()
            number = self._account_number(account_id)
            try:
                schedule_page = await self._payment_overview_tab(page, visible=True)
                return await open_payment_schedule(schedule_page, number, schedule=schedule)
            except Error:
                raise StatementError(
                    "Chrome could not open or verify the ABN AMRO payment schedule."
                ) from None

    async def open_direct_debits(self, account_id: str) -> DirectDebitsView:
        from playwright.async_api import Error

        async with self._open_lock:
            page = await self._signed_in_page()
            number = self._account_number(account_id)
            try:
                return await open_direct_debits(
                    await self._payment_overview_tab(page, visible=True), number
                )
            except Error:
                raise StatementError(
                    "Chrome could not open or verify the ABN AMRO direct debits overview."
                ) from None

    async def direct_debit_instructions(
        self, account_id: str, limit: int | None = None
    ) -> DirectDebitInstructionsView:
        from playwright.async_api import Error

        async with self._open_lock:
            page = await self._signed_in_page()
            number = self._account_number(account_id)
            try:
                return await direct_debit_instructions(
                    await self._payment_overview_tab(page), number, limit=limit
                )
            except Error:
                raise StatementError(
                    "Chrome could not read the payment instructions from the direct debits page."
                ) from None

    async def _payment_overview_tab(self, source: "Page", *, visible: bool = False) -> "Page":
        if self._payment_overview_page is None or self._payment_overview_page.is_closed():
            self._payment_overview_page = await source.context.new_page()
        page = self._payment_overview_page
        if visible:
            if self._minimized and await _change_window(page, "normal"):
                self._minimized = False
            await page.bring_to_front()
        return page

    async def scheduled_payments(self, account_id: str) -> ScheduledPaymentsView:
        from playwright.async_api import Error

        async with self._open_lock:
            page = await self._signed_in_page()
            number = self._account_number(account_id)
            try:
                return await scheduled_payments(await self._payment_overview_tab(page), number)
            except Error:
                raise StatementError(
                    "Chrome could not read the ABN AMRO scheduled payments."
                ) from None

    async def payment_evidence(
        self, request: PaymentEvidenceRequest, *, snapshot: SoftTokenSnapshot | None = None
    ) -> PaymentEvidence:
        account_number = self._account_number(request.account_id) if request.account_id else None
        if account_number is not None and not account_number.endswith(request.account_last_four):
            raise StatementError("The Chrome account does not match the requested account suffix.")
        snapshot_evidence = RecentPaymentEvidence()
        if snapshot is not None:
            snapshot_evidence = recent_mutation_evidence(
                request,
                snapshot,
                snapshot_id=request.app_code_snapshot_id,
                expected_account_number=account_number,
            )
            account_number = account_number or snapshot.account_number
        archive = await asyncio.to_thread(
            archived_payment_evidence, self._store, request, account_number=account_number
        )
        live = LivePaymentEvidence(status="not_requested")
        scheduled = LivePaymentEvidence(status="not_requested")
        direct_debits = LivePaymentEvidence(status="not_requested")
        if request.account_id is not None:
            if request.direction == "incoming":
                live = LivePaymentEvidence(status="not_applicable")
            else:
                live = await self._outgoing_payment_evidence(
                    request, request.account_id, self.payment_status
                )
                if request.include_scheduled:
                    scheduled = await self._outgoing_payment_evidence(
                        request, request.account_id, self.scheduled_payments
                    )
                if request.include_direct_debits:
                    direct_debits = await self._outgoing_payment_evidence(
                        request, request.account_id, self.direct_debit_instructions
                    )
        recent = RecentPaymentEvidence()
        if request.recent_pages is not None and request.account_id is not None:
            if request.payment_reference is not None:
                recent = RecentPaymentEvidence(status="reference_unavailable")
            else:
                try:
                    transactions = await self.live_transactions(
                        request.account_id, request.recent_pages
                    )
                except StatementError:
                    recent = RecentPaymentEvidence(status="unavailable")
                else:
                    recent = recent_mutation_evidence(request, transactions)
        return PaymentEvidence(
            account_last_four=request.account_last_four,
            start_date=request.start_date,
            end_date=request.end_date,
            archive=archive,
            live=live,
            scheduled=scheduled,
            direct_debits=direct_debits,
            recent_mutations=recent,
            app_code_snapshot=snapshot_evidence,
        )

    async def _outgoing_payment_evidence(
        self,
        request: PaymentEvidenceRequest,
        account_id: str,
        read_view: Callable[[str], Awaitable[PaymentStatusView | DirectDebitInstructionsView]],
    ) -> LivePaymentEvidence:
        if request.payment_reference is not None:
            return LivePaymentEvidence(status="reference_unavailable")
        try:
            view = await read_view(account_id)
        except StatementError:
            return LivePaymentEvidence(status="unavailable")
        return live_payment_evidence(request, view)

    async def payment_models(self) -> PaymentModelsPage:
        from playwright.async_api import Error

        async with self._open_lock:
            page = await self._signed_in_page()
            try:
                return await read_chrome_payment_models(page)
            except Error:
                raise StatementError("Chrome could not read saved payment models.") from None

    async def probe_endpoints(self, account_id: str, *, extended: bool) -> EndpointProbeReport:
        async with self._open_lock:
            page = await self._signed_in_page()
            number = self._account_number(account_id)
            observations = await probe_chrome_session(page, number, extended=extended)
            return EndpointProbeReport(
                observed_at=datetime.now(UTC), extended=extended, observations=observations
            )

    async def open_task_list(self) -> TaskListView:
        from playwright.async_api import Error

        async with self._open_lock:
            page = await self._signed_in_page()
            try:
                if self._task_list_tab is None or self._task_list_tab.is_closed():
                    self._task_list_tab = await page.context.new_page()
                task_list = self._task_list_tab
                result = await _open_task_list(task_list)
                if self._minimized and await _change_window(task_list, "normal"):
                    self._minimized = False
                await task_list.bring_to_front()
                return result
            except Error:
                raise StatementError(
                    "Chrome could not open or verify the bank's task list."
                ) from None

    async def inspect_transfer(self, account_id: str) -> TransferFormInspection:
        from playwright.async_api import Error

        async with self._open_lock:
            page = await self._signed_in_page()
            number = self._account_number(account_id)
            check_page = await page.context.new_page()
            try:
                return await inspect_transfer_form(check_page, number)
            except Error:
                raise StatementError("Chrome could not verify the bank's transfer form.") from None
            finally:
                with suppress(Error):
                    await check_page.close()

    async def prepare_transfer(
        self, request: TransferDraftRequest | OwnAccountTransferDraftRequest
    ) -> TransferDraft:
        from playwright.async_api import Error

        async with self._open_lock:
            page = await self._signed_in_page()
            if isinstance(request, OwnAccountTransferDraftRequest):
                number = self._account_number(request.source_account_id)
                destination_number = self._account_number(request.destination_account_id)
            else:
                number = self._account_number(request.account_id)
                destination_number = None
            try:
                if self._draft_page is None or self._draft_page.is_closed():
                    self._draft_page = await page.context.new_page()
                draft = self._draft_page
                if self._minimized and await _change_window(draft, "normal"):
                    self._minimized = False
                await draft.bring_to_front()
                if isinstance(request, OwnAccountTransferDraftRequest):
                    assert destination_number is not None
                    return await fill_own_account_transfer_draft(
                        draft, number, destination_number, request
                    )
                return await fill_transfer_draft(draft, number, request)
            except Error:
                raise StatementError(
                    "Chrome could not fill the transfer form. Review any values already entered."
                ) from None

    async def close(self) -> None:
        await self._stop_session_extension()
        self._last_session_extension_at = None
        if self._task is not None and not self._task.done():
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task

    async def sign_out(self) -> SignOutStatus:
        from playwright.async_api import Error

        async with self._open_lock:
            await self._stop_session_extension()
            page = self._page()
            confirmed = False
            try:
                if page is not None:
                    async with asyncio.timeout(6):
                        if await _bank_phase(page) is LoginPhase.SIGNED_IN:
                            control = (
                                page.get_by_role("button", name=SIGN_OUT)
                                .or_(page.get_by_role("link", name=SIGN_OUT))
                                .filter(visible=True)
                            )
                            if await control.count() == 1:
                                await control.click(timeout=2000)
                                while await _bank_phase(page) not in {
                                    LoginPhase.WAITING,
                                    LoginPhase.EXPIRED,
                                }:
                                    await asyncio.sleep(0.2)
                                confirmed = True
            except (Error, TimeoutError):
                pass
            finally:
                await self.close()
                self._account_ids.clear()
                self._failed = False
                self._signed_in = False
                self._minimized = False
            return SignOutStatus(
                **self._snapshot(LoginPhase.CLOSED).model_dump(), bank_confirmed=confirmed
            )
