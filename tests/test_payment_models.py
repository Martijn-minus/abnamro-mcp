import asyncio
import json
from types import SimpleNamespace

import pytest

from abnamro_mcp.payment_models import parse_payment_models, read_chrome_payment_models
from abnamro_mcp.statements import StatementError


def bank_models(total):
    return json.dumps(
        {
            "paymentModelList": {
                "totalNumberOfElements": total,
                "paymentModels": [
                    {
                        "paymentModel": {
                            "id": 5,
                            "accountNumber": "NL38ABNA0000001234",
                            "alias": "Supplier NL38 ABNA 0000 0012 34",
                            "contact": {"address": "Synthetic private address"},
                        }
                    },
                    {"paymentModel": {"id": 6, "accountNumber": "123", "alias": "Unknown account"}},
                ],
            }
        }
    ).encode()


def test_chrome_models_are_masked_and_partial_when_more_exist():
    requests = []

    async def body():
        return bank_models(3)

    async def dispose():
        requests.append("disposed")

    async def get(url, *, max_redirects, timeout):
        assert max_redirects == 0 and timeout == 12000
        requests.append(url)
        return SimpleNamespace(status=200, body=body, dispose=dispose)

    page = SimpleNamespace(request=SimpleNamespace(get=get))
    result = asyncio.run(read_chrome_payment_models(page))
    assert requests == ["https://www.abnamro.nl/paymentmodels", "disposed"]
    assert result.total_models == 3 and result.has_more
    assert result.models[0].alias == "Supplier …1234"
    assert result.models[0].account_last_four == "1234"
    assert result.models[1].account_last_four is None
    assert "Synthetic private address" not in result.model_dump_json()


def test_payment_models_reject_inconsistent_counts():
    with pytest.raises(StatementError, match="inconsistent"):
        parse_payment_models(bank_models(1))
