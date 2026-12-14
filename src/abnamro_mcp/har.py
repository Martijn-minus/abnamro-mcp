"""Summarize public URL shapes from a Chrome HAR without retaining its contents."""

import json
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from .models.diagnostics import HarRoute
from .origins import bank_host
from .payment_status import FUTURE_PAYMENT_STATUSES
from .statements import StatementError, read_file

VISIBLE_HOSTS = {"abnamro.nl", "www.abnamro.nl", "api.abnamro.nl"}
PUBLIC_READ_PATHS = {"/paymentinstructions/single", "/paymentmodels"}
PATH_WORDS = {
    "nl",
    "en",
    "api",
    "v1",
    "v2",
    "my-abnamro",
    "payments",
    "payment",
    "accounts",
    "account",
    "transactions",
    "transaction",
    "activities",
    "balances",
    "balance",
    "overviews",
    "download",
    "download-overviews",
    "statements",
    "statement",
    "documents",
    "direct-debit",
    "direct-debits",
    "directdebit",
    "directdebits",
    "standing-orders",
    "statement-of-account",
    "financial-summary",
    "statement-of-fees",
}
AUTH_PATH_WORDS = {
    "auth",
    "authorize",
    "authentication",
    "login",
    "oauth",
    "oauth2",
    "token",
    "sso",
    "logon",
    "sign-in",
    "signin",
    "session",
}
METHODS = {"GET", "POST", "HEAD", "OPTIONS", "PUT", "PATCH", "DELETE"}
MIME_TYPES = {
    "application/json",
    "application/xml",
    "application/pdf",
    "application/zip",
    "application/octet-stream",
    "text/html",
    "text/plain",
    "text/xml",
}


RouteSignature = tuple[str, str, str, int, str, tuple[str, ...]]


def _payment_statuses(query: str) -> tuple[str, ...]:
    try:
        filters = parse_qs(query, keep_blank_values=True, max_num_fields=32).get("status", [])
    except ValueError:
        return ()
    if len(filters) != 1:
        return ()
    statuses = set(filters[0].split(","))
    return tuple(sorted(statuses)) if statuses <= FUTURE_PAYMENT_STATUSES else ()


def route_signature(
    url: str, method: str, status: int, mime_type: object = None
) -> RouteSignature | None:
    if method not in METHODS or type(status) is not int or not 100 <= status <= 599:
        return None
    host = bank_host(url)
    if host is None or any(part in AUTH_PATH_WORDS for part in host.split(".")):
        return None
    parsed = urlsplit(url.removeprefix("blob:"))
    components = [unquote(segment).lower() for segment in parsed.path.split("/") if segment]
    if any(segment in AUTH_PATH_WORDS for segment in components):
        return None
    route = "/" + "/".join(
        segment if segment in PATH_WORDS else "{segment}" for segment in components
    )
    statuses = ()
    if method == "GET" and host in VISIBLE_HOSTS and parsed.path in PUBLIC_READ_PATHS:
        route = parsed.path
        if route == "/paymentinstructions/single":
            statuses = _payment_statuses(parsed.query)
    normalized = mime_type.split(";", 1)[0].strip().lower() if isinstance(mime_type, str) else ""
    return (
        host if host in VISIBLE_HOSTS else "*.abnamro.nl",
        method,
        route,
        status,
        normalized if normalized in MIME_TYPES else "other",
        statuses,
    )


def summarize_har(path: Path) -> list[HarRoute]:
    try:
        entries = json.loads(read_file(path.expanduser()))["log"]["entries"]
    except (ValueError, KeyError, TypeError):
        raise StatementError("Choose a valid Chrome HAR file under 20 MiB.") from None
    if not isinstance(entries, list):
        raise StatementError("Choose a valid Chrome HAR file.")

    signatures = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        request, response = entry.get("request"), entry.get("response")
        if not isinstance(request, dict) or not isinstance(response, dict):
            continue
        url, method, status = request.get("url"), request.get("method"), response.get("status")
        if not isinstance(url, str) or not isinstance(method, str):
            continue
        content = response.get("content")
        mime_type = content.get("mimeType") if isinstance(content, dict) else None
        signature = route_signature(url, method, status, mime_type)
        if signature is not None:
            signatures.append(signature)
    return summarize_route_signatures(signatures)


def summarize_route_signatures(signatures: Iterable[RouteSignature]) -> list[HarRoute]:
    counts = Counter(signatures)
    return [
        HarRoute(
            host=host,
            method=method,
            route=route,
            status=status,
            mime_type=mime,
            observations=count,
            payment_statuses=statuses,
        )
        for (host, method, route, status, mime, statuses), count in sorted(counts.items())
    ]
