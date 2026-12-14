from datetime import date
from typing import Annotated

from mcp import McpError
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import BaseModel, Field

from ..credential_store import keychain_available
from ..models.common import CurrencyCode, Direction, ExactAmount, FileId
from ..models.diagnostics import EndpointProbeScope
from ..models.mutations import (
    BankAmountSearch,
    MutationBalance,
    MutationCodes,
    MutationDateBasis,
    MutationFilters,
)
from ..models.reconciliation import SnapshotComparisonPage
from ..models.soft_token import (
    AppCodeBalanceResult,
    AppCodeCredentialAction,
    AppCodeEndpointReportResult,
    AppCodePaymentModelsResult,
    SoftTokenEntriesPage,
    SoftTokenLoginPhase,
    SoftTokenLoginStatus,
    SoftTokenSnapshotPage,
)
from ..snapshot_comparison import compare_snapshot
from ..soft_token import SoftTokenStore
from ..soft_token_login import SoftTokenLogin
from ..statements import StatementError, StatementStore
from ..transaction_filters import filter_mutations
from .common import (
    BROWSER_DOWNLOAD,
    READ_LOCAL,
    SearchText,
    _search_term,
)


class _CredentialChoice(BaseModel):
    action: str = Field(
        pattern=r"^(once|remember|use_saved)$",
        description="One-time entry, save after sign-in, or use credentials already saved in Keychain.",
        json_schema_extra={"enum": [action.value for action in AppCodeCredentialAction]},
    )


async def _ask_credential_choice(ctx: Context) -> tuple[AppCodeCredentialAction | None, bool]:
    try:
        client = ctx.session.client_params
    except ValueError:
        return None, False
    capability = client.capabilities.elicitation if client is not None else None
    if capability is None or capability.form is None:
        return None, False
    try:
        result = await ctx.elicit(
            "Hoe wil je inloggen? Kies eenmalig invoeren, bewaren in macOS Sleutelhanger, "
            "of bewaarde gegevens gebruiken. Je bevestigt de keuze ook in het lokale formulier.",
            schema=_CredentialChoice,
        )
    except McpError:
        return None, False
    if result.action == "accept":
        return AppCodeCredentialAction(result.data.action), False
    return AppCodeCredentialAction.ONCE, result.action == "cancel"


def register_app_code(
    server: FastMCP, store: StatementStore, soft_token: SoftTokenStore, soft_login: SoftTokenLogin
) -> None:

    @server.tool(title="Open ABN AMRO app-code sign-in", annotations=BROWSER_DOWNLOAD)
    async def abnamro_open_soft_token_login(
        ctx: Context,
        pages: Annotated[int, Field(ge=1, le=10)] = 1,
        credential_action: AppCodeCredentialAction | None = None,
        include_payment_models: bool = False,
        endpoint_probe: EndpointProbeScope | None = None,
        choose_after_login: bool = False,
        probe_only: bool = False,
        use_preferred: bool = False,
        bank_amount_search: BankAmountSearch | None = None,
        balance_only: bool = False,
    ) -> SoftTokenLoginStatus:
        """Open app-code sign-in. Use balance_only for an on-demand balance without importing mutations. Use probe_only with an endpoint_probe scope for technical checks alone. Set credential_action only after the user chose it."""
        try:
            if (
                not choose_after_login
                and not probe_only
                and not balance_only
                and credential_action is None
                and keychain_available()
            ):
                credential_action, cancelled = await _ask_credential_choice(ctx)
                if cancelled:
                    return SoftTokenLoginStatus(phase=SoftTokenLoginPhase.CLOSED)
            return await soft_login.start(
                pages,
                credential_action,
                include_payment_models=include_payment_models,
                endpoint_probe=endpoint_probe,
                choose_after_login=choose_after_login,
                probe_only=probe_only,
                use_preferred=use_preferred,
                bank_amount_search=bank_amount_search,
                balance_only=balance_only,
            )
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(title="ABN AMRO app-code status", annotations=READ_LOCAL)
    def abnamro_soft_token_login_status() -> SoftTokenLoginStatus:
        """Check the app-code sign-in and its snapshot receipt, balance or route report."""
        return soft_login.status()

    @server.tool(annotations=READ_LOCAL)
    def abnamro_list_soft_token_snapshots(
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=50)] = 20,
    ) -> SoftTokenSnapshotPage:
        """List local snapshots created by the optional interactive soft-token-fetch command."""
        try:
            snapshots = soft_token.list()
        except StatementError as error:
            raise ToolError(str(error)) from None
        return SoftTokenSnapshotPage(
            total_snapshots=len(snapshots),
            next_offset=offset + limit if offset + limit < len(snapshots) else None,
            snapshots=snapshots[offset : offset + limit],
        )

    @server.tool(annotations=READ_LOCAL)
    def abnamro_compare_snapshot_to_archive(
        snapshot_id: FileId,
        file_ids: Annotated[list[FileId], Field(min_length=1, max_length=50)] | None = None,
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=50)] = 20,
    ) -> SnapshotComparisonPage:
        """Compare a saved app-code capture with CAMT.053 by booking date, currency and signed amount. Reports candidate groups and source locations."""
        try:
            source, snapshot = soft_token.read(snapshot_id)
            return compare_snapshot(store, source, snapshot, file_ids, offset, limit)
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(annotations=READ_LOCAL)
    def abnamro_soft_token_balance(snapshot_id: FileId) -> AppCodeBalanceResult:
        """Read an app-code snapshot's account balance and latest captured balance after a booking, when supplied. Both refer to the saved capture."""
        try:
            source, snapshot = soft_token.read(snapshot_id)
        except StatementError as error:
            raise ToolError(str(error)) from None
        result = AppCodeBalanceResult(source=source, account_balance=snapshot.account_balance)
        currency = (
            snapshot.account_balance.currency if snapshot.account_balance is not None else None
        )
        balances = [
            MutationBalance(
                balance=entry.balance_after_mutation,
                currency=currency,
                booking_date=entry.booking_date,
                transaction_timestamp=entry.transaction_timestamp,
            )
            for entry in snapshot.entries
            if entry.balance_after_mutation is not None
            and entry.booking_date is not None
            and entry.payment_status not in {"INITIAL", "APPROVED", "PENDING", "REJECTED"}
        ]
        if balances:
            latest = max(balances, key=lambda row: (row.booking_date, row.transaction_timestamp))
            if any(
                row.booking_date == latest.booking_date
                and row.transaction_timestamp == latest.transaction_timestamp
                and row.balance != latest.balance
                for row in balances
            ):
                result.mutation_balance_status = "conflicting"
            else:
                result.latest_mutation_balance = latest
                result.mutation_balance_status = "available"
        return result

    @server.tool(annotations=READ_LOCAL)
    def abnamro_soft_token_payment_models(snapshot_id: FileId) -> AppCodePaymentModelsResult:
        """Read the masked saved payment models requested during an app-code import."""
        try:
            source, snapshot = soft_token.read(snapshot_id)
        except StatementError as error:
            raise ToolError(str(error)) from None
        return AppCodePaymentModelsResult(
            source=source,
            status=snapshot.payment_models_status,
            payment_models=snapshot.payment_models,
        )

    @server.tool(annotations=READ_LOCAL)
    def abnamro_soft_token_endpoint_report(snapshot_id: FileId) -> AppCodeEndpointReportResult:
        """Read the technical route report requested during an app-code import, without signing in again."""
        try:
            source, snapshot = soft_token.read(snapshot_id)
        except StatementError as error:
            raise ToolError(str(error)) from None
        return AppCodeEndpointReportResult(source=source, report=snapshot.endpoint_report)

    @server.tool(annotations=READ_LOCAL)
    def abnamro_soft_token_transactions(
        snapshot_id: FileId,
        start_date: date | None = None,
        end_date: date | None = None,
        query: SearchText | None = None,
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=100)] = 25,
        direction: Direction | None = None,
        amount: ExactAmount | None = None,
        currency: CurrencyCode | None = None,
        date_basis: MutationDateBasis = "transaction",
        mutation_codes: MutationCodes | None = None,
    ) -> SoftTokenEntriesPage:
        """Search an app-code snapshot by date, text, direction, amount, currency or bank mutation codes."""
        _search_term(start_date, end_date, query)
        try:
            source, snapshot = soft_token.read(snapshot_id)
        except StatementError as error:
            raise ToolError(str(error)) from None
        entries, coverage = filter_mutations(
            snapshot.entries,
            MutationFilters(
                start_date=start_date,
                end_date=end_date,
                date_basis=date_basis,
                query=query,
                direction=direction,
                amount=amount,
                currency=currency,
                mutation_codes=mutation_codes,
            ),
        )
        return SoftTokenEntriesPage(
            source=source,
            total_matches=len(entries),
            next_offset=offset + limit if offset + limit < len(entries) else None,
            entries=entries[offset : offset + limit],
            filter_coverage=coverage,
        )
