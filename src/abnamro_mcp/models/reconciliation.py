from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel

from .common import AccountLastFour, CurrencyCode, FileId
from .soft_token import SoftTokenReceipt
from .statements import ArchiveEntryLocation, Balance, StatementDateRange


class ReconciliationOutcome(StrEnum):
    BALANCED = "balanced"
    DIFFERENCE = "difference"
    UNVERIFIABLE = "unverifiable"


class CurrencyReconciliation(BaseModel):
    currency: str
    outcome: ReconciliationOutcome
    opening: Balance | None = None
    closing: Balance | None = None
    booked_entries: int
    excluded_entries: int
    unknown_status_entries: int
    booked_net: Decimal
    difference: Decimal | None = None
    reason: (
        Literal["missing_or_ambiguous_balances", "reversed_balance_dates", "unknown_entry_status"]
        | None
    ) = None


class StatementReconciliation(BaseModel):
    file_id: FileId
    statement_index: int
    account_last_four: AccountLastFour
    outcome: ReconciliationOutcome
    currencies: list[CurrencyReconciliation]


class StatementAuditPage(BaseModel):
    total_statements: int
    balanced_statements: int
    statements_with_differences: int
    unverifiable_statements: int
    total_matches: int
    next_offset: int | None
    statements: list[StatementReconciliation]


class BalanceChainSource(BaseModel):
    file_id: FileId
    statement_index: int
    previous_closing_date: date
    closing_date: date


class BalanceChainIssue(BaseModel):
    currency: str
    reason: Literal[
        "missing_previous_close",
        "balance_mismatch",
        "overlapping_balance_dates",
        "conflicting_closing_date",
    ]
    previous: BalanceChainSource
    current: BalanceChainSource
    balances_match: bool | None = None


class BalanceChainSegment(BaseModel):
    currency: str
    first: BalanceChainSource
    last: BalanceChainSource
    verified_links: int


class CurrencyBalanceChain(BaseModel):
    currency: str
    statement_anchors: int
    duplicate_anchors: int
    first_previous_closing_date: date | None
    last_closing_date: date | None
    verified_links: int


class BalanceChainAuditPage(StatementDateRange):
    account_last_four: AccountLastFour
    examined_statements: int
    unusable_currency_rows: int
    currencies: list[CurrencyBalanceChain]
    total_issues: int
    next_offset: int | None
    issues: list[BalanceChainIssue]
    total_connected_segments: int
    connected_segments_next_offset: int | None
    connected_segments: list[BalanceChainSegment]


SnapshotComparisonOutcome = Literal["one_candidate", "ambiguous", "no_candidate"]
SnapshotArchiveCoverage = Literal["covered", "outside_reported_periods", "unproven"]


class SnapshotComparisonGroup(BaseModel):
    booking_date: date
    currency: CurrencyCode
    amount: Decimal
    outcome: SnapshotComparisonOutcome
    archive_date_coverage: SnapshotArchiveCoverage
    export_selection_covers_date: bool | None = None
    snapshot_rows: int
    archive_rows: int
    snapshot_positions: list[int]
    archive_locations: list[ArchiveEntryLocation]


class SnapshotComparisonPage(BaseModel):
    source: SoftTokenReceipt
    account_identity: Literal["verified", "suffix_only"]
    archive_statement_count: int
    earliest_archive_booking: date | None
    latest_archive_booking: date | None
    excluded_snapshot_rows: int
    total_groups: int
    single_candidate_groups: int
    ambiguous_groups: int
    no_candidate_groups: int
    no_candidate_coverage: dict[SnapshotArchiveCoverage, int]
    no_candidate_groups_in_export_selection: int = 0
    unreadable_export_receipt_sources: int = 0
    next_offset: int | None
    groups: list[SnapshotComparisonGroup]
