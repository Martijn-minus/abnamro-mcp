import asyncio
import json
import stat
import subprocess
from datetime import UTC, datetime
from importlib.resources import files
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx
import pytest
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import ElicitResult

from abnamro_mcp.credential_store import AppCodeCredentialStore, AppCodeProfileSelectionRequired
from abnamro_mcp.models import SoftTokenLoginPhase, SoftTokenLoginStatus, SoftTokenSnapshot
from abnamro_mcp.models.common import abn_iban_from_account_number
from abnamro_mcp.models.diagnostics import EndpointObservation, EndpointProbeReport
from abnamro_mcp.models.mutations import BankAmountSearch
from abnamro_mcp.models.soft_token import (
    AppCodeBalance,
    AppCodeCredentialAction,
    AppCodeProfile,
    SoftTokenCredentials,
    SoftTokenResult,
)
from abnamro_mcp.mutations import BankAmountSearchMismatch
from abnamro_mcp.server import create_server
from abnamro_mcp.soft_token import SoftTokenStore, fetch_interactively, save_app_code_snapshot
from abnamro_mcp.soft_token_login import SoftTokenLogin
from abnamro_mcp.statements import StatementError, StatementStore


def test_optional_fetch_uses_local_pipe_and_saves_searchable_snapshot(tmp_path, monkeypatch):
    helper = tmp_path / "helper"
    helper.touch(mode=0o700)
    bank_data = {
        "pages_read": 1,
        "has_more": True,
        "clear_cache_requested": False,
        "entries": [
            {
                "transaction_timestamp": "2026-01-05T12:00:00",
                "amount": "-12.34",
                "currency": "EUR",
                "counterparty": "Synthetic merchant",
                "description_lines": ["Synthetic invoice"],
                "mutation_code": "249",
            }
        ],
    }

    def run(args, *, input, stdout, stderr, timeout, check):
        assert args == [str(helper)]
        assert json.loads(input) == {
            "iban": "NL58ABNA0000000001",
            "card": 123,
            "pin": "01234",
            "pages": 1,
        }
        assert stdout == subprocess.PIPE and stderr == subprocess.DEVNULL
        assert timeout == 90 and not check
        return SimpleNamespace(returncode=0, stdout=json.dumps(bank_data).encode())

    monkeypatch.setattr("abnamro_mcp.soft_token.sys.stdin", SimpleNamespace(isatty=lambda: True))
    prompted = iter(["NL58 ABNA 0000 0000 01", "123", "01234"])
    monkeypatch.setattr("abnamro_mcp.soft_token.getpass", lambda _label: next(prompted))
    monkeypatch.setattr("abnamro_mcp.soft_token.subprocess.run", run)
    store = SoftTokenStore(tmp_path / "soft-token")
    receipt = fetch_interactively(store, helper, pages=1)
    assert receipt.entry_count == 1 and receipt.has_more
    stored = store.directory / f"{receipt.snapshot_id}.json"
    assert stat.S_IMODE(stored.stat().st_mode) == 0o600
    assert "01234" not in stored.read_text() and "NL58" not in stored.read_text()

    async def verify_tools():
        mcp = create_server(StatementStore(tmp_path / "statements"))
        _, listing = await mcp.call_tool("abnamro_list_soft_token_snapshots", {})
        assert listing["snapshots"][0]["snapshot_id"] == receipt.snapshot_id
        _, result = await mcp.call_tool(
            "abnamro_soft_token_transactions",
            {
                "snapshot_id": receipt.snapshot_id,
                "query": "INVOICE",
                "start_date": "2026-01-05",
                "direction": "outgoing",
                "amount": "12.340",
                "currency": "EUR",
                "mutation_codes": ["247", "249"],
            },
        )
        assert result["total_matches"] == 1
        assert result["entries"][0]["amount"] == "-12.34"
        assert result["entries"][0]["mutation_code"] == "249"
        assert result["filter_coverage"]["matching_rows_without_mutation_code"] == 0
        _, empty = await mcp.call_tool(
            "abnamro_soft_token_transactions",
            {
                "snapshot_id": receipt.snapshot_id,
                "direction": "incoming",
                "amount": "12.34",
            },
        )
        assert empty["total_matches"] == 0
        _, book_date = await mcp.call_tool(
            "abnamro_soft_token_transactions",
            {
                "snapshot_id": receipt.snapshot_id,
                "date_basis": "booking",
                "start_date": "2026-01-05",
                "end_date": "2026-01-05",
                "direction": "outgoing",
            },
        )
        assert book_date["total_matches"] == 0
        assert book_date["filter_coverage"]["matching_rows_without_date"] == 1

    asyncio.run(verify_tools())
    stored.write_text("unrelated data")
    with pytest.raises(StatementError, match="integrity check"):
        store.read(receipt.snapshot_id)


@pytest.mark.parametrize("probe_scope", [None, "extended"])
def test_one_use_browser_sign_in_keeps_credentials_out_of_mcp_and_snapshot(
    tmp_path, monkeypatch, probe_scope
):
    launched = []
    monkeypatch.setattr(
        "abnamro_mcp.soft_token_login.webbrowser.open", lambda url, **_: launched.append(url)
    )
    calls = []

    def fake_fetch(
        store,
        executable,
        pages,
        credentials,
        *,
        include_payment_models,
        endpoint_probe,
        bank_amount_search,
    ):
        assert executable is None
        assert not include_payment_models
        assert credentials.pin.get_secret_value() == "01234"
        assert credentials.card == 18
        assert endpoint_probe == probe_scope
        assert bank_amount_search is None
        calls.append(pages)
        report = (
            None
            if endpoint_probe is None
            else EndpointProbeReport(
                observed_at=datetime.now(UTC),
                extended=True,
                observations=[
                    EndpointObservation(
                        operation="GET /creditcardaccounts", http_status=302, outcome="redirect"
                    )
                ],
            )
        )
        monkeypatch.setattr("abnamro_mcp.soft_token.probe_app_code_session", lambda *a, **k: report)
        session = SimpleNamespace(
            read_transactions=lambda *a, **k: SoftTokenResult(
                pages_read=1, has_more=True, clear_cache_requested=False, entries=[]
            ),
            read_account_balance=lambda _iban: None,
        )
        return save_app_code_snapshot(
            store, session, credentials.iban, pages, endpoint_probe=endpoint_probe
        )

    monkeypatch.setattr("abnamro_mcp.soft_token_login.fetch_with_credentials", fake_fetch)

    async def verify():
        store = SoftTokenStore(tmp_path / "soft-token")
        login = SoftTokenLogin(store)
        try:
            opened = await login.start(2, endpoint_probe=probe_scope)
            assert opened.phase is SoftTokenLoginPhase.WAITING and opened.url == launched[0]
            parts = urlsplit(opened.url)
            assert parts.hostname == "127.0.0.1"
            origin = f"{parts.scheme}://{parts.netloc}"
            headers = {"Origin": origin, "X-ABN-AMRO-Soft-Token": "1"}
            data = {"iban": "NL58ABNA0000000001", "card": "018", "pin": "01234"}
            async with httpx.AsyncClient() as client:
                page = await client.get(opened.url)
                assert page.status_code == 200 and 'type="password"' in page.text
                assert page.headers["cache-control"] == "no-store"
                assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
                assert data["iban"] not in page.text and data["pin"] not in page.text
                assert f'data-endpoint-probe="{int(probe_scope is not None)}"' in page.text
                cross_site = await client.post(
                    opened.url, json=data, headers={**headers, "Origin": "https://example.test"}
                )
                assert cross_site.status_code == 403 and not calls
                invalid = await client.post(
                    opened.url, json={**data, "pin": "abcd"}, headers=headers
                )
                assert invalid.status_code == 400 and not calls
                valid = await client.post(opened.url, json=data, headers=headers)
                expected = {
                    "result": "saved",
                    "entry_count": 0,
                    "account_last_four": "0001",
                    "has_more": True,
                }
                if probe_scope is not None:
                    expected["endpoint_report_available"] = True
                assert valid.json() == expected
                again = await client.post(opened.url, json=data, headers=headers)
                assert again.status_code == 409 and calls == [2]
            status = login.status()
            assert status.phase is SoftTokenLoginPhase.SAVED and status.receipt is not None
            assert store.list()[0] == status.receipt
            mcp = create_server(StatementStore(tmp_path / "statements"))
            _, report = await mcp.call_tool(
                "abnamro_soft_token_endpoint_report", {"snapshot_id": status.receipt.snapshot_id}
            )
            assert report["source"]["endpoint_report_available"] is (probe_scope is not None)
            if probe_scope is None:
                assert report["report"] is None
            else:
                assert report["report"]["observations"][0]["http_status"] == 302
            public_status = status.model_dump_json()
            private_snapshot = (store.directory / f"{status.receipt.snapshot_id}.json").read_text()
            assert json.loads(private_snapshot)["account_number"] == data["iban"][8:]
            assert data["iban"][8:] not in public_status
            for value in (public_status, private_snapshot):
                assert data["pin"] not in value and data["iban"] not in value
        finally:
            await login.close()

    asyncio.run(verify())


@pytest.mark.parametrize(
    "after_login",
    ["done", "fetch", "fetch_mismatch", "probe", "probe_only", "balance", "balance_unavailable"],
)
def test_app_code_choice_defers_import_until_after_sign_in(tmp_path, monkeypatch, after_login):
    events = []
    search = (
        BankAmountSearch.model_validate({"amount": "12.34", "direction": "incoming"})
        if after_login in {"fetch", "fetch_mismatch"}
        else None
    )

    class BankSession:
        def sign_in(self, credentials):
            events.append("sign-in")

        def read_account_balance(self, iban):
            assert iban == "NL58ABNA0000000001"
            events.append("balance")
            if after_login == "balance_unavailable":
                return None
            return AppCodeBalance(observed_at=datetime.now(UTC), currency="EUR", balance="12.34")

    def save_snapshot(store, session, iban, pages, **_options):
        assert isinstance(session, BankSession)
        assert _options["bank_amount_search"] == search
        events.append("import")
        if after_login == "fetch_mismatch":
            raise BankAmountSearchMismatch("Synthetic amount mismatch.")
        return store.save(
            SoftTokenSnapshot(
                account_last_four=iban[-4:],
                fetched_at=datetime.now(UTC),
                pages_read=pages,
                has_more=False,
                clear_cache_requested=False,
                entries=[],
                bank_amount_search=search,
            )
        )

    def probe(session, _iban, *, extended):
        assert isinstance(session, BankSession) and extended
        events.append("probe")
        return EndpointProbeReport(
            observed_at=datetime.now(UTC),
            extended=True,
            observations=[
                EndpointObservation(
                    operation="GET /session", http_status=200, outcome="expected_json"
                )
            ],
        )

    monkeypatch.setattr("abnamro_mcp.soft_token_login.AppCodeSession", BankSession)
    monkeypatch.setattr("abnamro_mcp.soft_token_login.save_app_code_snapshot", save_snapshot)
    monkeypatch.setattr("abnamro_mcp.soft_token_login.probe_app_code_session", probe)
    monkeypatch.setattr(
        "abnamro_mcp.soft_token_login.webbrowser.open", lambda *_args, **_kwargs: True
    )

    async def verify():
        store = SoftTokenStore(tmp_path / "soft-token")
        login = SoftTokenLogin(store)
        try:
            probe_only = after_login == "probe_only"
            balance_only = after_login in {"balance", "balance_unavailable"}
            choose_after_login = not probe_only and not balance_only
            scope = "extended" if after_login in {"probe", "probe_only"} else None
            opened = await login.start(
                choose_after_login=choose_after_login,
                endpoint_probe=scope,
                probe_only=probe_only,
                balance_only=balance_only,
                bank_amount_search=search,
            )
            url = opened.url
            headers = {"Origin": f"http://{urlsplit(url).netloc}", "X-ABN-AMRO-Soft-Token": "1"}
            async with httpx.AsyncClient() as client:
                page = await client.get(url)
                assert f'data-choose-after-login="{int(choose_after_login)}"' in page.text
                assert f'data-probe-only="{int(probe_only)}"' in page.text
                assert f'data-balance-only="{int(balance_only)}"' in page.text
                if search is not None:
                    assert 'data-bank-amount="12.34"' in page.text
                    assert 'data-bank-direction="incoming"' in page.text
                assert (
                    await client.post(url, json={"after_login": "fetch"}, headers=headers)
                ).status_code == 409
                result = await client.post(
                    url,
                    json={"iban": "NL58ABNA0000000001", "card": "018", "pin": "01234"},
                    headers=headers,
                )
                if probe_only:
                    assert result.json()["result"] == "probed" and not store.list()
                    assert login.status().phase is SoftTokenLoginPhase.PROBED
                    assert login.status().receipt is None
                    assert login.status().endpoint_report.observations[0].http_status == 200
                    assert events == ["sign-in", "probe"]
                    return
                if balance_only:
                    state = login.status()
                    assert not store.list() and state.receipt is None
                    assert state.endpoint_report is None and events == ["sign-in", "balance"]
                    if after_login == "balance":
                        assert result.json()["result"] == "balance_read"
                        assert state.phase is SoftTokenLoginPhase.BALANCE_READ
                        assert state.live_balance.account_last_four == "0001"
                        assert str(state.live_balance.balance) == "12.34"
                        assert state.live_balance.spending_balance is None
                    else:
                        assert result.status_code == 409
                        assert state.phase is SoftTokenLoginPhase.FAILED
                        assert (
                            state.live_balance is None and state.error_code == "balance_unavailable"
                        )
                    return
                assert result.json()["result"] == "authenticated"
                assert login.status().phase is SoftTokenLoginPhase.AUTHENTICATED
                assert not store.list() and events == ["sign-in"]
                if scope is None:
                    refused = await client.post(url, json={"after_login": "probe"}, headers=headers)
                    assert refused.status_code == 400
                    assert login.status().phase is SoftTokenLoginPhase.AUTHENTICATED
                action = "fetch" if after_login == "fetch_mismatch" else after_login
                result = await client.post(url, json={"after_login": action}, headers=headers)
                if after_login == "fetch":
                    assert result.json()["result"] == "saved" and len(store.list()) == 1
                    assert store.list()[0].bank_amount_search == search
                    assert events == ["sign-in", "import"]
                elif after_login == "fetch_mismatch":
                    assert result.status_code == 409 and not store.list()
                    assert result.json()["result"] == "bank_amount_search_mismatch"
                    assert login.status().phase is SoftTokenLoginPhase.FAILED
                    assert login.status().error_code == "bank_amount_search_mismatch"
                elif after_login == "probe":
                    assert result.json()["result"] == "probed" and not store.list()
                    assert login.status().phase is SoftTokenLoginPhase.PROBED
                    assert login.status().receipt is None
                    assert login.status().endpoint_report.observations[0].http_status == 200
                    assert events == ["sign-in", "probe"]
                else:
                    assert result.json()["result"] == "finished" and not store.list()
                    assert login.status().phase is SoftTokenLoginPhase.CLOSED
                    assert events == ["sign-in"]
        finally:
            await login.close()

    asyncio.run(verify())


def test_keychain_requires_local_consent_to_save_and_reuse(tmp_path, monkeypatch):
    monkeypatch.setattr("abnamro_mcp.soft_token_login.keychain_available", lambda: True)
    monkeypatch.setattr(
        "abnamro_mcp.soft_token_login.webbrowser.open", lambda *_args, **_kwargs: True
    )
    events = []
    stored = None
    profile = AppCodeProfile(profile_id="default", account_last_four="0001", card_last_two="18")

    class Keychain:
        def save(self, credentials):
            nonlocal stored
            events.append("save")
            stored = credentials
            return profile

        def read(self, profile_id):
            events.append("read")
            assert profile_id is None
            return (profile, stored) if stored is not None else None

        def delete(self, profile_id):
            nonlocal stored
            assert profile_id is None
            events.append("delete")
            existed = stored is not None
            stored = None
            return profile.profile_id if existed else None

    def fetch(
        store,
        _helper,
        pages,
        credentials,
        *,
        include_payment_models,
        endpoint_probe,
        bank_amount_search,
    ):
        assert bank_amount_search is None
        events.append("fetch")
        assert not include_payment_models
        assert endpoint_probe is None
        assert credentials.pin.get_secret_value() == "01234"
        return store.save(
            SoftTokenSnapshot(
                account_last_four="0001",
                fetched_at=datetime.now(UTC),
                pages_read=pages,
                has_more=False,
                clear_cache_requested=False,
                entries=[],
            )
        )

    monkeypatch.setattr("abnamro_mcp.soft_token_login.AppCodeCredentialStore", Keychain)
    monkeypatch.setattr("abnamro_mcp.soft_token_login.fetch_with_credentials", fetch)

    async def verify():
        login = SoftTokenLogin(SoftTokenStore(tmp_path / "soft-token"))
        credentials = {"iban": "NL58ABNA0000000001", "card": "018", "pin": "01234"}

        async def open_form(client, action):
            opened = await login.start(action=action)
            url = opened.url
            headers = {"Origin": f"http://{urlsplit(url).netloc}", "X-ABN-AMRO-Soft-Token": "1"}
            return url, headers, (await client.get(url)).text

        try:
            async with httpx.AsyncClient() as client:
                url, headers, html = await open_form(client, AppCodeCredentialAction.ONCE)
                assert 'data-can-save="0" data-can-use-saved="0"' in html
                blocked = await client.post(
                    url, json={**credentials, "remember": True}, headers=headers
                )
                assert blocked.status_code == 403 and not events
                result = await client.post(url, json=credentials, headers=headers)
                assert result.status_code == 200 and events == ["fetch"] and stored is None

                url, headers, html = await open_form(client, AppCodeCredentialAction.REMEMBER)
                assert 'data-can-save="1" data-can-use-saved="0"' in html
                assert '<input id="remember" type="checkbox">' in html
                result = await client.post(
                    url, json={**credentials, "remember": True}, headers=headers
                )
                assert result.json()["keychain_save"] == "saved"
                assert events == ["fetch", "fetch", "save"]
                assert stored.iban == credentials["iban"] and stored.card == 18
                assert credentials["pin"] not in login.status().model_dump_json()

                url, headers, html = await open_form(client, AppCodeCredentialAction.USE_SAVED)
                assert 'data-can-save="0" data-can-use-saved="1"' in html
                assert events == ["fetch", "fetch", "save"]
                invalid = await client.post(url, json={"use_saved": 1}, headers=headers)
                assert invalid.status_code == 400
                result = await client.post(url, json={"use_saved": True}, headers=headers)
                assert result.status_code == 200 and events == [
                    "fetch",
                    "fetch",
                    "save",
                    "read",
                    "fetch",
                ]
                assert credentials["iban"] not in result.text

                receipts_before = login._store.list()
                url, headers, html = await open_form(client, AppCodeCredentialAction.ONCE)
                assert 'data-has-keychain="1"' in html
                not_confirmed = await client.post(
                    url, json={"forget_saved": False}, headers=headers
                )
                wrong_origin = await client.post(
                    url,
                    json={"forget_saved": True},
                    headers={**headers, "Origin": "https://example.test"},
                )
                assert not_confirmed.status_code == 400 and wrong_origin.status_code == 403
                assert "delete" not in events
                removed = await client.post(url, json={"forget_saved": True}, headers=headers)
                assert removed.json() == {"result": "forgotten", "profile_id": "default"}
                assert stored is None
                assert login.status().phase is SoftTokenLoginPhase.WAITING
                assert login._store.list() == receipts_before
                again = await client.post(url, json={"forget_saved": True}, headers=headers)
                assert again.json() == {"result": "already_absent", "profile_id": None}
        finally:
            await login.close()

    asyncio.run(verify())


def test_preferred_app_code_reuses_consent_and_enforces_selected_permissions(tmp_path, monkeypatch):
    playwright = pytest.importorskip("playwright.async_api")
    credentials = SoftTokenCredentials(iban="NL58ABNA0000000001", card=18, pin="01234")
    events = []
    primary = AppCodeProfile(profile_id="default", account_last_four="0001", card_last_two="18")
    other = AppCodeProfile(profile_id="b" * 32, account_last_four="1234", card_last_two="03")

    class Keychain:
        def read(self, profile_id):
            if profile_id is None:
                raise AppCodeProfileSelectionRequired([other, primary])
            assert profile_id == primary.profile_id
            events.append("keychain")
            return primary, credentials

    class BankSession:
        def sign_in(self, selected):
            assert selected == credentials
            events.append("sign-in")

    def probe(session, _iban, *, extended):
        assert isinstance(session, BankSession) and not extended
        events.append("probe")
        return EndpointProbeReport(observed_at=datetime.now(UTC), extended=False, observations=[])

    monkeypatch.setattr("abnamro_mcp.soft_token_login.keychain_available", lambda: True)
    monkeypatch.setattr("abnamro_mcp.soft_token_login.AppCodeCredentialStore", Keychain)
    monkeypatch.setattr("abnamro_mcp.soft_token_login.AppCodeSession", BankSession)
    monkeypatch.setattr("abnamro_mcp.soft_token_login.probe_app_code_session", probe)
    monkeypatch.setattr("abnamro_mcp.soft_token_login.webbrowser.open", lambda *_a, **_kw: True)

    async def verify():
        snapshots = SoftTokenStore(tmp_path / "soft-token")
        first = SoftTokenLogin(snapshots)
        next_login = SoftTokenLogin(snapshots)
        try:
            async with playwright.async_playwright() as runtime:
                try:
                    browser = await runtime.chromium.launch(channel="chrome", headless=True)
                except playwright.Error as error:
                    if "not found" in str(error) or "doesn't exist" in str(error):
                        pytest.skip("Google Chrome is not installed")
                    raise
                async with browser, httpx.AsyncClient() as client:
                    page = await browser.new_page()
                    opened = await first.start(choose_after_login=True, use_preferred=True)
                    await page.goto(opened.url)
                    await page.get_by_role(
                        "button", name="Bevestig en gebruik bewaarde gegevens"
                    ).click()
                    await page.get_by_text(
                        "Er zijn meerdere bewaarde profielen.", exact=False
                    ).wait_for()
                    assert not events
                    await page.get_by_label("Bewaard app-codeprofiel").select_option(
                        primary.profile_id
                    )
                    await page.get_by_role(
                        "checkbox",
                        name="Gebruik mijn bewaarde app-code voortaan standaard bij Inloggen.",
                    ).check()
                    await page.get_by_role(
                        "checkbox", name="Technische controles uitvoeren.", exact=False
                    ).check()
                    assert not events
                    await page.get_by_role(
                        "button", name="Bevestig en gebruik bewaarde gegevens"
                    ).click()
                    await page.get_by_text(
                        "Je standaardaanmelding en rechten zijn opgeslagen.", exact=False
                    ).wait_for()
                    assert first.status().preferences.enabled
                    assert first.status().preferences.probe_endpoints
                    assert first.status().preferences.profile_id == primary.profile_id
                    await page.get_by_role("button", name="Verder zonder import").click()

                    opened = await next_login.start(choose_after_login=True, use_preferred=True)
                    headers = {
                        "Origin": f"http://{urlsplit(opened.url).netloc}",
                        "X-ABN-AMRO-Soft-Token": "1",
                    }
                    wrong_profile = await client.post(
                        opened.url,
                        json={"use_saved": True, "profile_id": other.profile_id},
                        headers=headers,
                    )
                    assert wrong_profile.status_code == 403
                    assert events == ["keychain", "sign-in"]
                    await page.goto(opened.url)
                    await page.get_by_role(
                        "button", name="Alleen bankroutes controleren"
                    ).wait_for()
                    assert next_login.status().phase is SoftTokenLoginPhase.AUTHENTICATED
                    assert not await page.get_by_role(
                        "button", name="Mutaties ophalen"
                    ).is_visible()
                    denied = await client.post(
                        opened.url, json={"after_login": "fetch"}, headers=headers
                    )
                    assert denied.status_code == 403
                    denied_list = await client.post(
                        opened.url, json={"after_login": "accounts"}, headers=headers
                    )
                    assert denied_list.status_code == 403
                    assert next_login.status().phase is SoftTokenLoginPhase.AUTHENTICATED
                    await page.get_by_role("button", name="Alleen bankroutes controleren").click()
                    await page.get_by_text("Routerapport klaar.", exact=False).wait_for()
                    assert next_login.status().phase is SoftTokenLoginPhase.PROBED
                    assert events == ["keychain", "sign-in", "keychain", "sign-in", "probe"]
                    assert not snapshots.list()

                    manage = await next_login.start(choose_after_login=True)
                    await page.goto(manage.url)
                    await page.get_by_role(
                        "checkbox",
                        name="Gebruik mijn bewaarde app-code voortaan standaard bij Inloggen.",
                    ).uncheck()
                    await page.get_by_text(
                        "App-code als standaardaanmelding is uitgeschakeld."
                    ).wait_for()
                    assert not first.status().preferences.enabled
                    assert events == ["keychain", "sign-in", "keychain", "sign-in", "probe"]
        finally:
            await first.close()
            await next_login.close()

    asyncio.run(verify())


def test_app_code_import_uses_an_account_selected_in_the_signed_in_profile(tmp_path, monkeypatch):
    playwright = pytest.importorskip("playwright.async_api")
    sign_in_iban = abn_iban_from_account_number("0000000001")
    savings_iban = abn_iban_from_account_number("0000005555")
    events = []

    class BankSession:
        def sign_in(self, credentials):
            assert credentials.iban == sign_in_iban
            events.append("sign-in")

        def transaction_accounts(self):
            events.append("accounts")
            return {sign_in_iban: "payment", savings_iban: "savings"}

    def save_snapshot(store, active, iban, pages, **_options):
        assert isinstance(active, BankSession) and iban == savings_iban
        events.append("import")
        if events.count("import") == 1:
            raise StatementError("Synthetic account fetch failed.")
        return store.save(
            SoftTokenSnapshot(
                account_last_four=iban[-4:],
                fetched_at=datetime.now(UTC),
                pages_read=pages,
                has_more=False,
                clear_cache_requested=False,
                entries=[],
            )
        )

    monkeypatch.setattr("abnamro_mcp.soft_token_login.AppCodeSession", BankSession)
    monkeypatch.setattr("abnamro_mcp.soft_token_login.save_app_code_snapshot", save_snapshot)
    monkeypatch.setattr("abnamro_mcp.soft_token_login.keychain_available", lambda: False)
    monkeypatch.setattr("abnamro_mcp.soft_token_login.webbrowser.open", lambda *_a, **_kw: True)

    async def verify():
        store = SoftTokenStore(tmp_path / "soft-token")
        login = SoftTokenLogin(store)
        try:
            async with playwright.async_playwright() as runtime:
                try:
                    browser = await runtime.chromium.launch(channel="chrome", headless=True)
                except playwright.Error as error:
                    if "not found" in str(error) or "doesn't exist" in str(error):
                        pytest.skip("Google Chrome is not installed")
                    raise
                async with browser, httpx.AsyncClient() as client:
                    opened = await login.start(choose_after_login=True)
                    headers = {
                        "Origin": f"http://{urlsplit(opened.url).netloc}",
                        "X-ABN-AMRO-Soft-Token": "1",
                    }
                    denied = await client.post(
                        opened.url, json={"after_login": "accounts"}, headers=headers
                    )
                    assert denied.status_code == 409 and not events
                    page = await browser.new_page()
                    await page.goto(opened.url)
                    await page.get_by_label("ABN AMRO IBAN").fill(sign_in_iban)
                    await page.get_by_label("Pasnummer", exact=True).fill("018")
                    await page.get_by_label("Vijfcijferige ABN AMRO-app-code").fill("01234")
                    await page.get_by_role("button", name="Inloggen", exact=True).click()
                    await page.get_by_text("Import voor rekening ••••0001.").wait_for()
                    assert events == ["sign-in"] and not store.list()

                    async with page.expect_response(
                        lambda response: (
                            response.request.post_data_json == {"after_login": "accounts"}
                        )
                    ) as response_info:
                        await page.get_by_role("button", name="Andere rekening kiezen").click()
                    listed = await (await response_info.value).text()
                    assert sign_in_iban not in listed and savings_iban not in listed
                    select = page.get_by_label("Rekening voor deze import")
                    await select.select_option(label="Spaarrekening ••••5555")
                    await page.get_by_text("Import voor rekening ••••5555.").wait_for()
                    denied = await client.post(
                        opened.url,
                        json={"after_login": "fetch", "account_id": "f" * 32},
                        headers=headers,
                    )
                    assert denied.status_code == 400
                    assert events == ["sign-in", "accounts"] and not store.list()

                    await page.get_by_role("button", name="Mutaties ophalen").click()
                    await page.get_by_text(
                        "De mutaties van de gekozen rekening konden niet worden opgehaald.",
                        exact=False,
                    ).wait_for()
                    assert login.status().phase is SoftTokenLoginPhase.AUTHENTICATED
                    assert not store.list()
                    await page.get_by_role("button", name="Mutaties ophalen").click()
                    await page.get_by_text(
                        "mutaties voor rekening ••••5555 lokaal opgeslagen.", exact=False
                    ).wait_for()
                    assert [receipt.account_last_four for receipt in store.list()] == ["5555"]
                    assert events == ["sign-in", "accounts", "import", "import"]
        finally:
            await login.close()

    asyncio.run(verify())


def test_keychain_adds_profiles_and_preserves_a_legacy_default(tmp_path, monkeypatch):
    original = SoftTokenCredentials(iban="NL58ABNA0000000001", card=18, pin="01234")
    additional = SoftTokenCredentials(
        iban=abn_iban_from_account_number("0000005678"), card=3, pin="56789"
    )
    saved_data = json.dumps({"iban": original.iban, "card": original.card, "pin": "01234"})

    class Keychain:
        def get_password(self, *_args):
            return saved_data

        def set_password(self, _service, _entry, secret):
            nonlocal saved_data
            saved_data = secret

        def delete_password(self, *_args):
            nonlocal saved_data
            saved_data = None

    monkeypatch.setattr("abnamro_mcp.credential_store._LOCK_PATH", tmp_path / "lock" / "profiles")
    vault = AppCodeCredentialStore.__new__(AppCodeCredentialStore)
    vault._keychain = Keychain()
    legacy, saved_credentials = vault.read()
    assert legacy.profile_id == "default" and saved_credentials == original
    legacy_data = saved_data
    assert vault.list_profiles() == [legacy] and saved_data == legacy_data

    new = vault.save(additional)
    assert new.profile_id != legacy.profile_id and new.account_last_four == "5678"
    assert vault.read(legacy.profile_id) == (legacy, original)
    with pytest.raises(AppCodeProfileSelectionRequired) as required:
        vault.read()
    assert {profile.profile_id for profile in required.value.profiles} == {
        legacy.profile_id,
        new.profile_id,
    }
    assert all(
        original.iban not in profile.model_dump_json() for profile in required.value.profiles
    )
    replacement = additional.model_copy(update={"pin": original.pin})
    assert vault.save(replacement).profile_id == new.profile_id
    assert vault.read(new.profile_id) == (new, replacement)
    with pytest.raises(AppCodeProfileSelectionRequired):
        vault.delete()
    assert vault.delete(new.profile_id) == new.profile_id
    assert vault.read() == (legacy, original)
    assert vault.delete(legacy.profile_id) == legacy.profile_id and saved_data is None


def test_forget_button_requires_a_separate_confirmation():
    playwright = pytest.importorskip("playwright.async_api")

    async def verify():
        async with playwright.async_playwright() as runtime:
            try:
                browser = await runtime.chromium.launch(channel="chrome", headless=True)
            except playwright.Error as error:
                if "not found" in str(error) or "doesn't exist" in str(error):
                    pytest.skip("Google Chrome is not installed")
                raise
            async with browser:
                page = await browser.new_page()
                actions = []
                html = files("abnamro_mcp").joinpath("soft_token_login.html").read_text()
                html = html.replace('<html lang="nl">', '<html lang="nl" data-has-keychain="1">', 1)

                async def respond(route):
                    if route.request.method == "POST":
                        actions.append(route.request.post_data_json)
                        await route.fulfill(json={"result": "forgotten"})
                    else:
                        await route.fulfill(body=html, content_type="text/html")

                await page.route("http://127.0.0.1:38766/**", respond)
                await page.goto("http://127.0.0.1:38766/app-code")
                forget = page.get_by_role("button", name="Vergeet bewaarde gegevens")
                await forget.click()
                assert actions == []
                await page.get_by_role("button", name="Annuleren").click()
                assert actions == []
                await forget.click()
                await page.get_by_role("button", name="Verwijder uit Sleutelhanger").click()
                await page.get_by_text(
                    "De bewaarde gegevens zijn verwijderd uit Sleutelhanger."
                ).wait_for()
                assert actions == [{"forget_saved": True}]

    asyncio.run(verify())


@pytest.mark.parametrize("conflicting", [False, True])
def test_snapshot_balance_keeps_the_captured_booking_separate(tmp_path, conflicting):
    entries = [
        {
            "transaction_timestamp": "2026-01-05T10:00:00",
            "booking_date": "2026-01-05",
            "amount": "-12.34",
            "currency": "EUR",
            "counterparty": "Synthetic payee",
            "description_lines": [],
            "balance_after_mutation": "87.66",
        }
    ]
    entries.append(
        {
            **entries[0],
            "transaction_timestamp": "2026-01-06T10:00:00",
            "booking_date": "2026-01-06",
            "payment_status": "PENDING",
            "balance_after_mutation": "75.32",
        }
    )
    if conflicting:
        entries.append({**entries[0], "balance_after_mutation": "76.00"})
    archive = StatementStore(tmp_path / "statements")
    store = SoftTokenStore(tmp_path / "soft-token")
    saved = store.save(
        SoftTokenSnapshot.model_validate(
            {
                "account_last_four": "1234",
                "fetched_at": "2026-01-06T11:00:00Z",
                "pages_read": 1,
                "has_more": True,
                "clear_cache_requested": False,
                "bank_amount_search": {"amount": "12.34", "direction": "outgoing"},
                "entries": entries,
            }
        )
    )
    server = create_server(archive)
    _, result = asyncio.run(
        server.call_tool("abnamro_soft_token_balance", {"snapshot_id": saved.snapshot_id})
    )
    assert result["account_balance"] is None
    assert result["source"]["bank_amount_search"] == {"amount": "12.34", "direction": "outgoing"}
    if conflicting:
        assert result["latest_mutation_balance"] is None
        assert result["mutation_balance_status"] == "conflicting"
    else:
        assert result["mutation_balance_status"] == "available"
        assert result["latest_mutation_balance"] == {
            "balance": "87.66",
            "currency": None,
            "booking_date": "2026-01-05",
            "transaction_timestamp": "2026-01-05T10:00:00",
        }


def test_mcp_asks_for_storage_choice_without_eliciting_credentials(tmp_path, monkeypatch):
    monkeypatch.setattr("abnamro_mcp.tools.app_code.keychain_available", lambda: True)
    calls = []

    async def start(
        _self,
        pages,
        action,
        *,
        include_payment_models,
        endpoint_probe,
        choose_after_login,
        probe_only,
        use_preferred,
        bank_amount_search,
        balance_only,
    ):
        assert (
            not choose_after_login
            and not probe_only
            and not use_preferred
            and not balance_only
            and bank_amount_search is None
        )
        calls.append((pages, action, include_payment_models, endpoint_probe))
        return SoftTokenLoginStatus(phase=SoftTokenLoginPhase.WAITING)

    monkeypatch.setattr(SoftTokenLogin, "start", start)

    async def elicit(_context, request):
        assert "Sleutelhanger" in request.message
        schema = request.requestedSchema
        assert set(schema["properties"]) == {"action"}
        assert set(schema["properties"]["action"]["enum"]) == {"once", "remember", "use_saved"}
        return ElicitResult(action="accept", content={"action": "remember"})

    async def verify():
        server = create_server(StatementStore(tmp_path / "statements"))
        async with create_connected_server_and_client_session(
            server, elicitation_callback=elicit
        ) as client:
            result = await client.call_tool(
                "abnamro_open_soft_token_login",
                {"pages": 2, "include_payment_models": True, "endpoint_probe": "extended"},
            )
            assert not result.isError
            assert calls == [(2, AppCodeCredentialAction.REMEMBER, True, "extended")]

    asyncio.run(verify())
