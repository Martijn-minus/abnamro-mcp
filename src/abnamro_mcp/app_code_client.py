"""Retrieve ABN AMRO transactions through a short-lived native app-code session."""

import json
import re
from datetime import UTC, datetime
from http.cookiejar import CookieJar
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import (
    HTTPCookieProcessor,
    HTTPRedirectHandler,
    ProxyHandler,
    Request,
    build_opener,
)

from .app_code_challenge import ChallengeResponse, make_response
from .bank_contracts import find_account_balance, find_transaction_accounts
from .models.common import AccountKind
from .models.mutations import BankAmountSearch
from .models.payments import PaymentModelsPage
from .models.soft_token import AppCodeBalance, SoftTokenCredentials, SoftTokenResult
from .mutations import MutationPages
from .origins import bank_host
from .payment_models import PAYMENT_MODELS_PATH, parse_payment_models
from .statements import MAX_FILE_BYTES, StatementError

_BANK = "https://www.abnamro.nl"
_START = "/portalserver/mijn-abnamro/mijn-overzicht/overzicht/index.html"
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


class _BankRedirects(HTTPRedirectHandler):
    def __init__(self, *, follow: bool = True) -> None:
        self._follow = follow

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not self._follow:
            return None
        if bank_host(newurl) not in {"www.abnamro.nl", "abnamro.nl"} or req.get_method() != "GET":
            raise StatementError("ABN AMRO returned an unexpected app-code redirect.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class AppCodeSession:
    def __init__(self) -> None:
        cookies = CookieJar()
        self._opener = build_opener(
            ProxyHandler({}), HTTPCookieProcessor(cookies), _BankRedirects()
        )
        self._probe_opener = build_opener(
            ProxyHandler({}), HTTPCookieProcessor(cookies), _BankRedirects(follow=False)
        )

    def _request(
        self,
        path: str,
        *,
        parameters: dict[str, str | int] | None = None,
        payload: dict[str, str | int] | None = None,
        version: str | None = None,
        read: bool = True,
    ) -> bytes:
        return self._exchange(
            path,
            parameters=parameters,
            payload=payload,
            version=version,
            read=read,
        )[1]

    def _exchange(
        self,
        path: str,
        *,
        parameters: dict[str, str | int] | None,
        version: str | None,
        payload: dict[str, str | int] | None = None,
        read: bool = True,
        follow_redirects: bool = True,
    ) -> tuple[int, bytes]:
        url = _BANK + path + ("?" + urlencode(parameters) if parameters else "")
        headers = {"User-Agent": _USER_AGENT, "Accept": "application/json"}
        if version is not None:
            headers["x-aab-serviceversion"] = version
        if payload is not None:
            headers["Content-Type"] = "application/json"
        if url.startswith("blob:") or bank_host(url) != "www.abnamro.nl":
            raise StatementError("ABN AMRO returned an unexpected app-code destination.")
        request = Request(
            url,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers=headers,
            method="PUT" if payload is not None else "GET",
        )
        opener = self._opener if follow_redirects else self._probe_opener
        with opener.open(request, timeout=12) as response:
            status = response.status
            body = response.read(MAX_FILE_BYTES + 1) if read else b""
        if len(body) > MAX_FILE_BYTES:
            raise StatementError("An ABN AMRO app-code response exceeded the local size limit.")
        return status, body

    def sign_in(self, credentials: SoftTokenCredentials) -> None:
        params = {
            "accessToolUsage": "SOFTTOKEN",
            "accountNumber": int(credentials.iban[8:]),
            "appId": "SIMPLE_BANKING",
            "cardNumber": credentials.card,
        }
        try:
            self._request(_START, read=False)
            data = self._request("/session/loginchallenge", parameters=params)
            challenge = ChallengeResponse.model_validate_json(data).login
            response = make_response(challenge, credentials)
            self._request(
                "/session/loginresponse",
                payload={
                    **params,
                    "response": response,
                    "challengeHandle": challenge.handle,
                    "challengeDeviceDetails": challenge.details,
                },
                version="v3",
                read=False,
            )
        except StatementError:
            raise
        except (URLError, OSError, ValueError):
            raise StatementError(
                "App-code sign-in failed. Check your details before trying again."
            ) from None

    def read_transactions(
        self, iban: str, pages: int, *, bank_amount_search: BankAmountSearch | None = None
    ) -> SoftTokenResult:
        if not 1 <= pages <= 10 or not re.fullmatch(r"NL[0-9]{2}ABNA[0-9]{10}", iban):
            raise StatementError("Choose a verified ABN AMRO account and one to ten pages.")
        result = MutationPages(iban, bank_amount_search=bank_amount_search)
        try:
            for _ in range(pages):
                raw = self._request(
                    f"/mutations/{iban}",
                    parameters=result.request_parameters(include_actions="EXTENDED"),
                    version="v3",
                )
                result.add(raw)
                if result.cursor is None:
                    break
        except StatementError:
            raise
        except (URLError, OSError, ValueError):
            raise StatementError("ABN AMRO did not return usable app-code transactions.") from None
        return result.result()

    def read_account_balance(self, iban: str) -> AppCodeBalance | None:
        try:
            balance = find_account_balance(self._request("/contracts", version="v2"), iban)
        except (URLError, OSError, StatementError):
            return None
        return AppCodeBalance(
            observed_at=datetime.now(UTC),
            currency=balance.currency,
            balance=balance.amount,
            spending_balance=balance.spending_balance,
            reservations=balance.reservations,
        )

    def transaction_accounts(self) -> dict[str, AccountKind | None]:
        try:
            return find_transaction_accounts(self._request("/contracts", version="v2"))
        except (URLError, OSError):
            raise StatementError("ABN AMRO could not list the accounts for this sign-in.") from None

    def read_payment_models(self) -> PaymentModelsPage | None:
        try:
            return parse_payment_models(self._request(PAYMENT_MODELS_PATH))
        except (URLError, OSError, StatementError):
            return None
