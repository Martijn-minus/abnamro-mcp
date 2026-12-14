from collections.abc import Iterator
from datetime import date
from decimal import localcontext
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import Field

from ..archive_totals import summarize_archive_transactions
from ..models.common import (
    AccountLastFour,
    CurrencyCode,
    Direction,
    ExactAmount,
    FileId,
    PaymentReferenceText,
)
from ..models.statements import (
    ArchivedEntry,
    ArchiveSearchPage,
    ArchiveTransactionTotals,
    BankTransactionFamilies,
    CurrencyTotals,
    EntriesPage,
    Entry,
    TransactionDetailsPage,
    TransactionTotals,
)
from ..statements import Statement, StatementError, StatementStore
from ..transaction_filters import matches_money
from .common import (
    READ_LOCAL,
    SearchText,
    _search_term,
    _select,
)


def _matching_entries(
    statement: Statement,
    start_date: date | None,
    end_date: date | None,
    term: str | None,
    direction: Direction | None,
    amount: ExactAmount | None,
    currency: CurrencyCode | None,
    payment_reference: PaymentReferenceText | None,
    bank_transaction_families: BankTransactionFamilies | None,
) -> Iterator[Entry]:
    reference = payment_reference.casefold() if payment_reference is not None else None
    families = set(bank_transaction_families or ())
    return (
        entry
        for entry in statement.entries
        if (
            start_date is None
            or (entry.booking_date is not None and entry.booking_date >= start_date)
        )
        and (
            end_date is None or (entry.booking_date is not None and entry.booking_date <= end_date)
        )
        and (term is None or entry.matches_query(term))
        and (reference is None or entry.matches_payment_reference(reference))
        and entry.matches_bank_transaction_families(families)
        and matches_money(entry.amount, entry.currency, direction, amount, currency)
    )


def register_transactions(server: FastMCP, store: StatementStore) -> None:

    @server.tool(annotations=READ_LOCAL)
    def abnamro_transaction_details(
        file_id: FileId,
        entry_sequence: Annotated[int, Field(ge=1)],
        statement_index: Annotated[int, Field(ge=1)] = 1,
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=100)] = 25,
    ) -> TransactionDetailsPage:
        """Read transaction details and their bank-reported amounts for one archived CAMT.053 entry."""
        statement = _select(store, file_id, statement_index)
        if entry_sequence > len(statement.entries):
            raise ToolError("The statement has no entry with that sequence.")
        entry = statement.entries[entry_sequence - 1]
        end = offset + limit
        return TransactionDetailsPage(
            source=ArchivedEntry(
                file_id=file_id,
                statement_index=statement_index,
                account_last_four=statement.summary.account_last_four,
                entry=entry,
            ),
            detail_amount_coverage=entry.detail_amount_coverage,
            next_offset=end if end < entry.detail_count else None,
            details=entry.transaction_details[offset:end],
        )

    @server.tool(annotations=READ_LOCAL)
    def abnamro_archive_transaction_totals(
        account_last_four: AccountLastFour,
        start_date: date,
        end_date: date,
        file_ids: Annotated[list[FileId], Field(min_length=1, max_length=50)] | None = None,
        bank_transaction_families: BankTransactionFamilies | None = None,
    ) -> ArchiveTransactionTotals:
        """Total booked entries for one account across CAMT.053 files. Reports duplicate copies and excludes conflicting references."""
        try:
            return summarize_archive_transactions(
                store, account_last_four, start_date, end_date, file_ids, bank_transaction_families
            )
        except StatementError as error:
            raise ToolError(str(error)) from None

    @server.tool(annotations=READ_LOCAL)
    def abnamro_transactions(
        file_id: FileId,
        statement_index: Annotated[int, Field(ge=1)] = 1,
        start_date: date | None = None,
        end_date: date | None = None,
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=100)] = 25,
        query: SearchText | None = None,
        direction: Direction | None = None,
        amount: ExactAmount | None = None,
        currency: CurrencyCode | None = None,
        payment_reference: PaymentReferenceText | None = None,
        bank_transaction_families: BankTransactionFamilies | None = None,
    ) -> EntriesPage:
        """Read statement entries, optionally filtering by exact payment reference, amount and currency."""
        term = _search_term(start_date, end_date, query)
        entries = list(
            _matching_entries(
                _select(store, file_id, statement_index),
                start_date,
                end_date,
                term,
                direction,
                amount,
                currency,
                payment_reference,
                bank_transaction_families,
            )
        )
        return EntriesPage(
            file_id=file_id,
            statement_index=statement_index,
            total_matches=len(entries),
            next_offset=offset + limit if offset + limit < len(entries) else None,
            entries=entries[offset : offset + limit],
        )

    @server.tool(annotations=READ_LOCAL)
    def abnamro_search_transactions(
        account_last_four: AccountLastFour | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        query: SearchText | None = None,
        direction: Direction | None = None,
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=100)] = 25,
        amount: ExactAmount | None = None,
        currency: CurrencyCode | None = None,
        payment_reference: PaymentReferenceText | None = None,
        bank_transaction_families: BankTransactionFamilies | None = None,
    ) -> ArchiveSearchPage:
        """Search local CAMT.053 by text or exact payment reference, amount and currency. Overlapping exports can repeat entries."""
        term = _search_term(start_date, end_date, query)
        entries: list[ArchivedEntry] = []
        total_matches = 0
        try:
            for file_id in store.file_ids():
                for statement in store.statements(file_id):
                    summary = statement.summary
                    if (
                        account_last_four is not None
                        and summary.account_last_four != account_last_four
                    ):
                        continue
                    for entry in _matching_entries(
                        statement,
                        start_date,
                        end_date,
                        term,
                        direction,
                        amount,
                        currency,
                        payment_reference,
                        bank_transaction_families,
                    ):
                        if offset <= total_matches < offset + limit:
                            entries.append(
                                ArchivedEntry(
                                    file_id=file_id,
                                    statement_index=summary.index,
                                    account_last_four=summary.account_last_four,
                                    entry=entry,
                                )
                            )
                        total_matches += 1
        except StatementError as error:
            raise ToolError(str(error)) from None
        return ArchiveSearchPage(
            total_matches=total_matches,
            next_offset=offset + limit if offset + limit < total_matches else None,
            entries=entries,
        )

    @server.tool(annotations=READ_LOCAL)
    def abnamro_transaction_totals(
        file_id: FileId,
        statement_index: Annotated[int, Field(ge=1)] = 1,
        start_date: date | None = None,
        end_date: date | None = None,
        query: SearchText | None = None,
        direction: Direction | None = None,
        amount: ExactAmount | None = None,
        currency: CurrencyCode | None = None,
        payment_reference: PaymentReferenceText | None = None,
        bank_transaction_families: BankTransactionFamilies | None = None,
    ) -> TransactionTotals:
        """Total matching booking amounts by currency in one saved statement, with an optional exact payment reference."""
        term = _search_term(start_date, end_date, query)
        entries = _matching_entries(
            _select(store, file_id, statement_index),
            start_date,
            end_date,
            term,
            direction,
            amount,
            currency,
            payment_reference,
            bank_transaction_families,
        )
        currencies: dict[str, CurrencyTotals] = {}
        total_matches = 0
        with localcontext(prec=40):
            for entry in entries:
                total_matches += 1
                if entry.currency not in currencies:
                    currencies[entry.currency] = CurrencyTotals(currency=entry.currency)
                totals = currencies[entry.currency]
                totals.entry_count += 1
                totals.incoming += max(entry.amount, 0)
                totals.outgoing -= min(entry.amount, 0)
                totals.net += entry.amount
        return TransactionTotals(
            file_id=file_id,
            statement_index=statement_index,
            total_matches=total_matches,
            currencies=[currencies[currency] for currency in sorted(currencies)],
        )
