"""Parse the selected account balance in a bank contract-list response."""

import json
import re
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from .models.common import AccountKind, normalize_dutch_iban
from .statements import MAX_FILE_BYTES, StatementError


class ContractBalance(BaseModel):
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")] = Field(alias="currencyCode")
    amount: Decimal
    spending_balance: Decimal | None = Field(default=None, alias="spendingBalance")
    reservations: Decimal | None = Field(default=None, alias="sumOfReservations")


class _Contract(BaseModel):
    account_number: str | None = Field(default=None, alias="accountNumber", repr=False)
    balance: object = None
    resource_type: str | None = Field(default=None, alias="resourceType")
    is_blocked: bool | None = Field(default=None, alias="isBlocked")
    status: str | None = None
    product: object = None


class _ContractRow(BaseModel):
    contract: _Contract


class _BankOverview(BaseModel):
    contracts: list[_ContractRow] = Field(alias="contractList")


def find_account_balance(body: bytes, account_number: str) -> ContractBalance:
    return parse_account_balance(_decode_contracts(body), account_number)


def _decode_contracts(body: bytes) -> object:
    if len(body) > MAX_FILE_BYTES:
        raise StatementError("The bank contracts response exceeded the local size limit.")
    try:
        return json.loads(body, parse_float=Decimal)
    except (ValueError, RecursionError):
        raise StatementError("ABN AMRO returned an unrecognized contracts response.") from None


def _overview(data: object) -> _BankOverview:
    try:
        return _BankOverview.model_validate(data)
    except ValueError:
        raise StatementError("ABN AMRO returned an unrecognized contracts response.") from None


def find_transaction_accounts(body: bytes) -> dict[str, AccountKind | None]:
    """Return unique ABN AMRO payment or savings accounts from a signed-in contract list."""
    accounts: dict[str, AccountKind | None] = {}
    seen = set()
    for row in _overview(_decode_contracts(body)).contracts:
        contract = row.contract
        if contract.account_number is None:
            continue
        try:
            iban = normalize_dutch_iban(contract.account_number)
        except ValueError:
            continue
        if iban[4:8] != "ABNA":
            continue
        if iban in seen:
            accounts.pop(iban, None)
            continue
        seen.add(iban)
        product = contract.product
        account_type = product.get("accountType") if isinstance(product, dict) else None
        product_group = product.get("productGroup") if isinstance(product, dict) else None
        if (
            contract.resource_type in {None, "Account"}
            and contract.is_blocked is not True
            and contract.status in {None, "ACTIVE"}
            and account_type in (None, "CURRENT_ACCOUNT", "SAVINGS_ACCOUNT")
        ):
            kind: AccountKind | None = None
            if product_group == "SAVINGS_ACCOUNTS" or account_type == "SAVINGS_ACCOUNT":
                kind = "savings"
            elif product_group == "PAYMENT_ACCOUNTS" or (
                product_group is None and account_type == "CURRENT_ACCOUNT"
            ):
                kind = "payment"
            accounts[iban] = kind
    return accounts


def parse_account_balance(data: object, account_number: str) -> ContractBalance:
    # Chrome's export page identifies the account with its ten domestic digits.
    if re.fullmatch(r"[0-9]{10}", account_number):
        account_pattern = re.compile(r"NL[0-9]{2}ABNA" + account_number)
    elif re.fullmatch(r"NL[0-9]{2}ABNA[0-9]{10}", account_number):
        account_pattern = re.compile(account_number)
    else:
        raise StatementError("Use a verified ABN AMRO account for the balance.")
    overview = _overview(data)
    matches = [
        row.contract
        for row in overview.contracts
        if row.contract.account_number and account_pattern.fullmatch(row.contract.account_number)
    ]
    if len(matches) != 1:
        raise StatementError("ABN AMRO did not identify one matching account.")
    try:
        return ContractBalance.model_validate(matches[0].balance)
    except ValueError:
        raise StatementError("ABN AMRO did not return a usable balance for this account.") from None
