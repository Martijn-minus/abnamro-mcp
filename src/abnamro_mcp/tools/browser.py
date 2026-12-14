import asyncio
from datetime import date
from importlib.resources import files
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field, StrictBool

from ..browser import download_statement
from ..login import LoginSession
from ..models.browser import (
    DownloadAccounts,
    ExportReceipt,
    ExportRequest,
    LiveBalance,
    LiveTransactions,
    LoginStatus,
    SessionContinuation,
    SessionExtensionCardId,
    SessionExtensionRequest,
    SignOutStatus,
    TaskListView,
)
from ..models.common import AccountId
from ..models.diagnostics import EndpointProbeReport
from ..models.mutations import MAX_LIVE_TRANSACTION_PAGES, BankAmountSearch, MutationFilters
from ..models.payments import (
    DirectDebitInstructionsView,
    DirectDebitsView,
    OwnAccountTransferDraftRequest,
    PaymentEvidence,
    PaymentEvidenceRequest,
    PaymentModelsPage,
    PaymentScheduleKind,
    PaymentScheduleView,
    PaymentStatusView,
    ScheduledPaymentsView,
    TransferDraft,
    TransferDraftRequest,
    TransferFormInspection,
)
from ..models.statements import StatementFile
from ..soft_token import SoftTokenStore
from ..statements import StatementError, StatementStore
from ..transaction_filters import filter_mutations
from .common import BROWSER_DOWNLOAD, READ_LOCAL

LOGIN_CARD_URI = "ui://abnamro/login-v2.html"


LOGIN_CARD_META = {
    "ui": {"resourceUri": LOGIN_CARD_URI},
    "openai/outputTemplate": LOGIN_CARD_URI,
    "openai/ui": {"preferredModelDisplayMode": "inline"},
}


def register_browser(
    server: FastMCP,
    login: LoginSession,
    store: StatementStore,
    soft_token: SoftTokenStore,
    *,
    plugin_entrypoints: bool,
) -> None:

    @server.resource(
        LOGIN_CARD_URI,
        name="ABN AMRO login card",
        mime_type="text/html;profile=mcp-app",
        meta={
            "ui": {"prefersBorder": True},
            "openai/widgetDescription": "Open Chrome for ABN AMRO login and view import progress.",
        },
    )
    def login_card() -> str:
        return files("abnamro_mcp").joinpath("login_card.html").read_text(encoding="utf-8")

    card_meta = LOGIN_CARD_META
    if plugin_entrypoints:
        card_meta = {
            **LOGIN_CARD_META,
            "openai/ui": {
                **LOGIN_CARD_META["openai/ui"],
                "entrypoints": [{"type": "global"}, {"type": "thread"}],
            },
        }

    @server.tool(title="ABN AMRO", annotations=READ_LOCAL, meta=card_meta)
    async def abnamro_login() -> LoginStatus:
        """Show the interactive ABN AMRO login card in Codex Desktop."""
        return await login.status()

    @server.tool(title="Open ABN AMRO in Chrome", annotations=BROWSER_DOWNLOAD)
    async def abnamro_open_login(retry_checking: bool = False) -> LoginStatus:
        """Open or focus ABN AMRO in visible Chrome. Use retry_checking to reopen the bank page if the session cannot be verified."""
        return await login.open(retry_checking=retry_checking)

    @server.tool(
        title="Sign out of ABN AMRO",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True),
    )
    async def abnamro_sign_out() -> SignOutStatus:
        """On the user's request, sign out through the bank and close the MCP's temporary Chrome session."""
        return await login.sign_out()

    @server.tool(title="ABN AMRO login status", annotations=READ_LOCAL)
    async def abnamro_login_status() -> LoginStatus:
        """Check the bank login state and aggregate receipt of the latest download in this server."""
        return await login.status()

    @server.tool(title="Open ABN AMRO PDF downloads in Chrome", annotations=BROWSER_DOWNLOAD)
    async def abnamro_open_pdf_download() -> LoginStatus:
        """Open statements and annual overviews in signed-in Chrome. The user selects and downloads the PDF. Check the login status for its local receipt."""
        try:
            return await login.open_pdf_download()
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)
    )
    async def abnamro_continue_session() -> SessionContinuation:
        """Use the bank's visible Continue button once if an inactivity warning is showing in Chrome."""
        try:
            return await login.continue_session()
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)
    )
    async def abnamro_set_session_extension(
        card_id: SessionExtensionCardId, enabled: StrictBool
    ) -> LoginStatus:
        """Enable or withdraw a short session-extension lease for an explicitly opted-in login card."""
        return await login.set_session_extension(
            SessionExtensionRequest(card_id=card_id, enabled=enabled)
        )

    @server.tool(title="List ABN AMRO download accounts", annotations=READ_LOCAL)
    async def abnamro_list_download_accounts() -> DownloadAccounts:
        """List masked accounts on the bank's export page in the active login session."""
        try:
            return await login.accounts()
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
    async def abnamro_live_balance(account_id: AccountId) -> LiveBalance:
        """Read the selected account's current balance and any spending balance from ABN AMRO Products."""
        try:
            return await login.live_balance(account_id)
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
    async def abnamro_recent_transactions(
        account_id: AccountId,
        pages: Annotated[int, Field(ge=1, le=MAX_LIVE_TRANSACTION_PAGES)] = 1,
        filters: MutationFilters | None = None,
        bank_amount_search: BankAmountSearch | None = None,
    ) -> LiveTransactions:
        """Read bank pages in Chrome. Use bank_amount_search for an exact amount and direction at the bank. Optional filters apply locally. Check has_more for unscanned pages."""
        try:
            result = await login.live_transactions(
                account_id, pages, bank_amount_search=bank_amount_search
            )
        except StatementError as error:
            raise ToolError(str(error)) from None
        if filters is not None:
            result.entries, result.filter_coverage = filter_mutations(result.entries, filters)
        return result

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
    async def abnamro_payment_status(account_id: AccountId) -> PaymentStatusView:
        """Read visible pending and rejected payments for the selected account in Internet Banking."""
        try:
            return await login.payment_status(account_id)
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
    async def abnamro_open_direct_debits(account_id: AccountId) -> DirectDebitsView:
        """Open the selected account's direct debits overview in visible Chrome."""
        try:
            return await login.open_direct_debits(account_id)
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
    async def abnamro_direct_debit_instructions(
        account_id: AccountId, limit: Annotated[int, Field(ge=1, le=100)] = 50
    ) -> DirectDebitInstructionsView:
        """Read the rejected and scheduled payment instructions requested by the selected account's Direct debits page in Chrome."""
        try:
            return await login.direct_debit_instructions(account_id, limit)
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
    async def abnamro_open_payment_schedule(
        account_id: AccountId, schedule: PaymentScheduleKind
    ) -> PaymentScheduleView:
        """Open the selected account's payment schedule in visible Chrome.

        Reports whether Chrome opened the requested view or the combined Future overview.
        """
        try:
            return await login.open_payment_schedule(account_id, schedule)
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
    async def abnamro_scheduled_payments(account_id: AccountId) -> ScheduledPaymentsView:
        """Read scheduled payments for the selected account from the Future page in signed-in Chrome."""
        try:
            return await login.scheduled_payments(account_id)
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
    async def abnamro_find_payment_evidence(request: PaymentEvidenceRequest) -> PaymentEvidence:
        """Find an expected payment in local statements, a selected app-code snapshot, or signed-in Chrome.

        For outgoing payments, include_scheduled checks planned transfers and include_direct_debits
        checks the payment instructions requested by the Direct debits view in Chrome.
        Local statements also report bank-marked returns and exact-reference offsets.
        """
        try:
            snapshot = None
            if request.app_code_snapshot_id is not None:
                _, snapshot = await asyncio.to_thread(soft_token.read, request.app_code_snapshot_id)
            return await login.payment_evidence(request, snapshot=snapshot)
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
    async def abnamro_payment_models() -> PaymentModelsPage:
        """Read the first page of saved payment models in Chrome, with masked account numbers."""
        try:
            return await login.payment_models()
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
    async def abnamro_probe_endpoints(
        account_id: AccountId, extended: bool = False
    ) -> EndpointProbeReport:
        """Check fixed read routes in signed-in Chrome. Extended checks include transaction search parameters. Reports contain only technical observations."""
        try:
            return await login.probe_endpoints(account_id, extended=extended)
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
    async def abnamro_open_task_list() -> TaskListView:
        """Open the bank's task list in Chrome for the account holder to review saved instructions."""
        try:
            return await login.open_task_list()
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
    async def abnamro_inspect_transfer_form(account_id: AccountId) -> TransferFormInspection:
        """Check the transfer form and default selection in a temporary signed-in Chrome tab."""
        try:
            return await login.inspect_transfer(account_id)
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)
    )
    async def abnamro_prepare_transfer(request: TransferDraftRequest) -> TransferDraft:
        """Fill a blank domestic EUR transfer form. A future execution_date is optional. The account holder reviews and authorizes in Chrome."""
        try:
            return await login.prepare_transfer(request)
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)
    )
    async def abnamro_prepare_own_account_transfer(
        request: OwnAccountTransferDraftRequest,
    ) -> TransferDraft:
        """Fill a blank EUR transfer between two listed accounts, optionally with a future execution_date. Review and authorize in Chrome."""
        try:
            return await login.prepare_transfer(request)
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(title="Download ABN AMRO transactions", annotations=BROWSER_DOWNLOAD)
    async def abnamro_export_transactions(
        account_id: AccountId, start_date: date, end_date: date
    ) -> ExportReceipt:
        """Download CAMT.053 for one listed account and return its local file ID and receipt."""
        if start_date > end_date:
            raise ToolError("The start date must be on or before the end date.")
        try:
            return await login.export(
                ExportRequest(account_id=account_id, start_date=start_date, end_date=end_date)
            )
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(annotations=BROWSER_DOWNLOAD)
    async def abnamro_download_statement(
        wait_seconds: Annotated[int, Field(ge=30, le=600)] = 180,
    ) -> StatementFile:
        """Open visible Chrome. The user signs in, chooses a period, and downloads one CAMT.053 export."""
        try:
            return await download_statement(store, wait_seconds)
        except StatementError as error:
            raise ToolError(str(error)) from None
