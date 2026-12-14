# Endpoint coverage by sign-in method

[Nederlands](endpoint-coverage.nl.md)

These are the wiki operations relevant to the MCP's bookkeeping workflows. A successful response for one method does not establish support for another. Browser checks use the Chrome session the user authorized. App-code checks use a separate, short-lived native session.

On 11 December 2026 both authenticated transports completed the 14-route diagnostic and a second pass including the three mutation search checks below. The Chrome Products balance, payment-status page and one recent mutations page also worked through their MCP tools.

A later live check on the same day repeated 14 direct reads with Chrome QR and 17 with app-code. Four direct reads returned the expected JSON for both sign-in methods, covering the session, contracts, mutations and payment models. The Chrome tools returned the pending and rejected list, a Products balance and a recent page of 20 mutations. The balance and recent mutations reads succeeded on retry. The native app-code diagnostic also confirmed the account reported on all 20 rows of its baseline transaction page. This second check ran in route-only mode and did not save a transaction snapshot.

The 0.2.2 follow-up covered 19 direct reads with each sign-in method and three page checks in Chrome. The four core JSON reads still worked on both. The Chrome **Future** and **Direct debits** page results were consistent in two reads. The exact direct-debits filter returned HTTP 405 directly in Chrome and HTTP 500 in the native app-code session. The app-code follow-up used route-only mode.

## Unavailable or inconclusive endpoints

**Unavailable in the check** marks an access denial, missing resource or service unavailable response for that sign-in and account. **Unclear** marks a redirect, an inconclusive request error or a workflow without live verification. The HTTP observations apply to the runs above.

| Endpoint or operation | Chrome QR after sign-in | App-code after sign-in | MCP coverage |
| --- | --- | --- | --- |
| `GET /my-abnamro/apis/account-balances/v3/` directly | Unavailable in the check. HTTP 403. | Unavailable in the check. HTTP 401. | Chrome reads the working Products page response. App-code reads the balance from `/contracts` v2 when supplied. |
| `GET /paymentinstructions/single` directly | Unclear. HTTP 405 and 500 in separate runs. | Unclear. HTTP 405 and 500 in separate runs. | The Chrome bank page works for pending and rejected payments. An app-code read of that list remains unverified. |
| `GET /paymentinstructions/single` with `SCHEDULED` | The direct request returned HTTP 405 or 500 in separate runs. The **Future** page returned HTTP 200 for `INPROGRESS,REJECTED,SCHEDULED`, and the MCP decoded a scheduled entry for the selected account. | The direct request for the same status combination returned HTTP 500. | `abnamro_scheduled_payments` reads the scoped Chrome page response. The extended diagnostic reports the direct request for both transports and the separate Chrome page check. |
| `GET /paymentinstructions/single` with `REJECTED,SCHEDULED` | The direct request returned HTTP 405. The **Direct debits** page returned HTTP 200 and the MCP verified all three rows in its response for the selected account. | The exact filter combination returned HTTP 500. The bank returned no usable payment instructions through this route. | The diagnostic reports the direct request for both transports and applies the same account and status validation as the Chrome MCP tool to the page response. |
| `GET /paymentinstructions/single/sepa/{id}` | Unverified with an existing transfer identifier. | Unverified with an existing transfer identifier. | The pending and rejected view supplies account-level status evidence. Testing this detail route requires a known bank instruction ID for an authorized sample. |
| `GET /documents` | Unclear. HTTP 302. | Unclear. HTTP 302, followed by HTML in an earlier run that followed redirects. | Chrome can open the bank's PDF download page. The direct responses did not produce statement files. |
| `GET /accruedinterests/{accountKey}` | Unavailable for the tested account. HTTP 404. | Unavailable for the tested account. HTTP 404. | Accrued interest remains unverified for other accounts. |
| `GET /creditcardaccounts` | Unclear. HTTP 302. | Unclear. HTTP 302. | Credit-card retrieval through this route remains unverified. |
| `GET /mul/accounts/v1` | Unavailable in the check. HTTP 503. | Unavailable in the check. HTTP 503. | The tested route yielded no account data. |
| `GET /outputprofiles/v1/session` | Unclear. HTTP 302. | Unclear. HTTP 302. | The tested route yielded no export profile data. |
| `GET /paymentevent` | Unclear. HTTP 302. | Unclear. HTTP 302. | The tested route yielded no payment events. |
| `GET /paymentinstructiontypeoptions` | Unclear. HTTP 400. | Unclear. HTTP 400. | Accepted request parameters remain unverified. |
| `GET /savingtargets` | Unclear. HTTP 302. | Unclear. HTTP 302. | The tested route yielded no savings targets. |
| `GET /signitems` | Awaiting an authenticated run. | Awaiting an authenticated run. | The extended diagnostic reports the response type without returning task records. The Chrome MCP can open the bank's official task-list page separately. [Wiki service endpoints](https://github.com/kinnay/ABN-Amro/wiki/Service-Endpoints) |
| `GET /paymentmodels` beyond the first page | Unclear. Pagination parameters remain unverified. | Unclear. Pagination parameters remain unverified. | Both tools return the first page. |
| `GET /mutations/{iban}` with text or booking-date filters | Text returned HTTP 500. The HTTP 200 date search contained rows outside the requested date. | Text returned HTTP 400 and 500 in separate runs. The HTTP 200 date search contained rows outside the requested date. | The MCP applies these filters locally to the pages it reads. [Mutation search results](#mutation-search) |
| `GET /mutations/{iban}` refresh variant | Unverified. | Unverified. | The wiki describes a refresh request that requires source inquiry numbers. The accepted format and data source for those numbers are unverified. The MCP uses the search and pagination variant. [Wiki refresh variant](https://github.com/kinnay/ABN-Amro/wiki/Mutations-Service#get-mutationsiban-refresh) |

An additional check with the existing Chrome plugin session reproduced HTTP 405 for the direct payment-status request. The signed-in web page continued to return the payment list. That check used the earlier tool catalog and did not exercise the new **Future** diagnostic.

A fresh QR sign-in in Chrome was verified with the existing plugin connection. It returned the requested account's current balance, a page of recent mutations and the pending/rejected view. In visible Chrome, selecting the same account and choosing **Future** opened `#/future` and marked **Future** as the selected tab. No separate scheduled or recurring navigation controls were visible. A later sign-in verified `abnamro_scheduled_payments` and the extended Chrome **Future** page diagnostic.

A separate native app-code sign-in completed all 18 extended route observations on 11 December 2026. Session, contracts, mutations and payment models returned the expected JSON. The bank account matched on all 20 baseline mutation rows. The direct payment-instructions requests returned HTTP 500 with both the pending/rejected and the combined scheduled filters. The run saved a technical report in the MCP session without creating a transaction snapshot.

The additional-route checks before sign-in also returned HTTP 302 for credit-card accounts, export profiles, payment events and savings targets. `/mul/accounts/v1` returned HTTP 503 and `/paymentinstructiontypeoptions` returned HTTP 401. ABN AMRO documents credit-card transaction access in its app and payment-batch review in Access Online. [Credit-card help](https://www.abnamro.nl/nl/prive/service-en-contact/index/path-detail/Passen/Creditcard/Creditcard-in-de-ABN-AMRO-app.html) · [Payment-batch review](https://www.abnamro.nl/nl/zakelijk/producten/access-online/hulp/batch-controleren.html)

## Working routes and browser workflows

| Operation | Chrome QR session | App-code session |
| --- | --- | --- |
| `GET /session` | Live HTTP 200 with the expected session object. | Live HTTP 200 with the expected session object. |
| `GET /contracts` (v2) | Live HTTP 200 with a usable balance for the selected account. The Chrome current-balance tool uses the Products route below. | Live HTTP 200 with a usable balance for the selected account. The app-code import captures this v2 balance when supplied. The separate `balance_only` form uses the same account-scoped parser and awaits end-to-end live verification. |
| Products balance | Chrome observes the working `/my-abnamro/apis/account-balances/v3/` page response. | The app-code flow uses `/contracts` v2. |
| `GET /mutations/{iban}` | Live HTTP 200 with the expected transaction list. All 20 inspected rows supplied a balance after the mutation. | Live HTTP 200. All 20 inspected rows supplied a balance after the mutation. App-code snapshots retain that balance for offline use. |
| Pending and rejected payments | `abnamro_payment_status` succeeded via the bank page, which calls `/paymentinstructions/single`. | Unverified. See the direct check above. |
| `GET /paymentmodels` | HTTP 200 with JSON. `abnamro_payment_models` reads the first page. | HTTP 200 with `paymentModelList.paymentModels`. Request the masked first page during app-code login and read it with `abnamro_soft_token_payment_models`. |

Sources for the route names and historical formats. [Wiki service index](https://github.com/kinnay/ABN-Amro/wiki/Service-Endpoints) · [Accounts Service](https://github.com/kinnay/ABN-Amro/wiki/Accounts-Service) · [Mutations Service](https://github.com/kinnay/ABN-Amro/wiki/Mutations-Service)

The app-code form uses the signed-in `/contracts` v2 response to offer additional payment and savings accounts before import. Selecting an additional account, rejecting an unknown selection, and retrying an unsuccessful read are covered by synthetic tests. A live import of an additional account remains to be verified.

## Workflows awaiting live verification

| Workflow | Evidence and current coverage |
| --- | --- |
| Bank statements and annual overviews as PDF | ABN AMRO documents user-selected downloads. `abnamro_open_pdf_download` verifies Chrome lands on the bank's download-overviews route. A same-origin redirect to the sign-in page is rejected. Synthetic Chrome tests cover the redirect and archiving a PDF from the download tab. A real user-selected PDF download with this tool remains unverified. |
| Domestic EUR transfer draft | The blank form and source account control were inspected in signed-in Chrome. Synthetic tests cover switching from the default savings-account form, preserving existing recipient details, and filling a blank draft. Live draft filling remains unverified. |
| Own-account EUR transfer draft | Signed-in Chrome showed a destination control. Selecting a destination by full IBAN and filling the draft have synthetic Chrome tests. Live draft filling remains unverified. |
| Transfer execution setting | Synthetic Chrome tests cover immediate execution, a verified one-time date, and preservation of an existing future or recurring setting. Live draft filling and date-field compatibility remain unverified. |
| Saved instructions in **Takenlijst** | `abnamro_open_task_list` verifies the official page address and visible task-list heading in Chrome. Synthetic browser tests cover the page and a redirect to login. Live page verification and the direct `GET /signitems` check remain open. [ABN AMRO Internet Banking help](https://www.abnamro.nl/nl/prive/internet-en-mobiel/internet-bankieren/help/index.html) |
| Direct SEPA transfer creation, detail and verification routes in the wiki | The live route diagnostics leave these routes untested. The MCP fills a draft in Chrome, where the account holder reviews and authorizes it. [Wiki service endpoints](https://github.com/kinnay/ABN-Amro/wiki/Service-Endpoints) |
| Scheduled and recurring transfers | The signed-in Chrome MCP verified the account and consistently decoded one scheduled entry. An earlier recurring navigation attempt reported `future_view_opened`. The two 0.2.2 attempts reported `unavailable` for the recurring view and captured no dedicated route. ABN AMRO documents a **Periodiek** control under **Toekomst**. A separate recurring control and structured standing-order reads remain unverified. [ABN AMRO help](https://www.abnamro.nl/nl/prive/internet-en-mobiel/internet-bankieren/help/veelgestelde-vragen-rekeningen-bijschrijvingen-afschrijvingen.html) |
| Direct debits | Signed-in Chrome opened **Direct debits** for the verified payment account and recognized the rejected section. On 11 December 2026 the expanded MCP diagnostic used the same decoder as `abnamro_direct_debit_instructions` to verify all three rows the bank returned in its HTTP 200 response. Booked and returned debits can be checked against CAMT.053. [ABN AMRO help](https://www.abnamro.nl/nl/prive/betalen/geld-overmaken/automatische-incasso-checken.html) |

## Repeat the checks

```sh
uv run --locked --extra browser abnamro-mcp check-endpoints --method chrome --account-last-four 1234
uv run --locked abnamro-mcp check-endpoints --method app-code
uv run --locked --extra browser abnamro-mcp check-endpoints --method both --extended
```

`--method both` prompts locally for app-code sign-in, then opens visible Chrome for QR sign-in. It checks that Chrome offers the exact account used for the app-code check. The report pairs the HTTP statuses, response outcomes and filter evidence by operation and includes the time of each run. Its output omits bank records and account identifiers. The extended filter probes select samples independently from each method's first page, so their text, amount and date observations describe those diagnostic requests. In an extended paired run, `chrome_future_page` records the observation made through the bank's web page for the same selected account.

Add `--extended` for seven additional wiki routes, three mutation search checks and the **Future** and **Direct debits** payment instruction filters. The direct requests report `payment_account_checked_rows` after decoding every returned row and matching it to the requested account. The future check also reports `scheduled_payment_rows`. The Chrome diagnostic separately checks the actual bank pages in temporary tabs. A count of zero describes the response to that request. For an existing Chrome session, call `abnamro_probe_endpoints` with its `account_id` and optional `extended=true`.

The **Future** and **Direct debits** page checks include `chrome_routes`, a redacted summary of first-party GET responses whose requests started as the tool opened the selected view. The earlier account-selection requests are excluded. The summary keeps known payment status filters and omits account identifiers, headers and bodies. `chrome_routes_truncated` indicates that a check hit the 100-request capture limit. In an extended paired run, `chrome_direct_debits_page` reports the decoded row count and visible sections after verification. If verification fails, the outcome is `unavailable` and any observed request summaries remain available.

The extended Chrome run also tries **Periodiek**. In the paired report, `chrome_recurring_page.payment_schedule_view` distinguishes a verified dedicated view (`view_opened`) from the combined **Future** view (`future_view_opened`). For layouts without a selected tab or heading, the MCP verifies the combined view through the bank's `#/future` address, the account shown on the page and the scoped HTTP 200 response. This fallback validates the page. Dedicated recurring payment records remain unverified. Route capture starts when the MCP opens a dedicated view and reports sanitized route metadata.

To check app-code through the MCP, call `abnamro_open_soft_token_login` with `endpoint_probe` set to `core` or `extended`. The local form shows the scope before the user signs in. After `abnamro_soft_token_login_status` returns the snapshot ID, call `abnamro_soft_token_endpoint_report`. Both the transaction import and the route report use that one sign-in. The report can be read offline and lists operation names, HTTP statuses and response-shape outcomes. `soft-token-login` and `soft-token-fetch` support the same option through `--endpoint-probe core` or `--endpoint-probe extended`.

For a route check without a snapshot, pass `probe_only=true` with the desired `endpoint_probe` scope. The form explains the check before sign-in and runs it immediately after sign-in. You can also use `choose_after_login=true` and select **Alleen bankroutes controleren** after sign-in. Read the report from `abnamro_soft_token_login_status` once the phase is `probed`. The report is available in that MCP server session.

Use the account's last four digits for the Chrome CLI run and confirm the QR login. The app-code run prompts locally for its credentials. The checks capture HTTP status without following redirects and report anonymized route names. `expected_json` means the known envelope field had the expected container type. `json_unverified` means the server returned a JSON object or array and its envelope is unknown. The interest request runs only when the contract list identifies a unique key for the selected account.

The diagnostic checks direct GET requests. The browser tools for Products and payment status load their respective bank pages to obtain the context those requests need. The payment-model tools return the first page because the bank's pagination parameters are unverified. The documents route has yet to yield a statement export in these checks.

Use `abnamro_compare_snapshot_to_archive` for an offline comparison of a saved app-code response and CAMT.053 archive. It checks booking date, currency and signed amount and gives source locations for each candidate. The comparison covers captured data. See [the workflow](workflows.md#use-the-app-code-for-recent-transactions) for account scope and coverage limits.

## Mutation search

The mutation search tools apply text and booking-date filters to the returned pages locally. Both sign-in methods offer `bank_amount_search` for exact amount and direction at the bank. The extended diagnostic checks the wiki parameters for text, exact amount and booking date against a recent baseline page. Text uses a synthetic term. The amount and booking-date checks use examples from that page. The report omits account numbers, search terms, amounts, booking dates and bank records.

The `filter_evidence` field reports whether the returned page was consistent with the tested constraint, included a row outside it, or was empty despite a matching baseline row. It is inconclusive when the available data cannot distinguish filtering from an unchanged response. A consistent result is evidence for one page and one parameter set. [Wiki mutation search](https://github.com/kinnay/ABN-Amro/wiki/Mutations-Service#get-mutationsiban-search)

`mutation_account_checked_rows` counts matching account identifiers supplied on the decoded page. An account mismatch makes the response unusable and prevents the page from contributing filter evidence. The report omits the identifiers themselves.

| Mutation search on 11 December 2026 | Chrome QR session | App-code session |
| --- | --- | --- |
| Text with the diagnostic term | Live HTTP 500. | Live HTTP 400 in the earlier check and HTTP 500 on repeat. |
| Exact amount and direction | Live HTTP 200. The returned page was consistent with the tested filter. | Live HTTP 200. The returned page was consistent with the tested filter. |
| Single booking date in ISO format | Live HTTP 200. The response contained bookings outside the requested date. | Live HTTP 200. The response contained bookings outside the requested date. |

In the repeated app-code check, the exact-amount filter returned four rows that matched the tested amount and direction. The booking-date filter returned a page with rows outside the requested date. Each of those two pages also passed the account check. [Wiki mutation search](https://github.com/kinnay/ABN-Amro/wiki/Mutations-Service#get-mutationsiban-search)
