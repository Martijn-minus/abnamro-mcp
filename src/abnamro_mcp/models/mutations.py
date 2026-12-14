from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .common import CurrencyCode, Direction, ExactAmount

MAX_LIVE_TRANSACTION_PAGES = 5
MutationDateBasis = Literal["transaction", "booking"]
BANK_CODE_PATTERN = r"[A-Za-z0-9_-]{1,48}"
MutationCodes = Annotated[
    list[
        Annotated[str, StringConstraints(strip_whitespace=True, pattern=f"^{BANK_CODE_PATTERN}$")]
    ],
    Field(min_length=1, max_length=20),
]


class BankAmountSearch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=2, allow_inf_nan=False)]
    direction: Direction

    @property
    def signed_amount(self) -> Decimal:
        return self.amount if self.direction == "incoming" else self.amount.copy_negate()


class SoftTokenEntry(BaseModel):
    transaction_timestamp: datetime
    amount: Decimal
    currency: CurrencyCode
    counterparty: str
    description_lines: list[str]
    booking_date: date | None = None
    value_date: date | None = None
    payment_status: str | None = None
    mutation_code: str | None = None
    balance_after_mutation: Annotated[Decimal, Field(allow_inf_nan=False)] | None = None


class MutationBalance(BaseModel):
    balance: Annotated[Decimal, Field(allow_inf_nan=False)]
    currency: CurrencyCode | None = None
    booking_date: date
    transaction_timestamp: datetime


class MutationFilters(BaseModel):
    start_date: date | None = None
    end_date: date | None = None
    date_basis: MutationDateBasis = "transaction"
    query: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
        | None
    ) = None
    direction: Direction | None = None
    amount: ExactAmount | None = None
    currency: CurrencyCode | None = None
    mutation_codes: MutationCodes | None = None

    @model_validator(mode="after")
    def validate_period(self) -> "MutationFilters":
        if (
            self.start_date is not None
            and self.end_date is not None
            and self.start_date > self.end_date
        ):
            raise ValueError("The start date must be on or before the end date.")
        return self


class MutationFilterCoverage(BaseModel):
    scanned_entries: int
    date_basis: MutationDateBasis
    matching_rows_without_date: int = 0
    matching_rows_without_mutation_code: int | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
