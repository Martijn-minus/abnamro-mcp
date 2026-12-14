import asyncio
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from urllib.error import URLError

import pytest
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from abnamro_mcp.app_code_client import AppCodeSession
from abnamro_mcp.live_transactions import read_live_transactions
from abnamro_mcp.models.common import abn_iban_from_account_number
from abnamro_mcp.models.soft_token import SoftTokenCredentials
from abnamro_mcp.mutations import MutationPages
from abnamro_mcp.soft_token import SoftTokenStore, fetch_with_credentials
from abnamro_mcp.statements import StatementError

_CREDENTIALS = SoftTokenCredentials(iban="NL58ABNA0000000001", card=18, pin="01234")


def _field(field_id, value):
    return bytes([field_id]) + len(value).to_bytes(2, "big") + value


def _bank_page(cursor, *, account_number=None):
    return json.dumps(
        {
            "mutationsList": {
                "clearCacheIndicator": False,
                "lastMutationKey": cursor,
                "mutations": [
                    {
                        "mutation": {
                            "accountNumber": account_number,
                            "transactionTimestamp": "20260102123045123",
                            "amount": -12.34,
                            "balanceAfterMutation": 76.50,
                            "counterAccountName": "Synthetic merchant",
                            "currencyIsoCode": "EUR",
                            "descriptionLines": ["Synthetic invoice"],
                            "bookDate": int(
                                datetime(2026, 1, 2, 23, tzinfo=UTC).timestamp() * 1000
                            ),
                            "paymentStatus": "DEFAULT",
                            "mutationCode": 247,
                        }
                    }
                ],
            }
        }
    ).encode()


def test_python_mutation_pages_match_the_shared_rust_fixture():
    fixture_path = Path(__file__).parent / "fixtures" / "mutation_pages.json"
    fixture = json.loads(fixture_path.read_text())
    pages = MutationPages(_CREDENTIALS.iban)
    for data, cursor in zip(fixture["pages"], fixture["cursors"], strict=True):
        pages.add(json.dumps(data).encode())
        assert pages.cursor == cursor
    result = pages.result()
    expected = fixture["normalized"]
    assert result.pages_read == expected["pages_read"]
    assert result.has_more == expected["has_more"]
    assert result.clear_cache_requested == expected["clear_cache_requested"]
    assert result.account_checked_rows == 2
    assert result.entries[0].balance_after_mutation == Decimal("123.45")
    assert result.entries[0].booking_date is not None
    for entry, expected_entry in zip(result.entries, expected["entries"], strict=True):
        common = entry.model_dump(mode="json", include=set(expected_entry))
        common["transaction_timestamp"] = entry.transaction_timestamp.isoformat(
            timespec="milliseconds"
        )
        assert common == expected_entry


def test_native_app_code_encrypts_challenge_and_saves_paginated_transactions(tmp_path, monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = key.public_key().public_numbers()
    challenge = b"".join(
        [
            _field(2, b"issued timestamp"),
            _field(3, b"issued nonce"),
            _field(4, public.n.to_bytes(256, "big")),
            _field(5, public.e.to_bytes(3, "big")),
            b"\x00\x00\x00",
        ]
    ).hex()
    calls = []
    signed_in_sessions = []
    probe_calls = []

    def request(_self, path, **options):
        calls.append(path)
        if path.endswith("/loginchallenge"):
            assert options["parameters"]["cardNumber"] == 18
            return json.dumps(
                {
                    "loginChallenge": {
                        "challenge": challenge,
                        "userId": "synthetic",
                        "challengeHandle": "test-handle",
                        "challengeDeviceDetails": "/schemes/ATT_5_55/CH_1",
                    }
                }
            ).encode()
        if path.endswith("/loginresponse"):
            payload = options["payload"]
            assert payload["challengeHandle"] == "test-handle" and options["version"] == "v3"
            cleartext = key.decrypt(bytes.fromhex(payload["response"]), padding.PKCS1v15())
            assert cleartext == b"".join(
                [
                    _field(1, b"1"),
                    _field(2, b"issued timestamp"),
                    _field(3, b"issued nonce"),
                    _field(8, b"synthetic"),
                    _field(9, b"01234"),
                    b"\x00\x00\x00",
                ]
            )
            signed_in_sessions.append(_self)
        if path.startswith("/mutations/"):
            params = options["parameters"]
            assert params["accountNumber"] == _CREDENTIALS.iban
            assert options["version"] == "v3"
            if params.get("lastMutationKey") == "next-page":
                return _bank_page(None, account_number=1)
            return _bank_page("next-page", account_number="nl58 abna 0000 0000 01")
        if path == "/contracts":
            assert options["version"] == "v2"
            return json.dumps(
                {
                    "contractList": [
                        {
                            "contract": {
                                "accountNumber": _CREDENTIALS.iban,
                                "balance": {"amount": 99.12, "currencyCode": "EUR"},
                            }
                        }
                    ]
                }
            ).encode()
        if path == "/paymentmodels":
            return json.dumps(
                {
                    "paymentModelList": {
                        "totalNumberOfElements": 1,
                        "paymentModels": [
                            {
                                "paymentModel": {
                                    "id": 5,
                                    "alias": "Synthetic contact",
                                    "accountNumber": "NL38ABNA0000001234",
                                }
                            }
                        ],
                    }
                }
            ).encode()
        return b""

    def exchange(session, path, *, parameters, version, follow_redirects):
        assert signed_in_sessions == [session] and not follow_redirects
        probe_calls.append(path)
        if path == "/creditcardaccounts":
            return 200, b'{"diagnostic": "synthetic private response"}'
        return 401, b""

    monkeypatch.setattr(AppCodeSession, "_request", request)
    monkeypatch.setattr(AppCodeSession, "_exchange", exchange)
    store = SoftTokenStore(tmp_path / "soft-token")
    receipt = fetch_with_credentials(
        store, None, 2, _CREDENTIALS, include_payment_models=True, endpoint_probe="extended"
    )
    assert receipt.pages_read == receipt.entry_count == 2 and not receipt.has_more
    assert receipt.account_checked_rows == 2
    _, snapshot = store.read(receipt.snapshot_id)
    first = snapshot.entries[0]
    assert first.amount == Decimal("-12.34")
    assert first.balance_after_mutation == Decimal("76.50")
    assert first.transaction_timestamp == datetime(2026, 1, 2, 12, 30, 45, 123000)
    assert first.booking_date == date(2026, 1, 3)
    assert first.payment_status == "DEFAULT" and first.mutation_code == "247"
    assert snapshot.account_balance is not None
    assert snapshot.account_balance.balance == Decimal("99.12")
    assert snapshot.payment_models_status == "available" and snapshot.payment_models is not None
    assert snapshot.payment_models.models[0].account_last_four == "1234"
    assert "NL38ABNA0000001234" not in snapshot.model_dump_json()
    assert _CREDENTIALS.iban not in snapshot.model_dump_json()
    assert receipt.endpoint_report_available and snapshot.endpoint_report is not None
    assert snapshot.endpoint_report.extended
    outcomes = {
        observation.operation: observation.outcome
        for observation in snapshot.endpoint_report.observations
    }
    assert outcomes["GET /paymentinstructions/single (future)"] == "http_error"
    assert {observation.outcome for observation in snapshot.endpoint_report.observations[-3:]} == {
        "skipped"
    }
    assert "synthetic private response" not in snapshot.endpoint_report.model_dump_json()
    assert "/creditcardaccounts" in probe_calls and "/paymentinstructiontypeoptions" in probe_calls
    assert [path.split("/")[2] for path in calls[1:3]] == ["loginchallenge", "loginresponse"]
    assert len(calls) == 7 and calls[-2:] == ["/contracts", "/paymentmodels"]


def test_native_and_chrome_reject_a_page_for_another_account(monkeypatch):
    other = "0000010001"

    def body(parameters):
        assert parameters["accountNumber"] == _CREDENTIALS.iban
        if parameters.get("lastMutationKey") == "next-page":
            return _bank_page(None, account_number=other)
        return _bank_page("next-page", account_number=_CREDENTIALS.iban)

    session = AppCodeSession()
    monkeypatch.setattr(session, "_request", lambda _path, *, parameters, **_: body(parameters))
    with pytest.raises(StatementError, match="did not match the requested account") as failure:
        session.read_transactions(_CREDENTIALS.iban, 2)
    assert other not in str(failure.value)

    disposed = []

    async def get(_url, *, params, **_):
        async def receive():
            return body(params)

        async def dispose():
            disposed.append(True)

        return SimpleNamespace(status=200, body=receive, dispose=dispose)

    page = SimpleNamespace(request=SimpleNamespace(get=get))
    with pytest.raises(StatementError, match="did not match the requested account") as failure:
        asyncio.run(read_live_transactions(page, _CREDENTIALS.iban[8:], 2))
    assert other not in str(failure.value) and len(disposed) == 2


def test_native_app_code_rejects_repeated_cursor_and_does_not_retry_login(monkeypatch):
    session = AppCodeSession()
    monkeypatch.setattr(session, "_request", lambda *_args, **_kwargs: _bank_page("repeated"))
    with pytest.raises(StatementError, match="repeated or returned an empty"):
        session.read_transactions(_CREDENTIALS.iban, 2)

    calls = []

    def fail(path, **_kwargs):
        calls.append(path)
        raise URLError("private network error")

    monkeypatch.setattr(session, "_request", fail)
    with pytest.raises(StatementError, match="sign-in failed") as failure:
        session.sign_in(_CREDENTIALS)
    assert "private network error" not in str(failure.value)
    assert len(calls) == 1


def test_native_app_code_lists_unique_active_transaction_accounts(monkeypatch):
    payment, savings, blocked, duplicate, investment = (
        abn_iban_from_account_number(f"{number:010d}") for number in range(1, 6)
    )

    def row(iban, **overrides):
        return {
            "contract": {
                "accountNumber": iban,
                "resourceType": "Account",
                "status": "ACTIVE",
                "product": {"accountType": "CURRENT_ACCOUNT"},
                **overrides,
            }
        }

    session = AppCodeSession()

    def request(path, *, version):
        assert path == "/contracts" and version == "v2"
        return json.dumps(
            {
                "contractList": [
                    row(payment),
                    row(
                        savings,
                        product={
                            "accountType": "CURRENT_ACCOUNT",
                            "productGroup": "SAVINGS_ACCOUNTS",
                        },
                    ),
                    row(blocked, isBlocked=True),
                    row(duplicate),
                    row(duplicate, status="EXPIRED"),
                    row(investment, product={"accountType": "INVESTMENT_ACCOUNT"}),
                    row("invalid"),
                ]
            }
        ).encode()

    monkeypatch.setattr(session, "_request", request)
    assert session.transaction_accounts() == {
        payment: "payment",
        savings: "savings",
    }
