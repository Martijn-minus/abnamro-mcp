"""Determine calendar-day coverage from bank-declared CAMT.053 periods."""

from collections.abc import Iterator
from datetime import date

from .export_receipts import read_export_receipts, verified_export_period
from .models.common import AccountLastFour, FileId
from .models.statements import (
    ExportSelectionCoverage,
    ReportedPeriodCoverage,
    StatementCoverageReport,
    StatementCoverageRequest,
    StatementDateRange,
    StatementSummary,
)
from .statements import Statement, StatementError, StatementStore


def account_statements(
    store: StatementStore,
    account_last_four: AccountLastFour,
    file_ids: list[FileId] | None,
    *,
    account_number: str | None = None,
) -> Iterator[tuple[FileId, Statement]]:
    selected_number = account_number
    for file_id in dict.fromkeys(file_ids if file_ids is not None else store.file_ids()):
        for statement in store.statements(file_id):
            if statement.summary.account_last_four != account_last_four:
                continue
            if account_number is not None and statement.account_number != account_number:
                continue
            if selected_number is not None and statement.account_number != selected_number:
                raise StatementError(
                    "Several accounts share that suffix. Choose files for one account."
                )
            selected_number = statement.account_number
            yield file_id, statement


def reported_period(summary: StatementSummary) -> tuple[date, date] | None:
    start, end = summary.period_start, summary.period_end
    if start is None or end is None or start > end:
        return None
    return start, end


def date_coverage(
    start: date, end: date, periods: list[tuple[date, date]]
) -> tuple[ReportedPeriodCoverage, list[StatementDateRange]]:
    """Compare inclusive dates to the supplied overlapping statement periods."""
    cursor = start.toordinal()
    last = end.toordinal()
    gaps = []
    for first_date, last_date in sorted(periods):
        begin, through = first_date.toordinal(), min(last, last_date.toordinal())
        if through < cursor or begin > last:
            continue
        if begin > cursor:
            gaps.append(
                StatementDateRange(
                    start_date=date.fromordinal(cursor), end_date=date.fromordinal(begin - 1)
                )
            )
        cursor = through + 1
        if cursor > last:
            break
    if cursor <= last:
        gaps.append(StatementDateRange(start_date=date.fromordinal(cursor), end_date=end))
    if not periods:
        return "unproven", gaps
    return ("partial" if gaps else "full"), gaps


def statement_coverage(
    store: StatementStore, request: StatementCoverageRequest, offset: int, limit: int
) -> StatementCoverageReport:
    periods = []
    total = missing_period = 0
    selected_files = set()
    for file_id, statement in account_statements(
        store, request.account_last_four, request.file_ids
    ):
        selected_files.add(file_id)
        total += 1
        period = reported_period(statement.summary)
        if period is None:
            missing_period += 1
        elif period[0] <= request.end_date and period[1] >= request.start_date:
            periods.append(period)
    status, gaps = date_coverage(request.start_date, request.end_date, periods)
    return StatementCoverageReport(
        account_last_four=request.account_last_four,
        start_date=request.start_date,
        end_date=request.end_date,
        statement_count=total,
        statements_without_period=missing_period,
        overlapping_reported_periods=len(periods),
        reported_period_coverage=status,
        uncovered_period_count=len(gaps),
        uncovered_periods=gaps[offset : offset + limit],
        next_offset=offset + limit if offset + limit < len(gaps) else None,
        export_selections=_export_selection_coverage(store, request, selected_files, offset, limit),
    )


def _export_selection_coverage(
    store: StatementStore,
    request: StatementCoverageRequest,
    selected_files: set[FileId],
    offset: int,
    limit: int,
) -> ExportSelectionCoverage:
    periods = []
    overlapping = unverifiable = unreadable = 0
    for file_id in sorted(selected_files):
        try:
            receipts = read_export_receipts(store.directory, file_id)
        except (StatementError, OSError):
            unreadable += 1
            continue
        for receipt in receipts:
            if not (
                receipt.account_last_four == request.account_last_four
                and receipt.start_date <= request.end_date
                and receipt.end_date >= request.start_date
            ):
                continue
            overlapping += 1
            period = verified_export_period(receipt)
            if period is None:
                unverifiable += 1
            else:
                periods.append(period)
    status, gaps = date_coverage(request.start_date, request.end_date, periods)
    return ExportSelectionCoverage(
        status=status,
        overlapping_receipts=overlapping,
        unverifiable_receipts=unverifiable,
        unreadable_receipt_sources=unreadable,
        uncovered_period_count=len(gaps),
        uncovered_periods=gaps[offset : offset + limit],
        next_offset=offset + limit if offset + limit < len(gaps) else None,
    )
