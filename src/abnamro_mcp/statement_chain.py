"""Compare previous and closing booked balances across the saved statements."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .models.reconciliation import (
    BalanceChainAuditPage,
    BalanceChainIssue,
    BalanceChainSegment,
    BalanceChainSource,
    CurrencyBalanceChain,
    ReconciliationOutcome,
)
from .models.statements import StatementCoverageRequest
from .reconciliation import reconcile_statement
from .statement_coverage import account_statements
from .statements import StatementStore


@dataclass(frozen=True)
class _Anchor:
    source: BalanceChainSource
    previous_amount: Decimal
    closing_amount: Decimal


def _compare(currency: str, previous: _Anchor, current: _Anchor) -> BalanceChainIssue | None:
    after = current.source.previous_closing_date
    before = previous.source.closing_date
    matches = previous.closing_amount == current.previous_amount
    if after > before:
        reason = "missing_previous_close"
    elif after < before:
        reason = "overlapping_balance_dates"
    elif not matches:
        reason = "balance_mismatch"
    else:
        return None
    return BalanceChainIssue(
        currency=currency,
        reason=reason,
        previous=previous.source,
        current=current.source,
        balances_match=matches,
    )


def audit_statement_chain(
    store: StatementStore, request: StatementCoverageRequest, offset: int, limit: int
) -> BalanceChainAuditPage:
    dates_by_currency: dict[str, dict[date, dict[tuple[date, Decimal, Decimal], _Anchor]]] = (
        defaultdict(lambda: defaultdict(dict))
    )
    duplicates: Counter[str] = Counter()
    examined = unusable = 0
    for file_id, statement in account_statements(
        store, request.account_last_four, request.file_ids
    ):
        examined += 1
        if not any(
            balance.kind == "CLBD" and request.start_date <= balance.date <= request.end_date
            for balance in statement.summary.balances
        ):
            continue
        reconciled = reconcile_statement(file_id, statement)
        for row in reconciled.currencies:
            opening, closing = row.opening, row.closing
            if closing is not None and not request.start_date <= closing.date <= request.end_date:
                continue
            if (
                row.outcome is not ReconciliationOutcome.BALANCED
                or opening is None
                or closing is None
                or opening.kind != "PRCD"
                or opening.date >= closing.date
                or any(
                    entry.currency == row.currency
                    and entry.status == "BOOK"
                    and (
                        entry.booking_date is None
                        or not opening.date < entry.booking_date <= closing.date
                    )
                    for entry in statement.entries
                )
            ):
                unusable += 1
                continue
            anchors = dates_by_currency[row.currency][closing.date]
            key = (opening.date, opening.amount, closing.amount)
            if key in anchors:
                duplicates[row.currency] += 1
                continue
            anchors[key] = _Anchor(
                source=BalanceChainSource(
                    file_id=file_id,
                    statement_index=reconciled.statement_index,
                    previous_closing_date=opening.date,
                    closing_date=closing.date,
                ),
                previous_amount=opening.amount,
                closing_amount=closing.amount,
            )

    summaries = []
    issues = []
    segments: list[BalanceChainSegment] = []
    for currency, dates in sorted(dates_by_currency.items()):
        verified_links = 0
        accepted = []
        prior = None
        segment: BalanceChainSegment | None = None
        for _, anchors in sorted(dates.items()):
            possibilities = list(anchors.values())
            current = possibilities[0]
            if len(possibilities) > 1:
                issues.append(
                    BalanceChainIssue(
                        currency=currency,
                        reason="conflicting_closing_date",
                        previous=current.source,
                        current=possibilities[1].source,
                    )
                )
                prior = None
                segment = None
                continue
            accepted.append(current.source)
            if prior is not None:
                issue = _compare(currency, prior, current)
                if issue is None:
                    verified_links += 1
                    if segment is None:
                        segment = BalanceChainSegment(
                            currency=currency,
                            first=prior.source,
                            last=current.source,
                            verified_links=1,
                        )
                        segments.append(segment)
                    else:
                        segment.last = current.source
                        segment.verified_links += 1
                else:
                    issues.append(issue)
                    segment = None
            prior = current
        summaries.append(
            CurrencyBalanceChain(
                currency=currency,
                statement_anchors=len(accepted),
                duplicate_anchors=duplicates[currency],
                first_previous_closing_date=min(
                    (item.previous_closing_date for item in accepted), default=None
                ),
                last_closing_date=accepted[-1].closing_date if accepted else None,
                verified_links=verified_links,
            )
        )
    return BalanceChainAuditPage(
        account_last_four=request.account_last_four,
        start_date=request.start_date,
        end_date=request.end_date,
        examined_statements=examined,
        unusable_currency_rows=unusable,
        currencies=summaries,
        total_issues=len(issues),
        next_offset=offset + limit if offset + limit < len(issues) else None,
        issues=issues[offset : offset + limit],
        total_connected_segments=len(segments),
        connected_segments_next_offset=offset + limit if offset + limit < len(segments) else None,
        connected_segments=segments[offset : offset + limit],
    )
