import re
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

FileId = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


AccountLastFour = Annotated[str, StringConstraints(pattern=r"^[0-9]{4}$")]
AccountKind = Literal["payment", "savings"]


AccountId = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")]

PaymentReferenceText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]

Direction = Literal["incoming", "outgoing"]
ExactAmount = Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]
CurrencyCode = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]


def _iban_remainder(iban: str) -> int:
    digits = "".join(str(ord(c) - 55) if c.isalpha() else c for c in iban[4:] + iban[:4])
    return int(digits) % 97


def normalize_dutch_iban(value: str) -> str:
    iban = re.sub(r"\s+", "", value).upper()
    if not re.fullmatch(r"NL[0-9]{2}[A-Z]{4}[0-9]{10}", iban):
        raise ValueError("Enter a Dutch IBAN.")
    if _iban_remainder(iban) != 1:
        raise ValueError("The IBAN check digits do not match.")
    return iban


def abn_iban_from_account_number(account_number: str) -> str:
    if not re.fullmatch(r"[0-9]{10}", account_number):
        raise ValueError("Use a verified ABN AMRO account number.")
    bank_account = "ABNA" + account_number
    check_digits = 98 - _iban_remainder("NL00" + bank_account)
    return f"NL{check_digits:02d}{bank_account}"
