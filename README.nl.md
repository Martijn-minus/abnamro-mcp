# ABN AMRO MCP

[English](README.md) · **Nederlands** · [PyPI](https://pypi.org/project/abnamro-mcp/)

Onofficiële lokale Codex-plugin en MCP-server voor ABN AMRO Internet Bankieren.

## Wat kun je ermee?

- Meld aan met een QR-code in zichtbaar Chrome en download via de Codex-kaart CAMT.053-afschriften voor de gekozen rekening en periode.
- Doorzoek opgeslagen mutaties offline, tel inkomsten en uitgaven op, controleer de aansluiting van afschriftsaldi en zoek tekst in gearchiveerde pdf’s.
- Bekijk actuele saldi, recente mutaties en lopende of afgekeurde betalingen. Bereid betaalconcepten voor die je zelf controleert en autoriseert in Internet Bankieren.

## Installeren met een AI-assistent

Plak dit in Codex of een andere assistent met lokale terminaltoegang.

```text
Installeer de ABN AMRO MCP vanuit deze checkout als lokale Codex-plugin.
Volg de README en controleer of Codex de ABN AMRO-kaart kan laden.
Ik bevestig de QR-aanmelding zelf in de ABN AMRO-app.
```

## Installeren vanuit een terminal

**Codex-plugin** (macOS of Linux, met Codex, `uv` en Google Chrome)

```sh
./install.sh --codex-plugin
```

**CLI en losse MCP-server via PyPI**

```sh
uv tool install "abnamro-mcp[browser]"
```

Start `abnamro-mcp card` voor de kaart in de browser of registreer `abnamro-mcp serve` als [lokale stdio-server](docs/installation.nl.md#andere-mcp-clients). Gebruik de installer hierboven vanuit de checkout voor de geïntegreerde Codex-plugin.

## Windows (experimenteel)

Met Python 3.11+ en `uv` kun je de MCP-server handmatig registreren in Codex. Gebruik `.venv\Scripts\abnamro-mcp.exe` met het argument `serve`. De plugininstaller is gemaakt voor macOS en Linux. De volledige route van QR-aanmelding in Chrome tot het downloaden van een afschrift is op Windows nog niet getest. Het lokaal opslaan van afschriften en lezen van snapshots vereist Windows-specifieke toegangscontroles. Appcodes bewaren en automatisch hergebruiken werkt nu alleen via macOS Sleutelhanger.

Zie [Windows installeren](docs/installation.nl.md#windows) voor de PowerShell-commando’s en beperkingen.

## Aanmelden en beginnen

1. Open **ABN AMRO** vanuit de Codex-plugin of vraag Codex de ABN AMRO-kaart te openen.
2. Klik op **Inloggen bij ABN AMRO**, scan in Chrome de QR-code met de ABN AMRO-app en bevestig op je telefoon.
3. Ga terug naar de kaart, kies een rekening en periode en klik op **Download en importeer**.
4. Kijk in de importbevestiging hoeveel afschriften en mutaties lokaal zijn opgeslagen.

## Documentatie

- [Installatie, aanmelden en Chrome-diagnose](docs/installation.nl.md)
- [Bankieren en boekhouden met de MCP](docs/workflows.nl.md)
- [MCP-tools en lokaal archief](docs/tools.nl.md)
- [Ontwikkeling, tests en browsergedrag](docs/development.nl.md)
- [Gecontroleerde endpoints per inlogmethode](docs/endpoint-coverage.nl.md)
- [TODO en releasechecklist](TODO.md)
- [Onofficiële ABN AMRO API-wiki](https://github.com/kinnay/ABN-Amro/wiki/API-Overview)
- [MIT-licentie](LICENSE)
