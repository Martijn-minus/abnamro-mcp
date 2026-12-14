from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from .common import AccountId, AccountLastFour, FileId, PaymentReferenceText, normalize_dutch_iban
from .mutations import (
    MAX_LIVE_TRANSACTION_PAGES,
    BankAmountSearch,
    MutationFilterCoverage,
    SoftTokenEntry,
)
from .statements import (
    ArchivedEntry,
    ExportReceipt,
    ReportedPeriodCoverage,
    StatementDateRange,
    TransactionDetail,
)


class PaymentStatus(StrEnum):
    PENDING = "pending"
    REJECTED = "rejected"
    SCHEDULED = "scheduled"


class PaymentStatusItem(BaseModel):
    status: PaymentStatus
    counterparty: str
    description: str
    date_label: str
    amount_label: str
    execution_date: date | None = None
    amount: Decimal | None = None
    currency: str | None = None
    reason_code: str | None = None


class PaymentStatusView(BaseModel):
    account_last_four: AccountLastFour
    payments: list[PaymentStatusItem]


class ScheduledPaymentsView(PaymentStatusView):
    observed_at: datetime


PaymentScheduleKind = Literal["scheduled", "recurring"]


class PaymentScheduleView(BaseModel):
    account_last_four: AccountLastFour
    schedule: PaymentScheduleKind
    status: Literal["view_opened", "future_view_opened"] = "view_opened"


DirectDebitSection = Literal["rejected", "scheduled_and_settled"]


class DirectDebitsView(BaseModel):
    account_last_four: AccountLastFour
    status: Literal["view_opened"] = "view_opened"
    sections: list[DirectDebitSection] = Field(default_factory=list)


class DirectDebitInstructionsView(BaseModel):
    account_last_four: AccountLastFour
    observed_at: datetime
    sections: list[DirectDebitSection]
    response_count: int
    instructions: list[PaymentStatusItem]


class PaymentEvidenceRequest(BaseModel):
    account_last_four: AccountLastFour
    start_date: date
    end_date: date
    direction: Literal["incoming", "outgoing"]
    amount: Annotated[Decimal, Field(gt=0, allow_inf_nan=False)]
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
    query: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
        | None
    ) = None
    file_ids: Annotated[list[FileId], Field(min_length=1, max_length=50)] | None = None
    account_id: AccountId | None = None
    payment_reference: PaymentReferenceText | None = None
    recent_pages: Annotated[int, Field(ge=1, le=MAX_LIVE_TRANSACTION_PAGES)] | None = None
    app_code_snapshot_id: FileId | None = None
    include_scheduled: bool = False
    include_direct_debits: bool = False

    @model_validator(mode="after")
    def validate_dates(self) -> "PaymentEvidenceRequest":
        if self.start_date > self.end_date:
            raise ValueError("The start date must be on or before the end date.")
        if self.recent_pages is not None and self.account_id is None:
            raise ValueError("Recent transaction evidence requires the current Chrome account ID.")
        if self.include_scheduled and (self.direction != "outgoing" or self.account_id is None):
            raise ValueError(
                "Scheduled payment evidence requires an outgoing Chrome account check."
            )
        if self.include_direct_debits and (self.direction != "outgoing" or self.account_id is None):
            raise ValueError("Direct debit evidence requires an outgoing Chrome account check.")
        return self


class ArchivedPaymentAdjustment(BaseModel):
    evidence: Literal["bank_marked_return", "opposite_direction_exact_reference"]
    source: ArchivedEntry


class ArchivedPaymentDetail(BaseModel):
    file_id: FileId
    statement_index: int
    entry_sequence: int
    booking_date: date
    batch_amount: Decimal
    detail: TransactionDetail


class ArchivedPaymentEvidence(BaseModel):
    statement_count: int = 0
    overlapping_reported_periods: int = 0
    reported_period_coverage: ReportedPeriodCoverage = "unproven"
    uncovered_period_count: int = 0
    uncovered_periods: list[StatementDateRange] = Field(default_factory=list)
    overlapping_export_receipts: int = 0
    unreadable_receipt_sources: int = 0
    export_receipts: list[ExportReceipt] = Field(default_factory=list)
    booked_candidate_rows: int = 0
    other_status_candidate_rows: int = 0
    undated_candidate_rows: int = 0
    booked_candidates: list[ArchivedEntry] = Field(default_factory=list)
    booked_detail_candidate_rows: int = 0
    booked_detail_candidates: list[ArchivedPaymentDetail] = Field(default_factory=list)
    adjustment_candidate_rows: int = 0
    adjustment_candidates: list[ArchivedPaymentAdjustment] = Field(default_factory=list)


class LivePaymentEvidence(BaseModel):
    status: Literal[
        "not_requested", "not_applicable", "reference_unavailable", "unavailable", "available"
    ]
    observed_at: datetime | None = None
    response_count: int | None = None
    candidate_count: int = 0
    candidates: list[PaymentStatusItem] = Field(default_factory=list)


class RecentPaymentEvidence(BaseModel):
    status: Literal[
        "not_requested",
        "reference_unavailable",
        "unavailable",
        "available",
        "account_unverified",
        "outside_bank_amount_search",
    ] = "not_requested"
    observed_at: datetime | None = None
    pages_read: int = 0
    has_more: bool | None = None
    filter_coverage: MutationFilterCoverage | None = None
    snapshot_id: FileId | None = None
    account_identity: Literal["verified", "suffix_only"] | None = None
    bank_amount_search: BankAmountSearch | None = None
    clear_cache_requested: bool | None = None
    candidate_count: int = 0
    candidates: list[SoftTokenEntry] = Field(default_factory=list)
    status_candidate_count_without_booking_date: int = 0
    status_candidates_without_booking_date: list[SoftTokenEntry] = Field(default_factory=list)


class PaymentEvidence(BaseModel):
    account_last_four: AccountLastFour
    start_date: date
    end_date: date
    archive: ArchivedPaymentEvidence
    live: LivePaymentEvidence
    scheduled: LivePaymentEvidence = Field(
        default_factory=lambda: LivePaymentEvidence(status="not_requested")
    )
    direct_debits: LivePaymentEvidence = Field(
        default_factory=lambda: LivePaymentEvidence(status="not_requested")
    )
    recent_mutations: RecentPaymentEvidence = Field(default_factory=RecentPaymentEvidence)
    app_code_snapshot: RecentPaymentEvidence = Field(default_factory=RecentPaymentEvidence)


class PaymentModelSummary(BaseModel):
    model_id: int
    alias: str | None
    account_last_four: str | None


class PaymentModelsPage(BaseModel):
    observed_at: datetime
    total_models: int
    has_more: bool
    models: list[PaymentModelSummary]


def _validate_future_execution_date(value: date) -> date:
    if value <= datetime.now(ZoneInfo("Europe/Amsterdam")).date():
        raise ValueError("Choose a future execution date in the Netherlands.")
    return value


FutureExecutionDate = Annotated[date, AfterValidator(_validate_future_execution_date)]


class TransferDraftRequest(BaseModel):
    account_id: AccountId
    recipient_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=70)
    ]
    recipient_iban: str
    amount: Annotated[Decimal, Field(gt=0, decimal_places=2)]
    description: Annotated[str, StringConstraints(max_length=140)] = ""
    payment_reference: Annotated[str, StringConstraints(max_length=35)] = ""
    execution_date: FutureExecutionDate | None = None

    @field_validator("recipient_iban")
    @classmethod
    def validate_iban(cls, value: str) -> str:
        return normalize_dutch_iban(value)


class OwnAccountTransferDraftRequest(BaseModel):
    source_account_id: AccountId
    destination_account_id: AccountId
    amount: Annotated[Decimal, Field(gt=0, decimal_places=2)]
    description: Annotated[str, StringConstraints(max_length=140)] = ""
    execution_date: FutureExecutionDate | None = None

    @model_validator(mode="after")
    def validate_accounts(self) -> "OwnAccountTransferDraftRequest":
        if self.source_account_id == self.destination_account_id:
            raise ValueError("Choose different source and destination accounts.")
        return self


class TransferFormInspection(BaseModel):
    account_last_four: AccountLastFour
    requested_source_selected: bool
    recipient_fields: Literal["domestic", "own_account", "unverified"]
    draft_state: Literal["blank", "has_values", "unverified"]
    currency_is_eur: bool | None = None
    country_is_nl: bool | None = None
    execution_timing: Literal["immediate", "requires_review", "unverified"]


class TransferDraft(BaseModel):
    status: Literal["review_in_chrome"] = "review_in_chrome"
    account_last_four: AccountLastFour
    recipient_last_four: AccountLastFour
    amount: Decimal
    currency: Literal["EUR"] = "EUR"
    execution_timing: Literal["immediate", "scheduled", "unverified"] = "unverified"
    execution_date: date | None = None
