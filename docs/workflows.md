# Banking and bookkeeping workflows

[Nederlands](workflows.nl.md)

Start with [installation and sign-in](installation.md). The examples use synthetic dates and account suffixes. Let the assistant call the tools on your behalf, or invoke the names in your MCP client.

## Save transactions for a month or year

1. Open the ABN AMRO card, start Chrome, and confirm the QR login on your phone.
2. Choose the account by label and last four digits. Enter the first and last day you need, then select **Download en importeer**.
3. Keep the receipt. It records the requested dates, masked account, number of statements and entries, and the SHA-256 ID of the saved export. Use `abnamro_list_statements` to inspect its statement dates and indices.
4. Repeat for each account and any remaining periods. If the bank declines a date range or an export exceeds 20 MiB, use shorter ranges. Check the coverage of each receipt before treating a year as complete.

From a client without embedded cards, use `abnamro_local_login_card` and open its private browser link. The card shares its session with that MCP connection. To open Chrome directly, use `abnamro_open_login`, then `abnamro_login_status`. After sign-in, use `abnamro_list_download_accounts` to get an `account_id`. Pass that ID and both dates to `abnamro_export_transactions`. Account IDs belong to the server's active browser session. After signing in again, list the accounts again.

ABN AMRO limits how far back it offers transaction-file downloads. For earlier months, download available statement PDFs manually and use the PDF workflow below. [ABN AMRO download options](https://www.abnamro.nl/nl/prive/betalen/bij-en-afschrijvingen/downloaden.html)

## Search saved transactions

Use `abnamro_search_transactions` across CAMT.053 files. For example, search account suffix `1234` for outgoing entries in January with an invoice number in `query`.

```json
{
  "account_last_four": "1234",
  "start_date": "2026-01-01",
  "end_date": "2026-01-31",
  "direction": "outgoing",
  "amount": "125.50",
  "currency": "EUR",
  "query": "INV-001",
  "limit": 25
}
```

Continue with `offset` set to `next_offset` until it is `null`. Every result identifies its original export and the statement within it. Use `abnamro_transactions` to read one of those statements or `abnamro_transaction_totals` for per-currency totals within that statement. An entry can occur in multiple overlapping downloads. Use a single source for the overlapping period or check for repeated entries before adding amounts across files.

To total booked entries across exports, call `abnamro_archive_transaction_totals` with the account suffix and both dates. Specify `file_ids` to use a comparison set. The tool counts an identical source statement once. It also counts an identical entry with the same bank-assigned `AcctSvcrRef` once when it appears in separate exports. Conflicting references are excluded and reported with sample source locations. Unreferenced rows are retained and counted separately. The reported first and last booking dates show what was present in the archive. Use the export receipts to check period coverage. [ISO 20022 CAMT.053 specification](https://www.iso20022.org/sites/default/files/documents/messages/mdr_part_2/ISO20022_MDRPart2_BankToCustomerCashManagement_2018_2019_v1_0.pdf)

For a quick live look at recent bookings, call `abnamro_recent_transactions` with the account ID from the Chrome session. Request up to five pages and check `has_more` for older entries. For a full month or year, use the CAMT.053 export above.

For an expected amount, pass `bank_amount_search` with the positive amount and payment direction. The same option is available when opening an app-code import. A filtered snapshot covers only the requested amount and direction. Read its selection and page coverage before using it as payment evidence.

After `abnamro_export_transactions`, keep the `file_id` to retrieve the selection with `abnamro_list_export_receipts`. The receipt captures the dates accepted by the bank page, the first and last dated entries in the downloaded file, and the count of undated entries. Receipts are kept under `export-receipts` inside the private statement archive. An existing import can have zero receipts. `archive_observation: null` on a new download indicates the original file was stored and the receipt metadata could not be written. The selected dates are evidence of the request. ABN AMRO notes that month-end weekend bookings can appear in the following monthly overview. [ABN AMRO download instructions](https://www.abnamro.nl/nl/prive/betalen/bij-en-afschrijvingen/downloaden.html)

## Save and search PDF statements and annual overviews

1. Sign in with Chrome and choose **PDF-afschriften en jaaroverzichten** on the login card, or call `abnamro_open_pdf_download`.
2. Select the account holder and report in the opened bank tab, then download it. For annual reports, select **Financieel Jaaroverzicht** and the required year. [ABN AMRO annual overview instructions](https://www.abnamro.nl/nl/prive/betalen/financieel-jaaroverzicht/index.html)
3. Check `last_pdf_import` in `abnamro_login_status` for the archive name, SHA-256, byte size and document count. The MCP saves the original PDF or PDF-only ZIP under `pdf-statements`, next to the CAMT.053 directory.

For files you already downloaded, place them in the same `pdf-statements` directory with mode `0700`. Install Poppler so `pdftotext` is available for searching. The tool also checks the standard Homebrew paths on macOS.

Call `abnamro_search_pdf_statements` with text such as an invoice reference or merchant name. Pass `file_id` from the receipt to search one archive. Each hit identifies the original file, document index, and page number. Image-only pages require OCR outside the MCP. Use the original PDF to verify the amount and date before relying on a text match.

## Check a balance or reconcile a closing date

For today's balance, sign in, list the accounts and pass the chosen `account_id` to `abnamro_live_balance`. It reports the bank's balance, spending balance and reservations when present, with the time the MCP read the Products response.

For a reporting date, call `abnamro_closing_balance_at_date` with the account suffix and `as_of`, for example `2025-12-31`. The default requires a bank-reported closing book balance on that date. Set `include_earlier` to use the newest earlier balance and check its actual `balance_date`. Inspect the evidence when archives disagree. Use `abnamro_audit_statements` to check whether the statement's recorded opening and closing balances reconcile to its booked entries.

Use `abnamro_statement_coverage` with the account suffix and the date range you need. The result lists inclusive gaps and counts statements without a declared period. Supply `file_ids` to limit the check to known source files, including when multiple accounts share a suffix. `reported_period_coverage` uses bank-declared CAMT.053 dates. `export_selections` uses the dates chosen for saved Chrome exports with verifiable booking-date observations. These selections record which period was requested. Fetching a gap still requires the user's request to export it.

Use `abnamro_audit_statement_chain` to find connected balance periods when period metadata is missing. Each `connected_segments` entry gives the first and last statement references and the number of verified links. A link requires matching dates, amounts and currency between one reconciled statement's closing balance (`CLBD`) and the next statement's previous closing balance (`PRCD`). Use `connected_segments_next_offset` to page through segments and `next_offset` to page through issues. Use bank-declared export periods to establish calendar coverage. [SWIFT balance types](https://www.swift.com/swift-resource/252088/download#page=53)

## Check pending or rejected payments

Sign in and call `abnamro_payment_status` with the `account_id` for the intended account. Each row has a status and can include the execution date, amount, description and the bank's reason code. An empty list means the bank returned no pending or rejected items for that account in its current view. For older cases, look for the actual debit, reversal or a later retry in the archived statements. The bank shows rejected payments for up to 45 days. [ABN AMRO payment status](https://www.abnamro.nl/nl/prive/betalen/geld-overmaken/status-betaling.html)

Call `abnamro_scheduled_payments` with the `account_id` to read transfers that the Chrome **Future** page reports with the `SCHEDULED` status. To review planned or periodic payments in a separate Chrome tab, call `abnamro_open_payment_schedule` with `schedule` set to `scheduled` or `recurring`. The tool verifies the account and returns `view_opened` for a dedicated view or `future_view_opened` for the combined **Future** overview. [ABN AMRO help for planned payments](https://www.abnamro.nl/en/personal/internet-and-mobile/internet-banking/new-transaction-overview-internet-banking.html)

Call `abnamro_open_direct_debits` with the payment account's `account_id` to open **Incasso’s** in Chrome. The tool verifies the selected account before returning `view_opened` and reports the recognized section headings in `sections`. Review the individual rejected, announced and completed direct debits in that tab. [ABN AMRO help for direct debits](https://www.abnamro.nl/nl/prive/betalen/geld-overmaken/automatische-incasso-checken.html)

Call `abnamro_direct_debit_instructions` to read the `REJECTED` and `SCHEDULED` payment instructions that the bank requests when Chrome opens **Incasso’s**. The result represents the verified account's observed response. `response_count` records the number of instructions in that response before applying the output `limit`. Use the archive to verify completed bookings.

To look for direct debit mutations, pass `mutation_codes: ["247", "249"]` under `filters` to `abnamro_recent_transactions`, or at the top level to `abnamro_soft_token_transactions`. The wiki identifies these values as SEPA direct debit and B2B direct debit. For periodic transfer mutations use `"411"`. The filter scans the fetched or saved rows and reports `matching_rows_without_mutation_code` for rows that meet the other criteria but lack a code. Check booking dates and payment status before treating a row as booked. [Wiki mutation codes](https://github.com/kinnay/ABN-Amro/wiki/Mutations-Service#mutation-codes)

For archived CAMT.053, pass `bank_transaction_families: ["RDDT"]` to `abnamro_search_transactions` or `abnamro_transactions` to look for direct debits presented to the account, or `"IDDT"` for collections initiated from the creditor side. `bank_transaction_code` shows the original structured domain, family and subfamily. Use `direction` and inspect the booking status and reversal indicators to distinguish a debit from a later credit or return. Entries without this structured code cannot match the family filter. [ISO transaction code table](https://www.handelsbanken.com/tron/xgpu/info/contents/v1/document/76-111396#page=2)

To look for an expected payment, call `abnamro_find_payment_evidence` with `request` containing `account_last_four`, `start_date`, `end_date`, `direction`, `amount`, and `currency`. Use `query` to narrow by a reference or description. Pass `account_id` from the current Chrome session to also check pending or rejected outgoing payments. The archive uses booking dates. The live view uses the bank's execution date.

For an outgoing payment with a Chrome `account_id`, set `include_scheduled` to `true` to search the bank's **Future** response in the same check. The `scheduled` section reports matching planned transfers by execution date. A planned transfer can explain a missing booking and still needs separate evidence of execution. If the Future page is unavailable, the other evidence is still returned.

For an expected outgoing direct debit, set `include_direct_debits` to `true` with that Chrome `account_id`. The `direct_debits` section searches the bank's **Incasso’s** instructions for the requested period, amount, currency and optional text. It shows the full observed response count and the matching candidates. A rejected instruction can also appear in `live`, so use the two views to corroborate a candidate without adding their counts. Use the archived statement to verify whether a debit was booked or later returned.

With `account_id`, set `recent_pages` from 1 to 5 to also search recent bank mutations for incoming or outgoing payments. `recent_mutations` reports the number of bank pages read, whether more pages were available, and how many otherwise matching rows had no booking date. A candidate includes the bank-reported dates and payment status when available.

Pass `app_code_snapshot_id` from `abnamro_list_soft_token_snapshots` to check a saved app-code capture by booking date. You can do this offline with CAMT.053 or include it alongside Chrome evidence. New captures record the selected account in the private snapshot so the tool can select the same account in CAMT.053 and check it against the Chrome account. The response shows the masked account, capture time and number of scanned pages. Older captures report `account_identity: suffix_only`. When paired with a Chrome account they report `account_unverified` and include zero candidates from the snapshot. If `has_more` is true, the bank reported additional pages. If `clear_cache_requested` is true, the bank requested a fresh read.

For both mutation sources, `status_candidates_without_booking_date` lists captured rows with an explicit pending or rejected status that match by transaction date. Those rows carry the bank's status from the capture. Booking-date candidates remain in `candidates`. Use the live payment status view to check the bank's current pending or rejected list.

Use `payment_reference` for an exact match against CAMT.053 references, including `Kenmerk:` in free-text remittance. An unlabelled remittance field must match in full. Chrome and app-code checks report `reference_unavailable` for exact reference searches. Use `query` for text matching across the sources. [ABN AMRO payment references](https://www.abnamro.nl/en/commercialbanking/products/payments/sepa/reporting/index.html)

Each booked candidate cites its source export and statement. The counts are source rows and overlapping exports can repeat a booking. Each source returns up to 20 candidates. The archive reports coverage and up to 20 `uncovered_periods` within the requested dates. Use `abnamro_statement_coverage` to page through a longer gap list. A zero count means the checked sources contained no matching evidence. Check the reported coverage and live status before drawing a conclusion about the payment.

If a transfer was saved for later, call `abnamro_open_task_list` to open **Takenlijst** in Chrome for the account holder to review. A saved instruction still needs authorization in Internet Banking. Use the booked transaction or the bank's confirmation for evidence of execution. [ABN AMRO Internet Banking help](https://www.abnamro.nl/nl/prive/internet-en-mobiel/internet-bankieren/help/index.html)

`booked_detail_candidates` includes matching items within booked batches whose available detail amounts reconcile to the full booking in the same currency. An item's own reference must match `payment_reference`. The result links to the booked entry and keeps the batch total and item amount visible. Use `abnamro_transaction_details` to inspect any entry, including batches with missing values or mismatched totals. [CAMT.053 amount details](https://www.betaalvereniging.nl/wp-content/uploads/2026/03/IG-Bank-to-Customer-Statement-CAMT-053-v1-1.pdf#page=65)

Check `adjustment_candidates` for a possible return or offset of the same amount and currency within the search dates. `bank_marked_return` indicates a CAMT.053 reversal flag or return information for a single transaction. `opposite_direction_exact_reference` indicates an offset with the same exact `payment_reference`. When you supply that reference, an opposite-direction match can have different description text. Each result includes its source statement and signed amount. Use those details to establish whether it reverses the original payment. Extend the date range if a return could have posted later. Return information on an individual item in a batch does not classify the full batch amount. [CAMT.053 guidelines for the Netherlands](https://www.betaalvereniging.nl/en/wp-content/uploads/sites/4/2025/11/IG-Bank-to-Customer-Statement-CAMT-053-v1-1.pdf#page=56)

When a saved Chrome selection overlaps the search dates, the archive section also includes receipts and their observation fields. `reported_period_coverage` refers to periods declared in CAMT.053. `unreadable_receipt_sources` counts source files whose receipt metadata could not be checked. Booked candidates still use the original statements.

## Prepare a transfer

Call `abnamro_inspect_transfer_form` with the source `account_id` to check the bank's default form. The MCP opens a temporary tab and reports whether the requested account is selected, which recipient controls are present, whether the form is blank, and whether the currency, country and execution match a standard draft. Any existing transfer draft in a separate tab stays available.

1. Confirm the source account, recipient, Dutch IBAN and EUR amount with the person authorizing the payment. Include the payment reference or description when available.
2. Call `abnamro_prepare_transfer` with the current `account_id` and the confirmed details. Chrome checks that the current form is blank, then checks the source account. If the bank defaults to a savings account, the tool checks for a selected internal destination before switching accounts. It selects a unique source by full IBAN and waits for the domestic transfer fields. If the tool asks you to select the source manually, choose it in Chrome and retry on the blank form.
3. Review the source account, recipient, IBAN, amount, execution date and reference in the bank. Use the bank's controls to continue and authorize it yourself.

`review_in_chrome` confirms that the MCP filled and checked the draft fields. After leaving the amount field, the MCP checks the displayed amount and currency again, along with the destination country for a domestic transfer. The bank's confirmation or a later booked transaction is the evidence of execution. If the form already contains details, the tool stops so you can review that draft. The MCP opens the draft in a dedicated Chrome tab, so balance, payment-status and export calls can use a separate tab.

`execution_timing` reports the verified timing of the draft. For a one-time transfer on a future date, pass `execution_date` as `YYYY-MM-DD` on a blank form. The MCP requires a recognized dated option and an editable date field, then reads the date back after entering the amount. Review the date again in the bank's summary before authorizing. If a scheduled or recurring option is already selected, review the existing setting in Chrome. Use **Uitvoering** in Chrome to set a recurring frequency. [ABN AMRO instructions for Internet Banking](https://www.abnamro.nl/nl/prive/betalen/geld-overmaken/periodieke-overboekingen.html)

For a transfer between your own accounts, use `abnamro_prepare_own_account_transfer` with both IDs from `abnamro_list_download_accounts`. The bank must offer the requested destination in its own-account menu for that source. Review both accounts, the amount and the execution date in Chrome before authorizing.

Use `abnamro_payment_models` to look up aliases in the first page of saved payment models after Chrome sign-in. For app-code access, call `abnamro_open_soft_token_login` with `include_payment_models=true` and read the resulting snapshot using `abnamro_soft_token_payment_models`. Check the full destination IBAN in Internet Banking before using a saved model for a transfer.

## Use the app code for recent transactions

For an on-demand balance, open `abnamro_open_soft_token_login` with `balance_only=true` and let the user sign in for the intended account. Read `live_balance` from `abnamro_soft_token_login_status`. It reports when the contract balance was read and includes a separate spending balance when the bank supplies one. The result is available during the current MCP session.

Use [app-code sign-in](installation.md#app-code-transaction-retrieval) when you need a snapshot of recent transactions. Open the local form from the MCP and enter your details directly there. The saved receipt shows the number of records and `has_more`, which indicates whether the bank has additional pages. Search the snapshot offline with `abnamro_soft_token_transactions`.

Use `abnamro_compare_snapshot_to_archive` with a `snapshot_id` to compare that capture against saved CAMT.053 bookings. It groups both sources by booking date, currency and signed amount and returns source locations for each candidate. Multiple rows in either source make a group ambiguous. Overlapping exports can contribute extra archive rows, so pass `file_ids` to select the relevant exports. Older captures report `suffix_only` because they store only the last four digits for account matching. Choose one account's files if the archive has a suffix collision.

A single candidate is an exact match on the three comparison fields. Use the source records to confirm the transaction identity. A group without a candidate means that combination was absent from the selected bookings. `archive_date_coverage` reports whether a selected bank-declared statement period covers the booking date, whether it falls outside the available periods, or whether the selected statements supply no usable period. `no_candidate_coverage` counts each of those outcomes across the comparison. Check `has_more`, `clear_cache_requested` and `bank_amount_search` to interpret the app-code coverage. The tool excludes snapshots' rows without a booking date and those with an unconfirmed status. [Wiki mutation fields](https://github.com/kinnay/ABN-Amro/wiki/Mutations-Service#mutation)

`export_selection_covers_date` shows whether a saved Chrome export selection covers that booking date. A usable receipt must have passed its file integrity check, and its archived bookings must all be dated inside the selected range. A missing value means no usable export receipt was available. This evidence describes the selected export range. `no_candidate_groups_in_export_selection` counts missing matches within those ranges.
