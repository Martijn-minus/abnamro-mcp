# Installation and sign-in

[Nederlands](installation.nl.md)

Use the [one-line installer](../README.md#install-the-codex-plugin) to install the published plugin on macOS or Linux. Live browser access requires Google Chrome and a local graphical session. Run the checkout commands below with Python 3.11 or later and `uv`.

## Codex plugin

To install from a checkout for development, run the following command.

```sh
./install.sh --codex-plugin
```

This registers a local marketplace and installs **ABN AMRO**. Keep the checkout in place so Codex can run the Python environment that the installer prepares. A new Codex chat can discover the updated plugin catalog. Open **ABN AMRO** from the plugin or ask Codex to show the card.

Run the same installer to update the local plugin after updating the checkout. Use `abnamro_server_info` in the chat to see the version that process loaded. From a terminal, `uv run --locked abnamro-mcp --version` shows the version available to a newly started local process.

The card opens Internet Banking in visible Chrome. Scan its QR code with the ABN AMRO app and confirm on your phone. Choose **Verder in Chrome** to return to the bank page. To archive transactions, choose **Mutaties downloaden**, select an account and period, then choose **Download en importeer**. Choose **Uitloggen** when you are done, including after an export. The card closes its temporary Chrome session and shows whether it could confirm sign-out at the bank.

If the embedded card is unavailable, call `abnamro_local_login_card` in the same MCP connection you intend to use for live tasks. Open the private link on the computer running the MCP and start sign-in from that page. The card shares the MCP connection's browser session. Keep the link private. It stops working when that MCP server closes.

To use the card without an MCP connection, run `uv run --locked --extra browser abnamro-mcp card` and open the local URL it prints. Keep the command running while using the card.

You can enable **Sessie automatisch verlengen zolang deze kaart open is** before signing in. The option starts unchecked and takes effect once the bank session is active. The MCP checks Chrome for the bank's warning while the opted-in card sends updates. Uncheck the option or close the card to stop automatic checks. If the card cannot report that it closed, its permission expires within 150 seconds of the last update. The card shows the time when the warning cleared and Chrome was still signed in. The standalone MCP tool `abnamro_continue_session` checks for the bank's **Continue** or **Doorgaan** button, including the Dutch **U wordt bijna uitgelogd** dialog. An expired bank session requires fresh confirmation in the ABN AMRO app.

## Other MCP clients

```sh
uv sync --locked --extra browser
```

Register a local stdio server with the command `.venv/bin/abnamro-mcp` resolved against this checkout and the argument `serve`. To register a standalone server in Codex, run `./install.sh --mcp`.

Use the same server for opening Chrome, listing accounts, and calling live tools. A card opened with `abnamro_local_login_card` uses that server's session. Separate MCP connections and the terminal-only card each start their own session. They use the same local archive when configured with the same data directory.

## Windows

Windows support is experimental. Run these PowerShell commands from the checkout with Python 3.11+, `uv`, and the Codex CLI.

```powershell
uv sync --locked --extra browser
$server = (Resolve-Path .\.venv\Scripts\abnamro-mcp.exe).Path
codex mcp add abnamro -- $server serve
```

This registers the stdio server. Use `abnamro_local_login_card` to open the browser card from the same MCP connection. The plugin installer targets macOS and Linux. Windows QR sign-in in Chrome and the statement download have yet to be verified together. [uv platform support](https://docs.astral.sh/uv/reference/platforms/) · [Playwright system requirements](https://playwright.dev/python/docs/intro#system-requirements)

Archive writes and snapshot reads rely on Unix permission checks. Reliable private storage on native Windows needs support for Windows access-control lists. Saving app-code details uses macOS Keychain. [Python file permissions on Windows](https://docs.python.org/3/library/os.html#os.chmod)

## Terminal downloads and imports

```sh
uv run --locked --extra browser abnamro-mcp browse
uv run --locked abnamro-mcp import ~/Downloads/statement.zip
```

`browse` keeps Chrome open for multiple downloads. Choose an account, date range and CAMT.053 in the bank portal. The `download` command waits for one export, then closes its window. Use `--wait SECONDS` to allow up to 600 seconds. The browser uses a temporary session and the MCP does not save credentials or session cookies.

[ABN AMRO download instructions](https://www.abnamro.nl/nl/zakelijk/internet-bankieren/bestanden-downloaden.html)

## App-code transaction retrieval

Use the app-code sign-in to fetch recent transactions through the Python client bundled with the MCP.

```sh
uv run --locked --extra browser abnamro-mcp soft-token-login
```

Choose **Inloggen met app-code** on the card. Enter your ABN AMRO IBAN, your debit card's **pasnummer**, and your five-digit ABN AMRO app code in the local form. After signing in, choose **Mutaties ophalen** to save a snapshot or **Verder zonder import** to end that session and return to Codex. The app-code flow uses its own short-lived bank session. Credentials stay outside the MCP protocol, chat and shell history.

The CLI commands and direct `abnamro_open_soft_token_login` calls import recent transactions after sign-in by default. Pass `choose_after_login=true` to the MCP tool to show the same choice as the card. Use `abnamro_soft_token_login_status` to check progress.

The client makes one login attempt per submission. Session cookies stay in memory for the retrieval. If you have forgotten the identification code, follow the bank's app instructions. The USB Security Key uses its own PIN and sign-in flow. [ABN AMRO app instructions](https://www.abnamro.nl/nl/prive/internet-en-mobiel/abn-amro-app/help/abn-amro-app-activeren.html) · [USB Security Key help](https://www.abnamro.nl/nl/prive/internet-en-mobiel/internet-bankieren/inloggen/security-key/security-key-hulp.html)

### Remember or reuse app-code details on macOS

1. Choose one-time entry, save after sign-in, or use saved details when your MCP client asks. Clients without a confirmation dialog show the choices in the local browser form.
2. To save, enter the details in the local form and tick **Bewaar mijn IBAN, pasnummer en app-code na het inloggen in macOS Sleutelhanger**. The box is off when the form opens. After a successful bank read, the form confirms that Keychain saved the details.
3. To add another profile, enter its IBAN, card number and app code and tick the same box. Existing profiles remain available.
4. On a later sign-in, choose **Bewaarde profielen tonen** and select the intended profile by the masked account and card digits. Choose **Bevestig en gebruik bewaarde gegevens**. macOS can ask you to unlock or grant access to Keychain.
5. To remove a profile, select it and choose **Vergeet bewaarde gegevens**, then **Verwijder uit Sleutelhanger**. Saved statements and transaction snapshots remain available.

To make a profile the default, open **Inloggen met app-code**, select the profile, tick **Gebruik mijn bewaarde app-code voortaan standaard bij Inloggen**, select the permissions, then complete that sign-in. On later visits, one press of the card's main sign-in button opens the local form and uses that profile. The card shows the enabled permissions and offers **Inloggen met QR** as a separate sign-in option. Open **App-code-instellingen** to select another profile manually, change the default or its permissions, or turn off the default.

The permissions apply to actions in a session started with the default sign-in. You can allow the following actions individually.

- Read account data and save recent transactions in the local snapshot archive.
- Include saved payment models when importing transactions.
- Run read-only bank route diagnostics and return the technical report.

Choose the action after signing in. The default login by itself starts no transaction import or diagnostics. Drafting a transfer happens separately in Chrome and the account holder authorizes it at the bank.

ABN AMRO assigns an identification code to each app profile. A profile can show multiple accounts. The MCP identifies each saved sign-in by its IBAN and card number. After signing in through the card, choose **Andere rekening kiezen** to list additional eligible payment and savings accounts from that sign-in. Choose the account before importing mutations. The sign-in account is selected initially. [ABN AMRO app profiles](https://www.abnamro.nl/nl/prive/service-en-contact/index/path-detail/Internet-Bankieren-en-app/ABN-AMRO-app/De-app-voor-het-eerst-gebruiken/Inloggen-met-meer-dan-%C3%A9%C3%A9n-profiel.html) · [ABN AMRO business profiles and account overview](https://www.abnamro.nl/nl/zakelijk/abn-amro-app/zakelijk-profiel.html)

The MCP stores the profiles under `abnamro-mcp.app-code` in macOS Keychain. Saving the same IBAN and card number updates that profile. An existing single saved sign-in remains accessible as a profile. You can remove all saved sign-ins by deleting the service entry in Keychain Access. The archive, MCP responses, and logs contain neither the app code nor the stored credential record. Other platforms continue to support one-time entry.

The command saves the transactions under the private `soft-token` directory next to `statements`. New snapshots include the selected account's ten-digit number for matching with other bank data. The CLI and MCP show only its last four digits from the snapshot metadata. The CLI prints the snapshot ID, masked account and number of records. Use `abnamro_list_soft_token_snapshots` and `abnamro_soft_token_transactions` in the MCP to read the snapshot offline. The default is one bank page. Use `--pages` for up to ten. If `has_more` is true, the snapshot contains only part of the bank's result. Use Chrome for CAMT.053 exports and preparing transfers.

## Chrome diagnostics

| Symptom | Check |
| --- | --- |
| Chrome opens but the QR code is missing | Check the visible bank tab for an ABN AMRO login or error page. Use **Toon Chrome** to bring the MCP's window forward. |
| Chrome is signed in but a tool asks you to sign in | Open the card with `abnamro_local_login_card` from the MCP connection you want to use. Windows opened by another MCP connection, the terminal-only card, or a regular Chrome profile have their own sessions. |
| The bank session expired | Choose **Opnieuw inloggen** and scan the new QR code. Refresh the account list before using a live tool. |
| The card stays at **Status controleren** | Choose **Open bankpagina opnieuw** to reload the bank's own sign-in entry point. In a client without cards, pass `retry_checking: true` to `abnamro_open_login`. |
| A download succeeds in Chrome but import fails | Check that the selected format is CAMT.053 and the file belongs to the intended account. Split large periods into smaller downloads. |
| A new tool is missing from Codex | Compare the local `abnamro-mcp --version` with `abnamro_server_info` in that chat. Open a fresh Codex chat with the local plugin enabled to load the updated tool catalog. |

Run `browse --trace` to write redacted route metadata to a private local JSONL file. To inspect an existing Chrome capture, run `uv run --locked abnamro-mcp har-summary /path/to/capture.har`. Chrome's sanitized HAR export can still contain bank data in response bodies and URLs. Share only the output of `har-summary`.

Both outputs identify the known `GET /paymentinstructions/single` route and show `payment_statuses` when it contains only the observed status values. This makes the **Future** request with `SCHEDULED` distinguishable from the pending and rejected request. Account numbers and other query values are omitted.

[Chrome DevTools HAR documentation](https://developer.chrome.com/docs/devtools/network/reference/#save-as-har)

## CLI reference

Run `uv run --locked abnamro-mcp --help` to see the CLI. Add `--extra browser` before `abnamro-mcp` when running a browser command.

| Command | Purpose |
| --- | --- |
| `serve` | Start the MCP over local stdio. The browser extra enables live Chrome tools. |
| `card` | Serve the login and export card on a private loopback URL. |
| `browse [--trace]` | Open Chrome for repeated manual CAMT.053 exports and archive each valid download. |
| `download [--wait SECONDS]` | Wait for one manual CAMT.053 download. Default 300 seconds, range 30 to 600. |
| `import PATH` | Validate and archive a local CAMT.053 XML or XML-only ZIP. |
| `soft-token-login [--pages N] [--payment-models] [--endpoint-probe SCOPE]` | Open the local app-code form and save a transaction snapshot. `SCOPE` is `core` or `extended` when collecting a route report. |
| `soft-token-fetch [--pages N] [--payment-models] [--endpoint-probe SCOPE] [--helper PATH]` | Enter app-code details in the local terminal and save a transaction snapshot. `--helper` selects the Rust reference for transaction retrieval. |
| `har-summary PATH` | Summarize the methods, routes, statuses and content types in a local Chrome HAR. |
| `check-endpoints --method chrome\|app-code\|both [--extended]` | Check read-only bank routes and report status without bank records. `chrome` requires `--account-last-four`. `both` pairs the results for the same account and requires both app-code and visible Chrome sign-in. |

Place `--data-dir PATH` before the command to select a different CAMT.053 directory for that run. Use `ABNAMRO_MCP_DATA_DIR` to configure the directory for an MCP client. The default is `~/.local/share/abnamro-mcp/statements`. The `pdf-statements`, `soft-token`, and `traces` directories are siblings of the configured CAMT.053 directory.

See [banking and bookkeeping workflows](workflows.md) for live account data and [the tool reference](tools.md) for local search and audit.
