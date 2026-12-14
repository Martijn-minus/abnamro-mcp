"""Summarize booked entries across archived CAMT.053 exports with source evidence."""

from collections import defaultdict
from datetime import date
from decimal import localcontext

from .camt053 import NON_BOOKED_ENTRY_STATUSES
from .models.common import FileId
from .models.statements import (
    ArchiveEntryLocation,
    ArchiveTransactionTotals,
    BankTransactionFamilies,
    CurrencyTotals,
    Entry,
    usable_payment_reference,
)
from .statements import StatementError, StatementStore


def _include(currencies: dict[str, CurrencyTotals], entry: Entry) -> None:
    total = currencies.get(entry.currency)
    if total is None:
        total = currencies[entry.currency] = CurrencyTotals(currency=entry.currency)
    total.entry_count += 1
    total.incoming += max(entry.amount, 0)
    total.outgoing -= min(entry.amount, 0)
    total.net += entry.amount


def summarize_archive_transactions(
    store: StatementStore,
    account_last_four: str,
    start_date: date,
    end_date: date,
    file_ids: list[FileId] | None = None,
    bank_transaction_families: BankTransactionFamilies | None = None,
) -> ArchiveTransactionTotals:
    if start_date > end_date:
        raise StatementError("The start date must be on or before the end date.")
    result = ArchiveTransactionTotals(
        account_last_four=account_last_four, start_date=start_date, end_date=end_date
    )
    account_number = None
    families = set(bank_transaction_families or ())
    uncoded_rows = 0
    source_files: set[FileId] = set()
    seen_statements: set[str] = set()
    reference_groups: dict[str, list[tuple[ArchiveEntryLocation, str, Entry]]] = defaultdict(list)
    currencies: dict[str, CurrencyTotals] = {}
    with localcontext(prec=40):
        for file_id in dict.fromkeys(file_ids if file_ids is not None else store.file_ids()):
            for statement in store.statements(file_id, include_source=True):
                if statement.summary.account_last_four != account_last_four:
                    continue
                if account_number is not None and statement.account_number != account_number:
                    raise StatementError(
                        "Several accounts share that suffix. Choose files for one account."
                    )
                account_number = statement.account_number
                source_files.add(file_id)
                source = statement.source
                assert source is not None
                duplicate_statement = source.digest is not None and source.digest in seen_statements
                if source.digest is not None:
                    seen_statements.add(source.digest)
                for entry, evidence in zip(statement.entries, source.entries, strict=True):
                    matches = entry.matches_bank_transaction_families(families)
                    booking_day = entry.booking_date
                    if booking_day is None:
                        if matches and not duplicate_statement:
                            result.undated_rows_in_sources += 1
                        continue
                    if not start_date <= booking_day <= end_date:
                        continue
                    if entry.status != "BOOK":
                        if matches and not duplicate_statement:
                            if entry.status in NON_BOOKED_ENTRY_STATUSES:
                                result.pending_or_informational_rows += 1
                            else:
                                result.unknown_status_rows += 1
                        continue
                    if families and entry.bank_transaction_code is None:
                        uncoded_rows += 1
                    if matches:
                        result.booked_rows_found += 1
                    if duplicate_statement:
                        if matches:
                            result.duplicate_rows_removed += 1
                        continue
                    if matches:
                        result.first_booking_date = min(
                            result.first_booking_date or booking_day, booking_day
                        )
                        result.last_booking_date = max(
                            result.last_booking_date or booking_day, booking_day
                        )
                    reference = usable_payment_reference(evidence.account_servicer_reference)
                    if reference is None:
                        if matches:
                            result.unreferenced_rows_counted += 1
                            _include(currencies, entry)
                        continue
                    location = ArchiveEntryLocation(
                        file_id=file_id,
                        statement_index=statement.summary.index,
                        sequence=entry.sequence,
                    )
                    reference_groups[reference].append((location, evidence.digest, entry))

        for rows in reference_groups.values():
            selected = [row for row in rows if row[2].matches_bank_transaction_families(families)]
            if not selected:
                continue
            files = {location.file_id for location, _, _ in rows}
            digests = {digest for _, digest, _ in rows}
            if len(digests) != 1 or len(files) != len(rows):
                result.conflicting_reference_groups += 1
                result.conflicting_rows_excluded += len(selected)
                if len(result.conflict_examples) < 10:
                    result.conflict_examples.append([location for location, _, _ in rows[:5]])
                continue
            result.duplicate_rows_removed += len(selected) - 1
            _include(currencies, selected[0][2])

    result.source_files = len(source_files)
    if families:
        result.booked_rows_without_bank_transaction_code = uncoded_rows
    result.currencies = [currencies[currency] for currency in sorted(currencies)]
    return result
