"""Verify recorded CAMT.053 booked balances against the entries in each statement."""

from collections import Counter, defaultdict
from decimal import Decimal, localcontext

from .camt053 import NON_BOOKED_ENTRY_STATUSES
from .models import (
    Balance,
    CurrencyReconciliation,
    Entry,
    FileId,
    ReconciliationOutcome,
    StatementAuditPage,
    StatementReconciliation,
)
from .statements import Statement, StatementStore


def _reconcile_currency(
    currency: str, balances: list[Balance], entries: list[Entry]
) -> CurrencyReconciliation:
    opening_choices = [balance for balance in balances if balance.kind == "OPBD"]
    if not opening_choices:
        opening_choices = [balance for balance in balances if balance.kind == "PRCD"]
    closing_choices = [balance for balance in balances if balance.kind == "CLBD"]
    opening = opening_choices[0] if len(opening_choices) == 1 else None
    closing = closing_choices[0] if len(closing_choices) == 1 else None
    booked = [entry for entry in entries if entry.status == "BOOK"]
    excluded = sum(entry.status in NON_BOOKED_ENTRY_STATUSES for entry in entries)
    unknown = len(entries) - len(booked) - excluded
    with localcontext(prec=40):
        net = sum((entry.amount for entry in booked), start=Decimal(0))
        result = CurrencyReconciliation(
            currency=currency,
            outcome=ReconciliationOutcome.UNVERIFIABLE,
            opening=opening,
            closing=closing,
            booked_entries=len(booked),
            excluded_entries=excluded,
            unknown_status_entries=unknown,
            booked_net=net,
        )
        if opening is None or closing is None:
            result.reason = "missing_or_ambiguous_balances"
        elif opening.date > closing.date:
            result.reason = "reversed_balance_dates"
        elif unknown:
            result.reason = "unknown_entry_status"
        else:
            result.difference = closing.amount - opening.amount - net
            result.outcome = (
                ReconciliationOutcome.DIFFERENCE
                if result.difference
                else ReconciliationOutcome.BALANCED
            )
    return result


def reconcile_statement(file_id: FileId, statement: Statement) -> StatementReconciliation:
    balances: dict[str, list[Balance]] = defaultdict(list)
    entries: dict[str, list[Entry]] = defaultdict(list)
    for balance in statement.summary.balances:
        if balance.kind in {"OPBD", "PRCD", "CLBD"}:
            balances[balance.currency].append(balance)
    for entry in statement.entries:
        entries[entry.currency].append(entry)

    currencies = [
        _reconcile_currency(currency, balances[currency], entries[currency])
        for currency in sorted(balances.keys() | entries.keys())
    ]
    if any(row.outcome is ReconciliationOutcome.DIFFERENCE for row in currencies):
        outcome = ReconciliationOutcome.DIFFERENCE
    elif currencies and all(row.outcome is ReconciliationOutcome.BALANCED for row in currencies):
        outcome = ReconciliationOutcome.BALANCED
    else:
        outcome = ReconciliationOutcome.UNVERIFIABLE
    return StatementReconciliation(
        file_id=file_id,
        statement_index=statement.summary.index,
        account_last_four=statement.summary.account_last_four,
        outcome=outcome,
        currencies=currencies,
    )


def audit_statements(
    store: StatementStore,
    file_id: FileId | None,
    account_last_four: str | None,
    outcome: ReconciliationOutcome | None,
    offset: int,
    limit: int,
) -> StatementAuditPage:
    records: list[StatementReconciliation] = []
    counts: Counter[ReconciliationOutcome] = Counter()
    total_matches = 0
    for source in [file_id] if file_id is not None else store.file_ids():
        for statement in store.statements(source):
            if (
                account_last_four is not None
                and statement.summary.account_last_four != account_last_four
            ):
                continue
            row = reconcile_statement(source, statement)
            counts[row.outcome] += 1
            if outcome is not None and row.outcome != outcome:
                continue
            if offset <= total_matches < offset + limit:
                records.append(row)
            total_matches += 1
    return StatementAuditPage(
        total_statements=counts.total(),
        balanced_statements=counts[ReconciliationOutcome.BALANCED],
        statements_with_differences=counts[ReconciliationOutcome.DIFFERENCE],
        unverifiable_statements=counts[ReconciliationOutcome.UNVERIFIABLE],
        total_matches=total_matches,
        next_offset=offset + limit if offset + limit < total_matches else None,
        statements=records,
    )
