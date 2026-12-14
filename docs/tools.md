# MCP tools and local archive

[Nederlands](tools.nl.md)

See [banking and bookkeeping workflows](workflows.md) for examples and [installation](installation.md) for the CLI and sign-in options.

## Browser session and bank operations

| Tool | Purpose |
| --- | --- |
| `abnamro_server_info` | Read the running MCP version and whether the server was started as the Codex plugin. |
| `abnamro_login` | Open the ABN AMRO card in Codex. |
| `abnamro_local_login_card` | Return a private local browser link to the login card. The card and this MCP connection share the same Chrome session. |
| `abnamro_open_login` | Open or focus the official ABN AMRO page in visible Chrome. |
| `abnamro_sign_out` | On request, use the bank's sign-out control when available and close the MCP's temporary Chrome session. Returns whether the bank's signed-out screen was observed. |
| `abnamro_login_status` | Check the current login state, the time of the last verified session continuation, latest CAMT.053 counts and latest PDF archive receipt. |
| `abnamro_open_pdf_download` | Open the bank's statements and annual overviews page in the signed-in Chrome session. The user selects and downloads the report. The MCP saves the original PDF or PDF-only ZIP in the private archive. |
| `abnamro_continue_session` | Confirm a visible ABN AMRO inactivity warning once in the signed-in Chrome session. Returns `continued` when the warning cleared and the session is still signed in. |
| `abnamro_set_session_extension` | Maintain or withdraw the short session-extension permission that an opted-in login card gives this MCP server. The permission expires if the card stops checking in. |
| `abnamro_list_download_accounts` | List masked accounts available for CAMT.053 in the active browser session. |
| `abnamro_live_balance` | Read the selected account's current balance from Internet Banking Products. Includes spending balance and reservations if reported, and a timestamp for when the MCP read it. |
| `abnamro_recent_transactions` | Read one to five recent transaction pages for the selected account in the authenticated Chrome session. Returns `has_more` if the bank has older pages. |
| `abnamro_export_transactions` | Download and import CAMT.053 for one listed account and a date range. Saves the selected dates and observed booking dates in a local receipt. |
| `abnamro_payment_status` | Select the requested Internet Banking account and read its pending and rejected payments, including the bank-reported execution date, amount and reason code when available. |
| `abnamro_scheduled_payments` | Read the `SCHEDULED` payments from the selected account's Future page response in signed-in Chrome. |
| `abnamro_open_payment_schedule` | Open the selected account's **Scheduled** or **Recurring** view in visible Chrome. Chrome layouts with a combined **Future** view return `future_view_opened`. The payment list stays in Internet Banking. |
| `abnamro_open_direct_debits` | Open the selected account's **Direct debits** view in visible Chrome. The bank shows upcoming, rejected and completed direct debits. |
| `abnamro_direct_debit_instructions` | Read the rejected and scheduled payment instructions the selected account's **Direct debits** view requests in Chrome. The response includes available section headings and the number of instructions present in the bank response. |
| `abnamro_find_payment_evidence` | Check an expected payment against local CAMT.053, a selected app-code snapshot, or pending, rejected and recent transactions in Chrome. For an outgoing Chrome payment, set `include_scheduled` for planned transfers or `include_direct_debits` for the bank's direct debit instructions. CAMT.053 results include bank-marked returns and possible offsets found by exact reference. |
| `abnamro_payment_models` | Read the first page of saved payment models using Chrome. Shows aliases and masked account numbers. |
| `abnamro_probe_endpoints` | Run read-only diagnostics in signed-in Chrome for the chosen `account_id`. Set `extended=true` for additional wiki routes, mutation search checks and payment diagnostics in **Future**, **Recurring** and **Direct debits**. |
| `abnamro_inspect_transfer_form` | Inspect the bank's transfer form in a temporary Chrome tab. Reports the default source match, visible recipient fields, blank state, currency, country and execution setting without entering transfer details. |
| `abnamro_open_task_list` | Open ABN AMRO's **Takenlijst** in visible Chrome so the account holder can review saved payment instructions. |
| `abnamro_prepare_transfer` | Fill a blank Dutch EUR transfer form for the selected account. Review the recipient, amount and execution details in Chrome, then authorize the transfer through ABN AMRO. |
| `abnamro_prepare_own_account_transfer` | Fill a blank EUR transfer between two listed accounts when the bank offers an own-account destination menu. Review and authorize the transfer in Chrome. |
| `abnamro_download_statement` | Open Chrome and import one CAMT.053 file selected on the bank page. |

Use the `account_id` returned by `abnamro_list_download_accounts` in the same server session. `abnamro_export_transactions` takes that ID with `start_date` and `end_date`. `abnamro_live_balance` and `abnamro_payment_status` take the ID alone. `abnamro_download_statement` accepts `wait_seconds` from 30 to 600, with a default of 180.

`abnamro_recent_transactions` accepts `account_id` and optional `pages` with a default of 1. It reads up to 150 entries and reports the time of the read. Optional `filters` apply locally to those entries and accept `start_date`, `end_date`, `date_basis`, `query`, `direction`, `amount`, `currency` and `mutation_codes`. Use a CAMT.053 export to save a specific date range for offline use.

Pass `bank_amount_search: {"amount": "12.34", "direction": "outgoing"}` to `abnamro_recent_transactions` or `abnamro_open_soft_token_login` to search at the bank for an exact amount and direction. Use a positive amount and `incoming` or `outgoing`. The app-code form displays the requested amount and direction before import. The live result and snapshot receipt identify the search. With this option, `has_more` refers to additional pages within the bank search, and the MCP checks every returned row against the requested amount and direction.

`abnamro_prepare_transfer` takes a `request` with `account_id`, `recipient_name`, `recipient_iban`, and `amount`. `description` and `payment_reference` are optional. Send an amount such as `"12.34"` to preserve decimal precision. A response of `review_in_chrome` refers to fields in the current draft. The final review and authorization take place on the bank's page.

`abnamro_prepare_own_account_transfer` takes a `request` with `source_account_id`, `destination_account_id`, `amount`, and an optional `description`. Both IDs come from `abnamro_list_download_accounts` in the same Chrome session. The source must show an own-account destination menu and the destination must be verifiable there by its full IBAN. If either account is unavailable or the bank displays a different form, complete the draft in Internet Banking.

## Offline archive and reconciliation

| Tool | Purpose |
| --- | --- |
| `abnamro_import_statement` | Import a local CAMT.053 XML or ZIP export. |
| `abnamro_list_statements` | List saved exports and their statement indices. |
| `abnamro_list_export_receipts` | List recorded Chrome selections for an archived CAMT.053 `file_id`. Includes the selected dates, observed booking dates and whether any booking dates were outside the selection. |
| `abnamro_balances` | Read reported balances, type codes and statement dates. |
| `abnamro_closing_balance_at_date` | Find bank-reported CAMT.053 closing book balances for an account suffix and a date. Set `include_earlier` to allow a previous recorded balance. Conflicting amounts include the original sources. |
| `abnamro_transactions` | Read paginated entries and filter by booking date, description or reference, and direction. |
| `abnamro_transaction_details` | Read the numbered transaction details, amount fields and references for an archived entry. Use its `file_id`, `statement_index` and entry `sequence` as `entry_sequence`. For a batch, the result reports whether the available detail amounts reconcile to the booked total. |
| `abnamro_search_transactions` | Search across imported CAMT.053 files, optionally by account suffix. Each match includes its source file and statement. Overlapping exports can repeat entries. |
| `abnamro_search_pdf_statements` | Search older statements and annual overviews in the sibling `pdf-statements` directory (mode `0700`). Supports PDFs and PDF-only ZIPs. Requires Poppler's `pdftotext`. Each match identifies its source page. |
| `abnamro_transaction_totals` | Total incoming, outgoing and net entries by currency for one statement. |
| `abnamro_archive_transaction_totals` | Total booked CAMT.053 entries for one account and date range across files, with duplicate removal and conflict evidence. |
| `abnamro_audit_statements` | Compare booked opening and closing balances with the sum of booked CAMT.053 entries. Filter by file, account suffix or outcome. The result names the source and statement for each finding. |
| `abnamro_audit_statement_chain` | Compare booked balances across CAMT.053 statements for an account and reporting period. Reports connected segments, unmatched dates and inconsistent balances with source references. |
| `abnamro_statement_coverage` | List calendar-date gaps for one account using bank-declared CAMT.053 periods and saved Chrome export selections. Supply an account suffix, start and end dates, and optional source file IDs. |

Dates use `YYYY-MM-DD` and include both endpoints. A `file_id` is the 64-character SHA-256 ID returned after import. A `statement_index` starts at 1. Paginated tools take `offset` starting at 0 and a `limit`. Pass the returned `next_offset` to continue. `direction` accepts `incoming` or `outgoing`. Transaction totals report outgoing magnitudes as positive amounts and retain the sign on `net`.

`abnamro_transactions`, `abnamro_search_transactions`, `abnamro_transaction_totals`, and `abnamro_soft_token_transactions` can filter by exact `amount` and `currency`. Use the positive magnitude of the payment and a three-letter currency such as `EUR`. Set `direction` to distinguish a debit from a credit of the same amount.

The three CAMT.053 tools also accept `bank_transaction_families` to match the structured bank transaction codes on archived entries. For example, use `["RDDT"]` with `direction: outgoing` to find debits in the received direct debit family. `abnamro_archive_transaction_totals` accepts the same family filter and reports incoming, outgoing and net totals after removing proven overlaps. A conflicting reference can still exclude a row when another copy is coded under a different family. `booked_rows_without_bank_transaction_code` counts source rows in the date range that cannot be classified by family. [ISO transaction code table](https://www.handelsbanken.com/tron/xgpu/info/contents/v1/document/76-111396#page=2)

Chrome mutation reads and app-code snapshots show booking and value dates, payment status and mutation code when supplied by the bank. For both search tools, `date_basis` defaults to `transaction`, the date of the transaction timestamp. Set it to `booking` to use the bank's booking date. `filter_coverage` reports how many entries were scanned and how many otherwise matching entries lacked the requested date. `has_more` still describes the bank pages. [Wiki mutation fields](https://github.com/kinnay/ABN-Amro/wiki/Mutations-Service#mutation)

`account_checked_rows` counts the rows that reported an account matching the requested account across all fetched pages. The Python client and Chrome stop if a reported account cannot be matched. Rows without an account field are still readable. Older captures and the optional Rust helper may report zero. [Wiki mutation fields](https://github.com/kinnay/ABN-Amro/wiki/Mutations-Service#mutation)

The CAMT.053 tools `abnamro_transactions`, `abnamro_search_transactions`, `abnamro_transaction_totals`, and `abnamro_find_payment_evidence` also accept `payment_reference` for a whole-value match, ignoring case and leading or trailing whitespace. The search covers structured references, explicitly labelled references in unstructured remittance information, and whole unlabelled remittance fields. Returned entries identify labelled free-text references as `unstructured_payment_reference`. `detail_index` identifies the transaction detail within the statement entry. Entry displays and totals use the full booked batch amount. The detail tool shows each amount with its CAMT.053 source field. It uses the entry direction when a detail has no debit or credit indicator. [ABN AMRO CAMT.053 reporting](https://www.abnamro.nl/en/commercialbanking/products/payments/sepa/reporting/index.html)

## App-code snapshots

| Tool | Purpose |
| --- | --- |
| `abnamro_open_soft_token_login` | Open the local browser form for app-code sign-in. Use `balance_only=true` for the sign-in account's balance, `choose_after_login=true` to offer a choice after signing in, or `probe_only=true` with an `endpoint_probe` scope for a route check. |
| `abnamro_soft_token_login_status` | Check app-code sign-in and read its live balance, masked import receipt or technical route report. |
| `abnamro_compare_snapshot_to_archive` | Compare saved app-code mutations with booked CAMT.053 entries by date, currency and signed amount. Reports candidate counts and source locations. Optionally select archive `file_ids`. |
| `abnamro_list_soft_token_snapshots` | List selections saved by the optional app-code import, with the masked account, capture time, record count and whether the bank has more pages. |
| `abnamro_soft_token_balance` | Read the account balance captured during app-code import and the latest balance supplied after a captured booking. Each field can be absent independently. |
| `abnamro_soft_token_payment_models` | Read the masked payment models captured with `include_payment_models=true` during app-code sign-in. |
| `abnamro_soft_token_endpoint_report` | Read the technical report from an app-code snapshot captured with `endpoint_probe="core"` or `endpoint_probe="extended"`. |
| `abnamro_soft_token_transactions` | Read a local app-code snapshot by ID. Filter by date, text, amount, direction, currency or mutation codes. |

The app-code opening tool accepts `pages` from 1 through 10, with a default of 1. The tool can ask the user to choose one-time entry, storage in macOS Keychain, or reuse. Pass `credential_action` only if they already chose `once`, `remember`, or `use_saved`. On a user-requested sign-in, `choose_after_login=true` with `use_preferred=true` follows the default and permissions the user previously configured in the local form. `abnamro_soft_token_login_status` reports `keychain_save` when saving was requested. [Keychain setup](installation.md#remember-or-reuse-app-code-details-on-macos)

With `choose_after_login=true`, **Andere rekening kiezen** loads the payment and savings accounts offered by the signed-in profile. The local form shows masked account numbers. The selected account determines the transaction and balance queries and the snapshot receipt. Automatic app-code sessions need the permission to read account data and save transactions to use the account picker.

For the sign-in account's current balance, use `balance_only=true`. The user chooses the account by signing in with its IBAN. After the status becomes `balance_read`, `live_balance` reports the contract balance, the bank's spending balance if supplied, and the time it was read. The check creates no transaction snapshot. If the matching contract lacks a usable balance, the status reports `balance_unavailable`.

`abnamro_soft_token_transactions` uses the receipt's `snapshot_id`. Snapshot pagination applies to the saved records. `has_more` in the receipt refers to additional pages at the bank.

`account_balance` comes from the matching account contract at capture time. `latest_mutation_balance` includes the booking date and transaction timestamp of the most recent captured booking with a usable balance. Its currency is available when the matching account contract supplied one. The result marks conflicting balances at the same timestamp and preserves the snapshot's original page and amount filters.

To check an expected payment offline with `abnamro_find_payment_evidence`, pass `app_code_snapshot_id` from the receipt. The response includes the capture time, page coverage and candidates under `app_code_snapshot`. Select the snapshot for the intended account. The tool verifies its stored account suffix. If the receipt's amount or direction differs from the requested payment, snapshot evidence reports `outside_bank_amount_search`.

For saved payment models, use Chrome or request them explicitly when opening the app-code form. Both tools return the first bank page with `total_models` and `has_more`. The app-code result reports `not_requested`, `available`, or `unavailable` for that snapshot.

## Local archive

Statements are stored in `~/.local/share/abnamro-mcp/statements` by default. Override this with `ABNAMRO_MCP_DATA_DIR` or the `--data-dir` CLI option. Files use a SHA-256 ID derived from the exact original bytes. Reads verify that digest. The archive directory must be private, with mode `0700` on macOS and Linux. A ZIP can contain multiple statements, each with a separate index. Overlapping exports remain separate sources. CAMT.053 files and their expanded ZIP contents have a 20 MiB limit. A ZIP can contain up to 1,024 members.

Use the file ID and statement index from the import or archive list to read entries and balances. Date filters use the booking date and exclude undated entries. A bundled booking counts as one entry. Reported balances are snapshots from the saved statement.

For year-end checks, call `abnamro_closing_balance_at_date` with the account suffix and reporting date. An empty `balances` list means there is no matching closing balance in the queried archive. With `include_earlier`, the result shows the actual date of the most recent prior balance in each currency. The tool reports up to ten source references per currency, with the full evidence count. If several accounts share a suffix, select a file that contains only the intended account.

The audit compares each statement independently, using `OPBD` or the previously closed book balance `PRCD` as the opening balance, and `CLBD` as the closing balance. Available balances and explicitly pending or informational entries are outside this calculation. A computed difference concerns the contents of that statement. [ISO 20022 balance definitions](https://www.swift.com/swift-resource/252088/download#page=81)
