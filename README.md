# ABN AMRO MCP

**English** · [Nederlands](README.nl.md)

This unofficial local MCP imports CAMT.053 bank statements from ABN AMRO Internet Banking. Use the Codex card to select an account and period, download statements, and see the import result. The bank's QR sign-in opens in Google Chrome.

## Install with an AI assistant

Paste this into Codex or another assistant with local terminal access.

```text
Install the ABN AMRO MCP from this checkout as a local Codex plugin.
Follow the README and verify that Codex can load the ABN AMRO card.
I will confirm the QR login myself in the ABN AMRO app.
```

## Install from a terminal

**Codex plugin** (macOS or Linux, with Codex, `uv`, and Google Chrome)

```sh
./install.sh --codex-plugin
```

**Other MCP clients**

Use the [local stdio configuration](docs/installation.md#other-mcp-clients).

## Windows (experimental)

With Python 3.11+ and `uv`, you can register the server manually in Codex by pointing it at `.venv\Scripts\abnamro-mcp.exe` with the argument `serve`. The current plugin installer targets macOS and Linux. Chrome QR sign-in and statement download have yet to be verified together on Windows. Local archive and snapshot storage need Windows-specific access checks. Saving or automatically reusing an app code currently requires macOS Keychain.

See the [Windows setup](docs/installation.md#windows) for the PowerShell commands and limitations.

## Sign in and start

1. Open **ABN AMRO** from the Codex plugin or ask Codex to open the ABN AMRO card.
2. Select **Inloggen bij ABN AMRO**, scan the QR code in Chrome with the ABN AMRO app, and confirm on your phone.
3. Return to the card, choose an account and date range, and select **Download en importeer**.
4. Check the import receipt to see how many statements and transactions were saved locally.

## Documentation

- [Installation, sign-in, and Chrome diagnostics](docs/installation.md)
- [Banking and bookkeeping workflows](docs/workflows.md)
- [MCP tools and the local archive](docs/tools.md)
- [Development, testing, and browser behavior](docs/development.md)
- [Working, unavailable and unclear endpoints by sign-in method](docs/endpoint-coverage.md)
- [TODO and release checklist](TODO.md)
- [Unofficial ABN AMRO API wiki](https://github.com/kinnay/ABN-Amro/wiki/API-Overview)
- [MIT license](LICENSE)
