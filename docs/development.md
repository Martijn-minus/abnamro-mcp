# Development and browser behavior

[Nederlands](development.nl.md)

## Source layout

| Location | Responsibility |
| --- | --- |
| `src/abnamro_mcp/server.py` | MCP startup, shared instructions and session lifetime. |
| `src/abnamro_mcp/tools/` | Tool registrations for the browser, archive, transactions and app-code workflows. |
| `src/abnamro_mcp/models/` | Typed MCP models for browser sessions, statements, reconciliation, payments and app-code snapshots. |
| `src/abnamro_mcp/login.py` | Browser session state, account selection and coordination of live operations. |
| `src/abnamro_mcp/exports.py`, `live_balances.py`, `payment_status.py`, `transfers.py` | Individual browser workflows. |
| `src/abnamro_mcp/camt053.py`, `statements.py` | Parse CAMT.053 XML and validate and store original archive files. |
| `src/abnamro_mcp/closing_balances.py`, `reconciliation.py`, `pdf_statements.py` | Offline balance lookup, reconciliation and PDF text search. |
| `src/abnamro_mcp/soft_token*.py`, `app_code_client.py`, `app_code_challenge.py` | Local app-code input, private snapshot storage, HTTPS session and challenge response. |
| `helpers/soft-token/` | Rust reference helper for comparing app-code behavior. |

## Tests and package build

```sh
uv sync --locked --extra browser
uv run --locked --extra browser pytest -q
uv run --locked ruff check src tests
uv run --locked ruff format --check src tests
uv build
```

Browser tests intercept bank requests and serve synthetic responses. They use Google Chrome when it is installed. Exercise live behavior independently with a sign-in you confirm yourself. Open the card, list accounts, read a balance, and check pending and rejected payments for one account. For CAMT.053, download a short date range and read back the saved file ID. Inspect the blank transfer form with synthetic test fixtures and use the real bank's review screen only with a deliberate transfer request.

The app-code tests use a generated RSA key to verify the challenge response against a synthetic bank and exercise pagination, snapshot storage and errors. The bundled Python client uses the public protocol description and the observed behavior of `abna-rs` as references. To compare the implementations, build the Rust helper and select it explicitly in the terminal.

```sh
cargo test --locked --manifest-path helpers/soft-token/Cargo.toml
cargo install --locked --path helpers/soft-token --root ~/.local/share/abnamro-mcp
uv run --locked abnamro-mcp soft-token-fetch --helper ~/.local/share/abnamro-mcp/bin/abnamro-soft-token
```

The Python and Rust tests share `tests/fixtures/mutation_pages.json`. The fixture checks the page cursor, cache-reset flag and common transaction fields without signing in. The Rust helper uses the pinned `abna` crate, whose transaction model reads amounts as floating-point values and omits the booking date and running balance. The bundled Python client reads decimal amounts and preserves the additional fields the bank supplies. For a live comparison, check output counts, account suffixes and transaction timestamps within the same period. [Unofficial Authorization Service reference](https://github.com/kinnay/ABN-Amro/wiki/Authorization-Service) · [abna-rs mutation model](https://github.com/djc/abna-rs/blob/main/src/lib.rs)

## What the MCP reads from the bank

| Workflow | Source observed in Chrome |
| --- | --- |
| Live balance | The Products page requests `GET /my-abnamro/apis/account-balances/v3/`. The parser uses the matching account from `contractList` and returns `amount`, `spendingBalance`, `sumOfReservations`, and `currencyCode` as typed fields. |
| Payment status | The In progress and rejected page requests `GET /paymentinstructions/single`. The MCP waits for a response scoped to the chosen account and both statuses, `INPROGRESS` and `REJECTED`. |
| Transfer preparation | The MCP uses the bank's domestic transfer form and checks the chosen source account and draft fields. The account holder continues and authorizes in Chrome. |
| CAMT.053 download | The MCP chooses the bank's CAMT.053 export format and requested dates in the download page, then validates the downloaded file against the selected account. |
| App-code transactions | The native client authenticates through the app-code challenge, then reads `GET /mutations/{iban}` with the bank's pagination cursor. |

An authenticated Chrome check also received HTTP 200 and contract data from `GET /contracts`, the route described in the unofficial wiki. The balance tool observes the current Products page response. Its session stays in the Chrome instance opened by the MCP. [Unofficial Accounts Service reference](https://github.com/kinnay/ABN-Amro/wiki/Accounts-Service)

ABN AMRO publishes separate integrations for [Business Account Insight](https://developer.abnamro.com/api-products/business-account-insight/overview) and [PSD2 Account Information](https://developer.abnamro.com/api-products/account-information-psd2/tutorial).

See [endpoint coverage](endpoint-coverage.md) for what has been verified through each sign-in method.

## Capture a browser change with a HAR

1. Sign in directly in Chrome. Open DevTools and select **Network**.
2. Clear the network log after sign-in. Repeat the specific read or open the form you need to inspect.
3. Use **Export HAR (sanitized)** and save it in a private local directory. Chrome can include account identifiers, banking data, and other private values in the URL or body even with this export option.
4. Run `uv run --locked abnamro-mcp har-summary /path/to/capture.har`. It reports filtered first-party methods, route shapes, status codes and MIME types, with unknown path segments removed. Share the summary or a synthetic fixture. Remove the raw HAR after you have the evidence you need.

Use synthetic values in test fixtures, issues and docs. Keep session data, raw HARs and real account material outside the checkout. [Chrome DevTools HAR guide](https://developer.chrome.com/docs/devtools/network/reference/#save-as-har)
