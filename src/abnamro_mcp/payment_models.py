"""Read and mask saved payment models returned by ABN AMRO."""

import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from .models.payments import PaymentModelsPage, PaymentModelSummary
from .statements import MAX_FILE_BYTES, StatementError

if TYPE_CHECKING:
    from playwright.async_api import Page

PAYMENT_MODELS_PATH = "/paymentmodels"
_ACCOUNT_NUMBER = re.compile(r"[A-Z0-9]{5,34}")


class _BankModel(BaseModel):
    model_id: int = Field(alias="id", ge=0)
    alias: str | None = Field(default=None, max_length=200)
    account: str | None = Field(default=None, alias="accountNumber", repr=False)


class _BankModelRow(BaseModel):
    model: _BankModel = Field(alias="paymentModel")


class _BankModelList(BaseModel):
    total: int = Field(alias="totalNumberOfElements", ge=0)
    rows: list[_BankModelRow] = Field(alias="paymentModels", max_length=100)


class _BankModelResponse(BaseModel):
    page: _BankModelList = Field(alias="paymentModelList")


def parse_payment_models(body: bytes) -> PaymentModelsPage:
    if len(body) > MAX_FILE_BYTES:
        raise StatementError("The payment model response exceeded the local size limit.")
    try:
        page = _BankModelResponse.model_validate_json(body).page
    except ValueError:
        raise StatementError("ABN AMRO did not return usable payment models.") from None
    if page.total < len(page.rows) or len({row.model.model_id for row in page.rows}) != len(
        page.rows
    ):
        raise StatementError("ABN AMRO returned inconsistent payment models.")

    models = []
    for row in page.rows:
        model = row.model
        account = re.sub(r"[\s.-]+", "", model.account or "").upper()
        account_last_four = account[-4:] if _ACCOUNT_NUMBER.fullmatch(account) else None
        alias = model.alias
        if alias and account_last_four:
            account_in_alias = r"[\s.-]*".join(account)
            alias = re.sub(account_in_alias, f"…{account_last_four}", alias, flags=re.IGNORECASE)
        models.append(
            PaymentModelSummary(
                model_id=model.model_id,
                alias=alias,
                account_last_four=account_last_four,
            )
        )
    return PaymentModelsPage(
        observed_at=datetime.now(UTC),
        total_models=page.total,
        has_more=len(models) < page.total,
        models=models,
    )


async def read_chrome_payment_models(page: "Page") -> PaymentModelsPage:
    response = await page.request.get(
        f"https://www.abnamro.nl{PAYMENT_MODELS_PATH}", max_redirects=0, timeout=12000
    )
    try:
        if response.status != 200:
            raise StatementError("Chrome could not read saved payment models from ABN AMRO.")
        return parse_payment_models(await response.body())
    finally:
        await response.dispose()
