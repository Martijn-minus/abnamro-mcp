"""Compare a saved app-code capture with booked entries in the CAMT.053 archive."""

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal

from .export_receipts import read_export_receipts, verified_export_period
from .models.common import FileId
from .models.reconciliation import (
    SnapshotArchiveCoverage,
    SnapshotComparisonGroup,
    SnapshotComparisonOutcome,
    SnapshotComparisonPage,
)
from .models.soft_token import SoftTokenReceipt, SoftTokenSnapshot
from .models.statements import ArchiveEntryLocation
from .statement_coverage import account_statements, reported_period
from .statements import StatementError, StatementStore

_MAX_LOCATIONS = 5
_COMPARABLE_STATUSES = frozenset({None, "DEFAULT", "BOOKED"})
BookingKey = tuple[date, str, Decimal]


def compare_snapshot(
    store: StatementStore,
    source: SoftTokenReceipt,
    snapshot: SoftTokenSnapshot,
    file_ids: list[FileId] | None,
    offset: int,
    limit: int,
) -> SnapshotComparisonPage:
    snapshot_groups: dict[BookingKey, list[int]] = defaultdict(list)
    excluded = 0
    for position, entry in enumerate(snapshot.entries, 1):
        if entry.booking_date is None or entry.payment_status not in _COMPARABLE_STATUSES:
            excluded += 1
            continue
        snapshot_groups[(entry.booking_date, entry.currency, entry.amount)].append(position)

    locations: dict[BookingKey, list[ArchiveEntryLocation]] = defaultdict(list)
    archive_counts: Counter[BookingKey] = Counter()
    statement_count = 0
    periods: set[tuple[date, date]] = set()
    selected_files: set[FileId] = set()
    earliest = latest = None
    for file_id, statement in account_statements(
        store, snapshot.account_last_four, file_ids, account_number=snapshot.account_number
    ):
        statement_count += 1
        selected_files.add(file_id)
        period = reported_period(statement.summary)
        if period is not None:
            periods.add(period)
        for entry in statement.entries:
            day = entry.booking_date
            if entry.status != "BOOK" or day is None:
                continue
            earliest = min(earliest or day, day)
            latest = max(latest or day, day)
            key = (day, entry.currency, entry.amount)
            if key not in snapshot_groups:
                continue
            archive_counts[key] += 1
            if len(locations[key]) < _MAX_LOCATIONS:
                locations[key].append(
                    ArchiveEntryLocation(
                        file_id=file_id,
                        statement_index=statement.summary.index,
                        sequence=entry.sequence,
                    )
                )

    export_periods: set[tuple[date, date]] = set()
    unreadable_receipt_sources = 0
    for file_id in sorted(selected_files):
        try:
            receipts = read_export_receipts(store.directory, file_id)
        except (StatementError, OSError):
            unreadable_receipt_sources += 1
            continue
        for receipt in receipts:
            if receipt.account_last_four == snapshot.account_last_four:
                period = verified_export_period(receipt)
                if period is not None:
                    export_periods.add(period)

    outcomes: Counter[SnapshotComparisonOutcome] = Counter()
    missing_coverage: Counter[SnapshotArchiveCoverage] = Counter()
    coverage_by_day: dict[date, tuple[SnapshotArchiveCoverage, bool | None]] = {}
    missing_in_export_selection = 0
    groups = []
    for row_index, key in enumerate(sorted(snapshot_groups)):
        booking_date, currency, amount = key
        if booking_date not in coverage_by_day:
            coverage: SnapshotArchiveCoverage = "unproven"
            if periods:
                coverage = "outside_reported_periods"
                if any(start <= booking_date <= end for start, end in periods):
                    coverage = "covered"
            export_coverage = (
                any(start <= booking_date <= end for start, end in export_periods)
                if export_periods
                else None
            )
            coverage_by_day[booking_date] = coverage, export_coverage
        coverage, export_coverage = coverage_by_day[booking_date]
        positions = snapshot_groups[key]
        archive_count = archive_counts[key]
        outcome: SnapshotComparisonOutcome = "no_candidate"
        if archive_count:
            outcome = "one_candidate" if archive_count == len(positions) == 1 else "ambiguous"
        else:
            missing_coverage[coverage] += 1
            missing_in_export_selection += export_coverage is True
        outcomes[outcome] += 1
        if offset <= row_index < offset + limit:
            groups.append(
                SnapshotComparisonGroup(
                    booking_date=booking_date,
                    currency=currency,
                    amount=amount,
                    outcome=outcome,
                    archive_date_coverage=coverage,
                    export_selection_covers_date=export_coverage,
                    snapshot_rows=len(positions),
                    archive_rows=archive_count,
                    snapshot_positions=positions[:_MAX_LOCATIONS],
                    archive_locations=locations[key],
                )
            )
    return SnapshotComparisonPage(
        source=source,
        account_identity="verified" if snapshot.account_number is not None else "suffix_only",
        archive_statement_count=statement_count,
        earliest_archive_booking=earliest,
        latest_archive_booking=latest,
        excluded_snapshot_rows=excluded,
        total_groups=len(snapshot_groups),
        single_candidate_groups=outcomes["one_candidate"],
        ambiguous_groups=outcomes["ambiguous"],
        no_candidate_groups=outcomes["no_candidate"],
        no_candidate_coverage=dict(missing_coverage),
        no_candidate_groups_in_export_selection=missing_in_export_selection,
        unreadable_export_receipt_sources=unreadable_receipt_sources,
        next_offset=offset + limit if offset + limit < len(snapshot_groups) else None,
        groups=groups,
    )
