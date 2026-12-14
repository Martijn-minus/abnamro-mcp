from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, Field, StringConstraints, model_validator

from .common import AccountLastFour, FileId

PaymentReferenceKind = Literal[
    "account_servicer",
    "end_to_end",
    "mandate",
    "payment_information",
    "creditor",
    "document",
    "unstructured_payment_reference",
]
ReportedPeriodCoverage = Literal["full", "partial", "unproven"]
_REFERENCE_PLACEHOLDERS = frozenset(
    {"NONREF", "NOTPROVIDED", "NOT PROVIDED", "N/A", "NONE", "0", "-"}
)


def usable_payment_reference(value: str | None) -> str | None:
    reference = (value or "").strip()
    return reference if reference and reference.upper() not in _REFERENCE_PLACEHOLDERS else None


class PaymentReference(BaseModel):
    kind: PaymentReferenceKind
    value: str
    detail_index: int = Field(ge=1)


class Balance(BaseModel):
    kind: str
    date: date
    amount: Decimal
    currency: str


class TransactionDetail(BaseModel):
    detail_index: int = Field(ge=1)
    amount: Decimal | None = None
    currency: str | None = None
    amount_source: Literal["transaction_amount", "detail_amount"] | None = None
    description: str
    payment_references: list[PaymentReference]
    unstructured_remittance: list[str] = Field(default_factory=list, exclude=True, repr=False)
    has_return_information: bool

    def matches_query(self, term: str) -> bool:
        return term in self.description.casefold() or any(
            term in item.value.casefold() for item in self.payment_references
        )

    def matches_payment_reference(self, term: str) -> bool:
        return any(item.value.casefold() == term for item in self.payment_references) or any(
            value.casefold() == term for value in self.unstructured_remittance
        )


DetailAmountCoverage = Literal["not_a_batch", "incomplete", "does_not_reconcile", "reconciled"]
BANK_TRANSACTION_CODE_PART = r"[A-Z0-9]{4}"
BankTransactionCodePart = Annotated[
    str, StringConstraints(pattern=f"^{BANK_TRANSACTION_CODE_PART}$")
]
BankTransactionFamilies = Annotated[
    list[BankTransactionCodePart], Field(min_length=1, max_length=20)
]


class BankTransactionCode(BaseModel):
    domain: BankTransactionCodePart
    family: BankTransactionCodePart
    subfamily: BankTransactionCodePart | None = None


class Entry(BaseModel):
    sequence: int
    booking_date: date | None
    value_date: date | None
    amount: Decimal
    currency: str
    status: str | None
    reference: str | None
    description: str
    detail_count: int
    bank_transaction_code: BankTransactionCode | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    payment_references: list[PaymentReference] = Field(default_factory=list)
    transaction_details: list[TransactionDetail] = Field(
        default_factory=list, exclude=True, repr=False
    )
    detail_amount_coverage: DetailAmountCoverage = Field(default="not_a_batch", exclude=True)
    reversal_indicator: bool | None = None
    has_return_information: bool = False

    def matches_bank_transaction_families(self, families: set[str]) -> bool:
        return not families or (
            self.bank_transaction_code is not None and self.bank_transaction_code.family in families
        )

    def matches_query(self, term: str) -> bool:
        return (
            term in self.description.casefold()
            or term in (self.reference or "").casefold()
            or any(term in item.value.casefold() for item in self.payment_references)
        )

    def matches_payment_reference(self, term: str) -> bool:
        legacy = usable_payment_reference(self.reference)
        return (
            (legacy is not None and legacy.casefold() == term)
            or any(item.value.casefold() == term for item in self.payment_references)
            or any(detail.matches_payment_reference(term) for detail in self.transaction_details)
        )


class StatementSummary(BaseModel):
    index: int
    account_last_four: str
    period_start: date | None
    period_end: date | None
    first_booking_date: date | None
    last_booking_date: date | None
    entry_count: int
    undated_entries: int
    balances: list[Balance]


class StatementDateRange(BaseModel):
    start_date: date
    end_date: date

    @model_validator(mode="after")
    def validate_order(self) -> "StatementDateRange":
        if self.start_date > self.end_date:
            raise ValueError("The start date must be on or before the end date.")
        return self


class StatementCoverageRequest(StatementDateRange):
    account_last_four: AccountLastFour
    file_ids: Annotated[list[FileId], Field(min_length=1, max_length=50)] | None = None


class ExportSelectionCoverage(BaseModel):
    status: ReportedPeriodCoverage
    overlapping_receipts: int
    unverifiable_receipts: int
    unreadable_receipt_sources: int
    uncovered_period_count: int
    uncovered_periods: list[StatementDateRange]
    next_offset: int | None


class StatementCoverageReport(StatementDateRange):
    account_last_four: AccountLastFour
    statement_count: int
    statements_without_period: int
    overlapping_reported_periods: int
    reported_period_coverage: ReportedPeriodCoverage
    uncovered_period_count: int
    uncovered_periods: list[StatementDateRange]
    next_offset: int | None
    export_selections: ExportSelectionCoverage


class StatementFile(BaseModel):
    file_id: FileId
    statements: list[StatementSummary]


class ImportReceipt(BaseModel):
    statements: int
    transactions: int


class ExportArchiveObservation(BaseModel):
    recorded_at: AwareDatetime
    first_booking_date: date | None
    last_booking_date: date | None
    undated_transactions: int
    dates_outside_selection: bool


class ExportReceipt(ImportReceipt):
    file_id: FileId
    account_last_four: AccountLastFour
    start_date: date
    end_date: date
    archive_observation: ExportArchiveObservation | None = None


class ExportReceiptPage(BaseModel):
    file_id: FileId
    total_receipts: int
    next_offset: int | None
    receipts: list[ExportReceipt]


class StatementPage(BaseModel):
    total_files: int
    next_offset: int | None
    files: list[StatementFile]


class ClosingBalanceEvidence(BaseModel):
    file_id: FileId
    statement_index: int
    balance: Balance


class ArchivedClosingBalance(BaseModel):
    currency: str
    balance_date: date
    status: Literal["exact", "earlier", "conflict"]
    amount: Decimal | None
    evidence_count: int
    evidence: list[ClosingBalanceEvidence]


class ClosingBalanceLookup(BaseModel):
    account_last_four: AccountLastFour
    as_of: date
    balances: list[ArchivedClosingBalance]


class EntriesPage(BaseModel):
    file_id: FileId
    statement_index: int
    total_matches: int
    next_offset: int | None
    entries: list[Entry]


class ArchivedEntry(BaseModel):
    file_id: FileId
    statement_index: int
    account_last_four: AccountLastFour
    entry: Entry


class TransactionDetailsPage(BaseModel):
    source: ArchivedEntry
    detail_amount_coverage: DetailAmountCoverage
    next_offset: int | None
    details: list[TransactionDetail]


class ArchiveSearchPage(BaseModel):
    total_matches: int
    next_offset: int | None
    entries: list[ArchivedEntry]


class PdfStatementMatch(BaseModel):
    archive: str
    document_index: int
    page_number: int
    text: str


class PdfStatementFile(BaseModel):
    file_id: FileId
    archive: str
    size_bytes: int
    document_count: int


class PdfStatementSearchPage(BaseModel):
    total_matches: int
    next_offset: int | None
    matches: list[PdfStatementMatch]


class CurrencyTotals(BaseModel):
    currency: str
    entry_count: int = 0
    incoming: Decimal = Decimal(0)
    outgoing: Decimal = Decimal(0)
    net: Decimal = Decimal(0)


class TransactionTotals(BaseModel):
    file_id: FileId
    statement_index: int
    total_matches: int
    currencies: list[CurrencyTotals]


class ArchiveEntryLocation(BaseModel):
    file_id: FileId
    statement_index: int
    sequence: int


class ArchiveTransactionTotals(BaseModel):
    account_last_four: AccountLastFour
    start_date: date
    end_date: date
    source_files: int = 0
    first_booking_date: date | None = None
    last_booking_date: date | None = None
    booked_rows_found: int = 0
    booked_rows_without_bank_transaction_code: int | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    duplicate_rows_removed: int = 0
    unreferenced_rows_counted: int = 0
    pending_or_informational_rows: int = 0
    unknown_status_rows: int = 0
    undated_rows_in_sources: int = 0
    conflicting_reference_groups: int = 0
    conflicting_rows_excluded: int = 0
    conflict_examples: list[list[ArchiveEntryLocation]] = Field(default_factory=list)
    currencies: list[CurrencyTotals] = Field(default_factory=list)
