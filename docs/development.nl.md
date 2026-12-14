# Ontwikkeling en browsergedrag

[English](development.md)

## Indeling van de broncode

| Bestand of map | Verantwoordelijkheid |
| --- | --- |
| `src/abnamro_mcp/server.py` | MCP-start, gedeelde instructies en levensduur van de sessie. |
| `src/abnamro_mcp/tools/` | Registratie van tools voor browser, archief, mutaties en appcode. |
| `src/abnamro_mcp/models/` | Getypeerde modellen voor sessies, afschriften, aansluiting, betalingen en snapshots. |
| `src/abnamro_mcp/login.py` | Browsersessie, rekeningselectie en coördinatie van live-opdrachten. |
| `src/abnamro_mcp/exports.py`, `live_balances.py`, `payment_status.py`, `transfers.py` | Afzonderlijke browserwerkwijzen. |
| `src/abnamro_mcp/camt053.py`, `statements.py` | CAMT.053-XML verwerken en bronbestanden valideren en bewaren. |
| `src/abnamro_mcp/closing_balances.py`, `reconciliation.py`, `pdf_statements.py` | Offline eindsaldi, aansluitingen en zoeken in PDF-tekst. |
| `src/abnamro_mcp/soft_token*.py`, `app_code_client.py`, `app_code_challenge.py` | Lokale appcode-invoer, privéopslag van snapshots, HTTPS-sessie en challengeverwerking. |
| `helpers/soft-token/` | Rust-referentieclient om appcodegedrag te vergelijken. |

## Testen en pakketten bouwen

```sh
uv sync --locked --extra browser
uv run --locked --extra browser pytest -q
uv run --locked ruff check src tests
uv run --locked ruff format --check src tests
uv build
```

De browsertests onderscheppen bankaanvragen en geven synthetische antwoorden. Ze gebruiken Google Chrome als die is geïnstalleerd. Controleer livegedrag afzonderlijk na een aanmelding die je zelf bevestigt. Open de kaart, lees de rekeninglijst, het saldo en lopende en afgekeurde betalingen. Download voor een CAMT.053-controle een korte periode en lees het opgeslagen bestands-ID terug. Gebruik synthetische testgegevens voor het lege betaalformulier. Open het echte controlescherm van de bank alleen bij een bewuste betaalopdracht.

De appcodetests genereren een RSA-sleutel voor een gesimuleerde challenge. Ze testen ook paginering, snapshotopslag en fouten. De Python-client gebruikt de openbare protocolbeschrijving en het waargenomen gedrag van `abna-rs` als referentie. Bouw de Rust-helper als je de twee implementaties lokaal wilt vergelijken.

```sh
cargo test --locked --manifest-path helpers/soft-token/Cargo.toml
cargo install --locked --path helpers/soft-token --root ~/.local/share/abnamro-mcp
uv run --locked abnamro-mcp soft-token-fetch --helper ~/.local/share/abnamro-mcp/bin/abnamro-soft-token
```

Python en Rust gebruiken dezelfde synthetische fixture, `tests/fixtures/mutation_pages.json`, voor paginering, cache-reset en gedeelde transactievelden. De vastgezette Rust-crate `abna` leest bedragen als floating point en laat boekdatum en saldo na mutatie weg. De Python-client bewaart bedragen als decimalen en bewaart de extra velden. Vergelijk bij een livecontrole het aantal regels, de laatste rekeningcijfers en tijdstempels over dezelfde periode. [Onofficiële Authorization Service](https://github.com/kinnay/ABN-Amro/wiki/Authorization-Service) · [Mutatiemodel van abna-rs](https://github.com/djc/abna-rs/blob/main/src/lib.rs)

## Wat de MCP bij de bank leest

| Werkwijze | Waargenomen bron |
| --- | --- |
| Live saldo | Products vraagt `GET /my-abnamro/apis/account-balances/v3/` op. Voor het passende contract leest de parser `amount`, `spendingBalance`, `sumOfReservations` en `currencyCode`. |
| Betaalstatus | De pagina met lopende en afgekeurde betalingen gebruikt `GET /paymentinstructions/single`. De MCP wacht op een reactie voor de gekozen rekening en beide statussen, `INPROGRESS` en `REJECTED`. |
| Betaalconcept | De MCP controleert de geselecteerde rekening en conceptvelden op het binnenlandse betaalformulier. De rekeninghouder gaat verder en geeft akkoord in Chrome. |
| CAMT.053 downloaden | De MCP kiest het CAMT.053-formaat en de gevraagde periode op de downloadpagina. Het bestand wordt met de gekozen rekening vergeleken. |
| Mutaties met appcode | De client meldt aan met een appcodechallenge en leest `GET /mutations/{iban}` met de pagineringscursor. |

Een aangemelde Chrome-controle gaf HTTP 200 en contractinformatie op `GET /contracts`. De saldotool observeert de actuele Products-reactie in het Chrome-venster van de MCP. [Onofficiële Accounts Service](https://github.com/kinnay/ABN-Amro/wiki/Accounts-Service)

ABN AMRO heeft afzonderlijke integraties voor [Business Account Insight](https://developer.abnamro.com/api-products/business-account-insight/overview) en [PSD2 Account Information](https://developer.abnamro.com/api-products/account-information-psd2/tutorial). Zie [endpointdekking](endpoint-coverage.nl.md) voor de uitgevoerde controles per aanmeldmethode.

## Een browserwijziging vastleggen met een HAR

1. Meld aan in Chrome, open DevTools en kies **Network**.
2. Wis het netwerklog na aanmelding. Herhaal alleen de specifieke leesactie of open het betreffende formulier.
3. Kies **Export HAR (sanitized)** en sla het bestand op in een besloten map buiten de checkout. URL’s en antwoorden kunnen nog steeds rekeninggegevens bevatten.
4. Voer `uv run --locked abnamro-mcp har-summary /path/to/capture.har` uit. Deel de gefilterde samenvatting van methoden, routes, statuscodes en MIME-typen of maak een synthetische fixture. Verwijder de opname zodra je haar niet meer nodig hebt.

Gebruik fictieve waarden in fixtures, issues en documentatie. Bewaar sessiedata, ruwe HAR’s en echte afschriften buiten de checkout. [Chrome DevTools-handleiding voor HAR](https://developer.chrome.com/docs/devtools/network/reference/#save-as-har)
