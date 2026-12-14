from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from .payments import DirectDebitSection

EndpointProbeScope = Literal["core", "extended"]


class ServerInfo(BaseModel):
    server_version: str
    codex_plugin: bool


class HarRoute(BaseModel):
    host: str
    method: str
    route: str
    status: int
    mime_type: str
    observations: int
    payment_statuses: tuple[str, ...] = ()


class EndpointObservation(BaseModel):
    operation: str
    http_status: int | None = None
    outcome: Literal[
        "expected_json",
        "json_unverified",
        "unexpected_body",
        "redirect",
        "http_error",
        "view_opened",
        "unavailable",
        "skipped",
    ]
    contract_balance_found: bool | None = None
    mutation_balance_rows: int | None = None
    mutation_account_checked_rows: int | None = None
    payment_account_checked_rows: int | None = None
    scheduled_payment_rows: int | None = None
    payment_schedule_view: Literal["view_opened", "future_view_opened"] | None = None
    direct_debit_sections: list[DirectDebitSection] | None = None
    chrome_routes: list[HarRoute] | None = None
    chrome_routes_truncated: bool | None = None
    filter_evidence: (
        Literal["consistent", "returned_outside_filter", "missing_baseline_match", "inconclusive"]
        | None
    ) = None


class EndpointProbeReport(BaseModel):
    observed_at: datetime
    extended: bool
    observations: list[EndpointObservation]


class EndpointComparison(BaseModel):
    operation: str
    chrome: EndpointObservation
    app_code: EndpointObservation


class EndpointComparisonReport(BaseModel):
    extended: bool
    chrome_observed_at: datetime
    app_code_observed_at: datetime
    operations: list[EndpointComparison]
    chrome_future_page: EndpointObservation | None = None
    chrome_direct_debits_page: EndpointObservation | None = None
    chrome_recurring_page: EndpointObservation | None = None
