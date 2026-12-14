import re
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StrictBool,
    StringConstraints,
    field_validator,
    model_validator,
)

from .common import (
    AccountId,
    AccountKind,
    AccountLastFour,
    CurrencyCode,
    FileId,
    normalize_dutch_iban,
)
from .diagnostics import EndpointProbeReport
from .mutations import BankAmountSearch, MutationBalance, MutationFilterCoverage, SoftTokenEntry
from .payments import PaymentModelsPage

PaymentModelsStatus = Literal["not_requested", "available", "unavailable"]
AppCodeProfileId = Annotated[str, StringConstraints(pattern=r"^(?:default|[a-f0-9]{32})$")]


class AppCodeProfile(BaseModel):
    profile_id: AppCodeProfileId
    account_last_four: AccountLastFour
    card_last_two: Annotated[str, StringConstraints(pattern=r"^[0-9]{2}$")]


class AppCodeAccountChoice(BaseModel):
    account_id: AccountId
    account_last_four: AccountLastFour
    kind: AccountKind | None = None
    sign_in_account: bool


class SoftTokenResult(BaseModel):
    pages_read: Annotated[int, Field(ge=1, le=10)]
    has_more: bool
    clear_cache_requested: bool
    entries: list[SoftTokenEntry]
    account_checked_rows: int = Field(default=0, ge=0)
    bank_amount_search: BankAmountSearch | None = None


class AppCodeBalance(BaseModel):
    observed_at: datetime
    currency: CurrencyCode
    balance: Decimal
    spending_balance: Decimal | None = None
    reservations: Decimal | None = None


class AppCodeLiveBalance(AppCodeBalance):
    account_last_four: AccountLastFour
    source: Literal["app_code_contracts"] = "app_code_contracts"


class SoftTokenSnapshot(SoftTokenResult):
    account_last_four: AccountLastFour
    account_number: Annotated[str, StringConstraints(pattern=r"^[0-9]{10}$")] | None = Field(
        default=None, repr=False
    )
    fetched_at: datetime
    account_balance: AppCodeBalance | None = None
    payment_models_status: PaymentModelsStatus = "not_requested"
    payment_models: PaymentModelsPage | None = None
    endpoint_report: EndpointProbeReport | None = None

    @model_validator(mode="after")
    def validate_account_suffix(self) -> "SoftTokenSnapshot":
        if self.account_number is not None and not self.account_number.endswith(
            self.account_last_four
        ):
            raise ValueError("The snapshot account does not match the saved suffix.")
        return self


class SoftTokenReceipt(BaseModel):
    snapshot_id: FileId
    account_last_four: AccountLastFour
    fetched_at: datetime
    pages_read: int
    has_more: bool
    clear_cache_requested: bool
    entry_count: int
    account_checked_rows: int = Field(default=0, ge=0)
    endpoint_report_available: bool = False
    bank_amount_search: BankAmountSearch | None = None


class SoftTokenSnapshotPage(BaseModel):
    total_snapshots: int
    next_offset: int | None
    snapshots: list[SoftTokenReceipt]


class SoftTokenEntriesPage(BaseModel):
    source: SoftTokenReceipt
    total_matches: int
    next_offset: int | None
    entries: list[SoftTokenEntry]
    filter_coverage: MutationFilterCoverage


class AppCodeBalanceResult(BaseModel):
    source: SoftTokenReceipt
    account_balance: AppCodeBalance | None
    latest_mutation_balance: MutationBalance | None = None
    mutation_balance_status: Literal["available", "unavailable", "conflicting"] = "unavailable"


class AppCodePaymentModelsResult(BaseModel):
    source: SoftTokenReceipt
    status: PaymentModelsStatus
    payment_models: PaymentModelsPage | None


class AppCodeEndpointReportResult(BaseModel):
    source: SoftTokenReceipt
    report: EndpointProbeReport | None


class SoftTokenLoginPhase(StrEnum):
    CLOSED = "closed"
    WAITING = "waiting"
    READING = "reading"
    AUTHENTICATED = "authenticated"
    PROBED = "probed"
    BALANCE_READ = "balance_read"
    SAVED = "saved"
    FAILED = "failed"
    EXPIRED = "expired"


class AppCodePreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool = False
    save_transactions: StrictBool = False
    read_payment_models: StrictBool = False
    probe_endpoints: StrictBool = False
    profile_id: AppCodeProfileId | None = None

    @model_validator(mode="after")
    def validate_permissions(self) -> "AppCodePreferences":
        if self.read_payment_models and not self.save_transactions:
            raise ValueError("Including payment models requires permission to save transactions.")
        return self


class SoftTokenLoginStatus(BaseModel):
    phase: SoftTokenLoginPhase
    url: str | None = None
    receipt: SoftTokenReceipt | None = None
    keychain_save: Literal["saved", "failed"] | None = None
    endpoint_report: EndpointProbeReport | None = None
    live_balance: AppCodeLiveBalance | None = None
    preferences: AppCodePreferences = Field(default_factory=AppCodePreferences)
    error_code: Literal["bank_amount_search_mismatch", "balance_unavailable"] | None = None


class AppCodeCredentialAction(StrEnum):
    ONCE = "once"
    REMEMBER = "remember"
    USE_SAVED = "use_saved"


class SoftTokenCredentials(BaseModel):
    iban: str = Field(repr=False)
    card: Annotated[int, Field(ge=1, le=65535, repr=False)]
    pin: SecretStr = Field(repr=False)

    @field_validator("iban")
    @classmethod
    def validate_iban(cls, value: str) -> str:
        iban = normalize_dutch_iban(value)
        if iban[4:8] != "ABNA":
            raise ValueError("Enter an ABN AMRO IBAN.")
        return iban

    @field_validator("pin")
    @classmethod
    def validate_pin(cls, value: SecretStr) -> SecretStr:
        if not re.fullmatch(r"[0-9]{5}", value.get_secret_value()):
            raise ValueError("Enter a five-digit app code.")
        return value
