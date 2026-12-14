"""Decode the paginated transaction format shared by both bank sessions."""

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from .models.common import Direction
from .models.mutations import BANK_CODE_PATTERN, BankAmountSearch, SoftTokenEntry
from .models.soft_token import SoftTokenResult
from .statements import MAX_FILE_BYTES, StatementError

_BANK_ZONE = ZoneInfo("Europe/Amsterdam")
_DECIMAL_BALANCE = TypeAdapter(Decimal, config={"allow_inf_nan": False})


class BankAmountSearchMismatch(StatementError):
    """The bank returned at least one row outside the requested amount search."""


class MutationAccountMismatch(StatementError):
    """The bank returned a transaction whose account could not be matched."""


def bank_amount_parameters(amount: Decimal, direction: Direction) -> dict[str, str]:
    digits = format(amount, "f")
    indicator = "CREDIT" if direction == "incoming" else "DEBIT"
    return {
        "amountFrom": digits,
        "amountTo": digits,
        "cdIndicatorAmountFrom": indicator,
        "cdIndicatorAmountTo": indicator,
    }


def _bank_date(value: object) -> date | None:
    if not isinstance(value, (int, str)) or not re.fullmatch(r"[1-9][0-9]{11,13}", str(value)):
        return None
    try:
        return datetime.fromtimestamp(int(value) // 1000, tz=UTC).astimezone(_BANK_ZONE).date()
    except (ValueError, OverflowError, OSError):
        return None


def _bank_code(value: object) -> str | None:
    if not isinstance(value, (int, str)) or isinstance(value, bool):
        return None
    code = str(value).strip()
    return code if re.fullmatch(BANK_CODE_PATTERN, code) else None


class _Mutation(BaseModel):
    amount: Decimal
    account_number: object = Field(default=None, alias="accountNumber")
    currency: str = Field(alias="currencyIsoCode")
    counterparty: str = Field(alias="counterAccountName")
    description_lines: list[str] = Field(alias="descriptionLines")
    timestamp: str = Field(alias="transactionTimestamp")
    booking_timestamp: object = Field(default=None, alias="bookDate")
    value_timestamp: object = Field(default=None, alias="valueDate")
    payment_status: object = Field(default=None, alias="paymentStatus")
    mutation_code: object = Field(default=None, alias="mutationCode")
    balance_after_mutation: object = Field(default=None, alias="balanceAfterMutation")

    def check_account(self, iban: str) -> bool:
        if self.account_number is None:
            return False
        if isinstance(self.account_number, (str, int)) and not isinstance(
            self.account_number, bool
        ):
            value = "".join(str(self.account_number).split()).upper()
            if not value:
                return False
            if value == iban or (
                re.fullmatch(r"[0-9]{1,10}", value) and value.zfill(10) == iban[8:]
            ):
                return True
        raise MutationAccountMismatch(
            "ABN AMRO returned a transaction account that did not match the requested account."
        )

    def entry(self) -> SoftTokenEntry:
        if not re.fullmatch(r"[0-9]{17}", self.timestamp):
            raise ValueError("Unrecognized transaction date")
        balance = None
        if self.balance_after_mutation is not None:
            try:
                balance = _DECIMAL_BALANCE.validate_python(self.balance_after_mutation)
            except ValidationError:
                pass
        return SoftTokenEntry(
            transaction_timestamp=datetime.strptime(self.timestamp, "%Y%m%d%H%M%S%f"),
            amount=self.amount,
            currency=self.currency,
            counterparty=self.counterparty,
            description_lines=self.description_lines,
            booking_date=_bank_date(self.booking_timestamp),
            value_date=_bank_date(self.value_timestamp),
            payment_status=_bank_code(self.payment_status),
            mutation_code=_bank_code(self.mutation_code),
            balance_after_mutation=balance,
        )


class _MutationRow(BaseModel):
    mutation: _Mutation


class _Mutations(BaseModel):
    cursor: str | None = Field(default=None, alias="lastMutationKey", max_length=2048)
    clear_cache: bool = Field(alias="clearCacheIndicator")
    rows: list[_MutationRow] = Field(alias="mutations")


class _MutationsResponse(BaseModel):
    page: _Mutations = Field(alias="mutationsList")


@dataclass
class MutationPages:
    iban: str = field(repr=False)
    bank_amount_search: BankAmountSearch | None = None
    cursor: str | None = None
    pages_read: int = 0
    clear_cache_requested: bool = False
    account_checked_rows: int = 0
    entries: list[SoftTokenEntry] = field(default_factory=list)
    _seen: set[str] = field(default_factory=set)

    def request_parameters(self, *, include_actions: str) -> dict[str, str]:
        parameters = {"accountNumber": self.iban, "includeActions": include_actions}
        if self.bank_amount_search is not None:
            search = self.bank_amount_search
            parameters.update(bank_amount_parameters(search.amount, search.direction))
            parameters.update(pageSize="20", includeActions="BASIC")
        if self.cursor is not None:
            parameters["lastMutationKey"] = self.cursor
        return parameters

    def add(self, body: bytes) -> None:
        if len(body) > MAX_FILE_BYTES:
            raise StatementError("An ABN AMRO transaction page exceeded the local size limit.")
        try:
            data = json.loads(body, parse_float=Decimal)
        except (ValueError, RecursionError):
            raise StatementError("ABN AMRO did not return usable transactions.") from None
        self.add_decoded(data)

    def add_decoded(self, data: object) -> None:
        try:
            page = _MutationsResponse.model_validate(data).page
            entries = [row.mutation.entry() for row in page.rows]
        except (ValueError, RecursionError):
            raise StatementError("ABN AMRO did not return usable transactions.") from None

        account_checked_rows = sum(row.mutation.check_account(self.iban) for row in page.rows)
        if self.bank_amount_search is not None and any(
            entry.amount != self.bank_amount_search.signed_amount for entry in entries
        ):
            raise BankAmountSearchMismatch(
                "ABN AMRO returned transactions outside the exact amount and direction requested."
            )
        if page.cursor is not None:
            if not page.cursor or page.cursor in self._seen:
                raise StatementError("ABN AMRO repeated or returned an empty transaction cursor.")
            self._seen.add(page.cursor)
        self.cursor = page.cursor
        self.pages_read += 1
        self.clear_cache_requested |= page.clear_cache
        self.account_checked_rows += account_checked_rows
        self.entries.extend(entries)

    def result(self) -> SoftTokenResult:
        return SoftTokenResult(
            pages_read=self.pages_read,
            has_more=self.cursor is not None,
            clear_cache_requested=self.clear_cache_requested,
            entries=self.entries,
            account_checked_rows=self.account_checked_rows,
            bank_amount_search=self.bank_amount_search,
        )
