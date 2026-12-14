from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import AnyHttpUrl, BaseModel, StrictBool, StringConstraints, model_validator

from .common import AccountId, AccountLastFour
from .mutations import MutationFilterCoverage
from .soft_token import SoftTokenResult
from .statements import ExportReceipt, ImportReceipt, PdfStatementFile

__all__ = [
    "DownloadAccount",
    "DownloadAccounts",
    "ExportReceipt",
    "ExportRequest",
    "ImportReceipt",
    "LiveBalance",
    "LiveTransactions",
    "LoginPhase",
    "LoginStatus",
    "SessionContinuation",
    "SignOutStatus",
]


class LoginPhase(StrEnum):
    CLOSED = "closed"
    OPENING = "opening"
    WAITING = "waiting"
    SIGNED_IN = "signed_in"
    EXPIRED = "expired"
    CHECKING = "checking"
    ERROR = "error"


class LoginStatus(BaseModel):
    phase: LoginPhase
    last_session_extension_at: datetime | None = None
    last_import: ImportReceipt | None = None
    download_failed: bool = False
    last_pdf_import: PdfStatementFile | None = None


class LocalLoginCardView(BaseModel):
    url: AnyHttpUrl


class SessionContinuation(LoginStatus):
    continued: bool = False


SessionExtensionCardId = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")]


class SessionExtensionRequest(BaseModel):
    card_id: SessionExtensionCardId
    enabled: StrictBool


class SignOutStatus(LoginStatus):
    bank_confirmed: bool = False


class TaskListView(BaseModel):
    status: Literal["view_opened"] = "view_opened"
    observed_at: datetime


class DownloadAccount(BaseModel):
    account_id: AccountId
    name: str
    last_four: str


class DownloadAccounts(BaseModel):
    accounts: list[DownloadAccount]


class LiveBalance(BaseModel):
    account_last_four: AccountLastFour
    observed_at: datetime
    source: Literal["internet_banking_products"] = "internet_banking_products"
    currency: str
    balance: Decimal
    spending_balance: Decimal | None = None
    reservations: Decimal | None = None


class LiveTransactions(SoftTokenResult):
    account_last_four: AccountLastFour
    observed_at: datetime
    filter_coverage: MutationFilterCoverage | None = None


class ExportRequest(BaseModel):
    account_id: AccountId
    start_date: date
    end_date: date

    @model_validator(mode="after")
    def validate_period(self) -> "ExportRequest":
        if self.start_date > self.end_date:
            raise ValueError("The start date must be on or before the end date.")
        return self
