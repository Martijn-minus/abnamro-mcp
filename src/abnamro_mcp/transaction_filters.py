"""Apply the same local transaction filters to Chrome reads and app-code snapshots."""

from decimal import Decimal

from .models.common import CurrencyCode, Direction, ExactAmount
from .models.mutations import MutationFilterCoverage, MutationFilters, SoftTokenEntry


def matches_money(
    signed_amount: Decimal,
    entry_currency: str,
    direction: Direction | None,
    amount: ExactAmount | None,
    currency: CurrencyCode | None,
) -> bool:
    return (
        (direction != "incoming" or signed_amount > 0)
        and (direction != "outgoing" or signed_amount < 0)
        and (amount is None or signed_amount.copy_abs() == amount)
        and (currency is None or entry_currency == currency)
    )


def filter_mutations(
    entries: list[SoftTokenEntry], filters: MutationFilters
) -> tuple[list[SoftTokenEntry], MutationFilterCoverage]:
    coverage = MutationFilterCoverage(scanned_entries=len(entries), date_basis=filters.date_basis)
    term = filters.query.casefold() if filters.query is not None else None
    date_filter = filters.start_date is not None or filters.end_date is not None
    codes = set(filters.mutation_codes or ())
    missing_code_rows = 0
    matches = []
    for entry in entries:
        if not matches_money(
            entry.amount, entry.currency, filters.direction, filters.amount, filters.currency
        ):
            continue
        if (
            term is not None
            and term not in " ".join([entry.counterparty, *entry.description_lines]).casefold()
        ):
            continue
        code = entry.mutation_code
        code_missing = bool(codes) and code is None
        if codes and code is not None and code not in codes:
            continue
        if date_filter:
            day = (
                entry.booking_date
                if filters.date_basis == "booking"
                else entry.transaction_timestamp.date()
            )
            if day is None:
                if not code_missing:
                    coverage.matching_rows_without_date += 1
                continue
            if (filters.start_date is not None and day < filters.start_date) or (
                filters.end_date is not None and day > filters.end_date
            ):
                continue
        if code_missing:
            missing_code_rows += 1
            continue
        matches.append(entry)
    if codes:
        coverage.matching_rows_without_mutation_code = missing_code_rows
    return matches, coverage
