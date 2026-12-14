from datetime import date
from pathlib import Path
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import Field

from ..closing_balances import lookup_closing_balances
from ..export_receipts import read_export_receipts
from ..models.common import AccountLastFour, FileId
from ..models.reconciliation import BalanceChainAuditPage, ReconciliationOutcome, StatementAuditPage
from ..models.statements import (
    ClosingBalanceLookup,
    ExportReceiptPage,
    PdfStatementSearchPage,
    StatementCoverageReport,
    StatementCoverageRequest,
    StatementFile,
    StatementPage,
    StatementSummary,
)
from ..pdf_statements import search_pdfs
from ..reconciliation import audit_statements
from ..statement_chain import audit_statement_chain
from ..statement_coverage import statement_coverage
from ..statements import StatementError, StatementStore
from .common import IMPORT_LOCAL, READ_LOCAL, SearchText, _select


def register_archive(server: FastMCP, store: StatementStore) -> None:

    @server.tool(annotations=IMPORT_LOCAL)
    def abnamro_import_statement(path: Path) -> StatementFile:
        """Validate and save a user-selected CAMT.053 XML or ZIP export in the local archive."""
        try:
            return store.import_file(path)
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(annotations=READ_LOCAL)
    def abnamro_list_statements(
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=50)] = 10,
    ) -> StatementPage:
        """List private statement files, masked account suffixes and source dates."""
        file_ids = store.file_ids()
        try:
            files = [
                StatementFile(
                    file_id=file_id, statements=[item.summary for item in store.statements(file_id)]
                )
                for file_id in file_ids[offset : offset + limit]
            ]
        except StatementError as error:
            raise ToolError(str(error)) from None
        return StatementPage(
            total_files=len(file_ids),
            next_offset=offset + limit if offset + limit < len(file_ids) else None,
            files=files,
        )

    @server.tool(annotations=READ_LOCAL)
    def abnamro_list_export_receipts(
        file_id: FileId,
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=50)] = 20,
    ) -> ExportReceiptPage:
        """List saved browser export selections and observed booking dates for one CAMT.053 file."""
        try:
            store.statements(file_id)
            receipts = read_export_receipts(store.directory, file_id)
        except StatementError as error:
            raise ToolError(str(error)) from None
        except OSError:
            raise ToolError("The export receipt directory could not be read.") from None
        return ExportReceiptPage(
            file_id=file_id,
            total_receipts=len(receipts),
            next_offset=offset + limit if offset + limit < len(receipts) else None,
            receipts=receipts[offset : offset + limit],
        )

    @server.tool(annotations=READ_LOCAL)
    def abnamro_balances(
        file_id: FileId, statement_index: Annotated[int, Field(ge=1)] = 1
    ) -> StatementSummary:
        """Get only balances reported by the selected statement, with their dates and type codes."""
        return _select(store, file_id, statement_index).summary

    @server.tool(annotations=READ_LOCAL)
    def abnamro_closing_balance_at_date(
        account_last_four: AccountLastFour,
        as_of: date,
        include_earlier: bool = False,
        file_id: FileId | None = None,
    ) -> ClosingBalanceLookup:
        """Find archived bank-reported closing book balances by date. Conflicts include both sources."""
        try:
            return lookup_closing_balances(
                store, account_last_four, as_of, include_earlier=include_earlier, file_id=file_id
            )
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(annotations=READ_LOCAL)
    def abnamro_search_pdf_statements(
        query: SearchText,
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=50)] = 20,
        file_id: FileId | None = None,
    ) -> PdfStatementSearchPage:
        """Search local PDF statements and annual overviews, optionally limited to a PDF receipt's file ID."""
        term = " ".join(query.casefold().split())
        if not term:
            raise ToolError("Enter a nonblank search term.")
        try:
            return search_pdfs(
                store.directory.parent / "pdf-statements", term, offset, limit, file_id=file_id
            )
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(annotations=READ_LOCAL)
    def abnamro_statement_coverage(
        request: StatementCoverageRequest,
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=100)] = 25,
    ) -> StatementCoverageReport:
        """Find date gaps for one account using bank-declared CAMT.053 periods and the dates selected for saved Chrome exports."""
        try:
            return statement_coverage(store, request, offset, limit)
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(annotations=READ_LOCAL)
    def abnamro_audit_statement_chain(
        request: StatementCoverageRequest,
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=100)] = 25,
    ) -> BalanceChainAuditPage:
        """Check dates and amounts between booked balances in a local CAMT.053 archive and report connected balance segments."""
        try:
            return audit_statement_chain(store, request, offset, limit)
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(annotations=READ_LOCAL)
    def abnamro_audit_statements(
        file_id: FileId | None = None,
        account_last_four: AccountLastFour | None = None,
        outcome: ReconciliationOutcome | None = None,
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=50)] = 25,
    ) -> StatementAuditPage:
        """Check booked opening and closing balances against booked CAMT.053 entries by currency."""
        try:
            return audit_statements(store, file_id, account_last_four, outcome, offset, limit)
        except StatementError as error:
            raise ToolError(str(error)) from None
