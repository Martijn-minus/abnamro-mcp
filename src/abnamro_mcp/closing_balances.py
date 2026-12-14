"""Locate recorded close-of-day balances in the local CAMT.053 archive."""

from datetime import date

from .models import ArchivedClosingBalance, ClosingBalanceEvidence, ClosingBalanceLookup, FileId
from .statements import StatementError, StatementStore

MAX_EVIDENCE_PER_CURRENCY = 10


def lookup_closing_balances(
    store: StatementStore,
    account_last_four: str,
    as_of: date,
    *,
    include_earlier: bool,
    file_id: FileId | None,
) -> ClosingBalanceLookup:
    account_number: str | None = None
    newest: dict[str, list[ClosingBalanceEvidence]] = {}
    for source in [file_id] if file_id is not None else store.file_ids():
        for statement in store.statements(source):
            if statement.summary.account_last_four != account_last_four:
                continue
            if account_number is not None and statement.account_number != account_number:
                raise StatementError(
                    "Several archived accounts share that suffix. Choose a file for one account."
                )
            account_number = statement.account_number
            for balance in statement.summary.balances:
                if balance.kind != "CLBD" or balance.date > as_of:
                    continue
                if balance.date < as_of and not include_earlier:
                    continue
                rows = newest.setdefault(balance.currency, [])
                if rows and balance.date < rows[0].balance.date:
                    continue
                if rows and balance.date > rows[0].balance.date:
                    rows.clear()
                rows.append(
                    ClosingBalanceEvidence(
                        file_id=source, statement_index=statement.summary.index, balance=balance
                    )
                )

    balances = []
    for currency, evidence in sorted(newest.items()):
        amounts = {row.balance.amount for row in evidence}
        balance_date = evidence[0].balance.date
        status = "exact" if balance_date == as_of else "earlier"
        references = evidence[:MAX_EVIDENCE_PER_CURRENCY]
        if len(amounts) > 1:
            status = "conflict"
            different = next(
                row for row in evidence if row.balance.amount != evidence[0].balance.amount
            )
            if different not in references:
                references[-1] = different
        balances.append(
            ArchivedClosingBalance(
                currency=currency,
                balance_date=balance_date,
                status=status,
                amount=evidence[0].balance.amount if len(amounts) == 1 else None,
                evidence_count=len(evidence),
                evidence=references,
            )
        )
    return ClosingBalanceLookup(account_last_four=account_last_four, as_of=as_of, balances=balances)
