# Installatie en aanmelden

[English](installation.md)

Gebruik het [installatiecommando in de README](../README.nl.md#codex-plugin-installeren) voor de gepubliceerde plugin op macOS of Linux. Voor een live sessie heb je Google Chrome en een grafische desktop nodig. Voer de checkoutcommando’s hieronder uit met Python 3.11 of nieuwer en `uv`.

## Codex-plugin

Gebruik dit commando om de plugin voor ontwikkeling vanuit een checkout te installeren.

```sh
./install.sh --codex-plugin
```

Dit registreert een lokale marketplace en installeert **ABN AMRO**. Laat de checkout op dezelfde plek staan. Codex gebruikt de Python-omgeving die de installer daar maakt. Open na installatie of update een nieuwe Codex-chat en open **ABN AMRO** vanuit de plugin. Voer voor een update hetzelfde installatiecommando uit nadat je de checkout hebt bijgewerkt. `abnamro_server_info` toont de versie die de chat heeft geladen. `uv run --locked abnamro-mcp --version` toont welke versie een nieuw proces start.

De kaart opent Internet Bankieren in zichtbaar Chrome. Scan de QR-code met de ABN AMRO-app en bevestig op je telefoon. Kies **Verder in Chrome** om terug te gaan naar de bankpagina. Kies voor archivering **Mutaties downloaden**, selecteer je rekening en periode en klik op **Download en importeer**. Met **Uitloggen** sluit je de tijdelijke Chrome-sessie. De kaart toont of uitloggen bij de bank bevestigd kon worden.

Verschijnt de ingebouwde kaart niet? Roep `abnamro_local_login_card` aan vanuit de MCP-verbinding waarmee je de banktools wilt gebruiken. Open de privékoppeling op de computer waarop de MCP draait. Die kaart en de tools gebruiken dezelfde browsersessie. De koppeling verloopt wanneer de MCP-server stopt.

Met `uv run --locked --extra browser abnamro-mcp card` start je de kaart zonder MCP-client. Open de lokale URL uit de terminal en laat het proces draaien.

**Sessie automatisch verlengen zolang deze kaart open is** kun je aanvinken vóór het aanmelden. De optie staat standaard uit en gaat pas in na een geslaagde aanmelding. Zolang de kaart periodiek bereikbaar blijft, controleert de MCP de bankmelding in Chrome. Sluit de kaart of zet het vinkje uit om te stoppen. Als de afsluitmelding uitblijft, vervalt de toestemming 150 seconden na het laatste signaal. De kaart toont het tijdstip waarop de melding verdween en de sessie nog actief was. `abnamro_continue_session` controleert ook op **Doorgaan** of **Continue**, inclusief de waarschuwing **U wordt bijna uitgelogd**. Bij een verlopen banksessie bevestig je opnieuw in de app.

## Andere MCP-clients

```sh
uv sync --locked --extra browser
```

Registreer het absolute pad naar `.venv/bin/abnamro-mcp` als lokale stdio-server met het argument `serve`. Voor een losse MCP-registratie in Codex op macOS of Linux kun je `./install.sh --mcp` gebruiken.

Gebruik één MCP-verbinding voor Chrome, de rekeninglijst en live banktools. Een andere MCP-verbinding of een los gestarte kaart gebruikt een eigen sessie. Verbindingen kunnen wel hetzelfde lokale archief gebruiken als ze naar dezelfde gegevensmap verwijzen.

## Windows

De ondersteuning is experimenteel. Voer dit vanuit de checkout uit in PowerShell met Python 3.11+, `uv` en de Codex CLI.

```powershell
uv sync --locked --extra browser
$server = (Resolve-Path .\.venv\Scripts\abnamro-mcp.exe).Path
codex mcp add abnamro -- $server serve
```

Dit registreert de losse MCP-server. Open de browserkaart via `abnamro_local_login_card` vanuit diezelfde verbinding. De plugininstaller draait op macOS en Linux. De volledige route van QR-aanmelding in Chrome tot het downloaden van een afschrift is op Windows nog niet getest. [Ondersteunde uv-platforms](https://docs.astral.sh/uv/reference/platforms/) · [Playwright-systeemeisen](https://playwright.dev/python/docs/intro#system-requirements)

Afschriften opslaan en snapshots lezen steunt op Unix-bestandsrechten. Voor betrouwbare privéopslag op Windows moet de MCP de Windows-toegangsrechten controleren. Appcodes bewaren of automatisch hergebruiken werkt via macOS Sleutelhanger. [Python over bestandsrechten op Windows](https://docs.python.org/3/library/os.html#os.chmod)

## Downloaden en importeren via de terminal

```sh
uv run --locked --extra browser abnamro-mcp browse
uv run --locked abnamro-mcp import ~/Downloads/statement.zip
```

`browse` houdt Chrome open voor meerdere downloads. Kies in de bankomgeving een rekening, periode en CAMT.053. `download` wacht op één afschrift en sluit daarna zijn venster. Met `--wait SECONDS` kun je tot 600 seconden wachten. De browser gebruikt een tijdelijke sessie en de MCP bewaart de inloggegevens en sessiecookies niet. [Downloadinstructies van ABN AMRO](https://www.abnamro.nl/nl/zakelijk/internet-bankieren/bestanden-downloaden.html)

## Recente mutaties ophalen met de appcode

```sh
uv run --locked --extra browser abnamro-mcp soft-token-login
```

Kies **Inloggen met app-code** op de kaart. Vul je ABN AMRO-IBAN, pasnummer en vijfcijferige appcode in op het lokale formulier. Na aanmelding kies je **Mutaties ophalen** voor een snapshot of **Verder zonder import** om de sessie te beëindigen. De appcode-aanmelding gebruikt een eigen kortdurende banksessie. De inloggegevens komen niet in het MCP-protocol, de chat of je shellgeschiedenis.

De CLI en een rechtstreekse aanroep van `abnamro_open_soft_token_login` importeren standaard na het aanmelden. Geef `choose_after_login=true` mee om dezelfde keuze te krijgen als op de kaart. Volg de voortgang met `abnamro_soft_token_login_status`.

Per inzending doet de client één inlogpoging. Sessiecookies blijven tijdens het ophalen in het werkgeheugen. Gebruik bij een vergeten code de instructies van de bank. De USB Security Key heeft een eigen pincode en aanmeldprocedure. [ABN AMRO-app activeren](https://www.abnamro.nl/nl/prive/internet-en-mobiel/abn-amro-app/help/abn-amro-app-activeren.html) · [Hulp bij de USB Security Key](https://www.abnamro.nl/nl/prive/internet-en-mobiel/internet-bankieren/inloggen/security-key/security-key-hulp.html)

### Appcode bewaren en hergebruiken op macOS

1. Kies eenmalig invoeren, bewaren na het aanmelden of bewaarde gegevens gebruiken. In clients zonder bevestigingsvenster staan die keuzes op het lokale formulier.
2. Vink voor bewaren **Bewaar mijn IBAN, pasnummer en app-code na het inloggen in macOS Sleutelhanger** aan. Het vakje staat standaard uit. Het formulier bevestigt de opslag nadat de banklezing is gelukt.
3. Voeg een profiel toe door het bijbehorende IBAN, pasnummer en appcode in te voeren en opnieuw het vakje aan te vinken. Bestaande profielen blijven beschikbaar.
4. Kies bij een volgende aanmelding **Bewaarde profielen tonen** en selecteer het gewenste profiel aan de hand van de afgeschermde rekening- en pasgegevens. Klik op **Bevestig en gebruik bewaarde gegevens**. macOS kan om toegang tot de sleutelhanger vragen.
5. Kies **Vergeet bewaarde gegevens** en bevestig met **Verwijder uit Sleutelhanger** om een profiel te verwijderen. Je afschriften en snapshots blijven beschikbaar.

Wil je een profiel als standaard gebruiken? Kies **Inloggen met app-code**, selecteer het profiel, vink **Gebruik mijn bewaarde app-code voortaan standaard bij Inloggen** aan, stel de rechten in en rond de aanmelding af. Bij een volgend bezoek opent de hoofdknop het formulier met dat profiel. De kaart toont de gekozen rechten en biedt afzonderlijk **Inloggen met QR**. Via **App-code-instellingen** wijzig je het standaardprofiel en de rechten of schakel je deze optie uit.

Je kunt voor een sessie met het standaardprofiel afzonderlijk toestaan om rekeningdata te lezen en mutaties lokaal op te slaan, bewaarde betaalmodellen mee te nemen of alleen-lezen diagnose van bankroutes uit te voeren. Aanmelden op zichzelf start geen import of diagnose. Betaalconcepten maak je afzonderlijk in Chrome. De rekeninghouder bevestigt de betaling bij de bank.

ABN AMRO koppelt de appcode aan een appprofiel, dat meerdere rekeningen kan tonen. De MCP onderscheidt bewaarde profielen op IBAN en pasnummer. Kies na het aanmelden **Andere rekening kiezen** om een andere beschikbare betaal- of spaarrekening te importeren. De rekening uit het aanmeldformulier is vooraf geselecteerd. [Meerdere ABN AMRO-app-profielen](https://www.abnamro.nl/nl/prive/service-en-contact/index/path-detail/Internet-Bankieren-en-app/ABN-AMRO-app/De-app-voor-het-eerst-gebruiken/Inloggen-met-meer-dan-%C3%A9%C3%A9n-profiel.html) · [Zakelijke profielen](https://www.abnamro.nl/nl/zakelijk/abn-amro-app/zakelijk-profiel.html)

De MCP bewaart de profielen onder `abnamro-mcp.app-code` in macOS Sleutelhanger. Wanneer je opnieuw hetzelfde IBAN en pasnummer opslaat, werkt de MCP het bestaande profiel bij. Ook een eerder bewaarde enkele aanmelding blijft bereikbaar. Verwijder de dienstvermelding in Sleutelhangertoegang om alle profielen te vergeten. De inloggegevens blijven buiten het archief, de MCP-antwoorden en logs. Het formulier biedt op andere platforms eenmalige invoer aan.

Mutaties komen in de privémap `soft-token` naast `statements`. Nieuwe snapshots gebruiken intern het tiencijferige rekeningnummer om bronnen te koppelen. De CLI toont het snapshot-ID, de laatste vier cijfers en het aantal regels. Gebruik `abnamro_list_soft_token_snapshots` en `abnamro_soft_token_transactions` om offline te lezen. Standaard gaat het om één bankpagina. Met `--pages` kun je maximaal tien pagina’s ophalen. Bij `has_more=true` zijn nog pagina’s beschikbaar. Voor CAMT.053-exports en betaalconcepten gebruik je Chrome.

## Chrome-diagnose

| Symptoom | Controle |
| --- | --- |
| Chrome opent zonder QR-code | Controleer de banktab op een aanmeld- of foutpagina. Gebruik **Toon Chrome** om het venster van de MCP vooraan te zetten. |
| Chrome is ingelogd, maar een tool vraagt opnieuw om aanmelding | Open de kaart met `abnamro_local_login_card` vanuit de bedoelde MCP-verbinding. Een andere verbinding, de losse terminalkaart en je gewone Chrome-profiel hebben een eigen sessie. |
| De sessie is verlopen | Kies **Opnieuw inloggen**, scan de nieuwe QR-code en vernieuw de rekeninglijst. |
| De kaart blijft op **Status controleren** | Kies **Open bankpagina opnieuw**. Gebruik in een client zonder kaart `retry_checking: true` bij `abnamro_open_login`. |
| Chrome downloadt het bestand, maar de import mislukt | Controleer CAMT.053 en de geselecteerde rekening. Deel grote periodes op. |
| Een nieuwe tool ontbreekt in Codex | Vergelijk de lokale `abnamro-mcp --version` met `abnamro_server_info` in die chat en open een nieuwe chat met de plugin ingeschakeld. |

`browse --trace` schrijft gefilterde routemetadata naar een lokaal privébestand in JSONL-formaat. Gebruik `uv run --locked abnamro-mcp har-summary /path/to/capture.har` voor een bestaande Chrome-opname. Ook de opgeschoonde Chrome-export kan bankgegevens in URL’s en antwoorden bevatten. Deel alleen de samenvatting.

Beide samenvattingen herkennen `GET /paymentinstructions/single`. `payment_statuses` verschijnt alleen bij herkende statuswaarden. Daarmee kun je de aanvraag voor **Toekomst** met `SCHEDULED` onderscheiden van lopende en afgekeurde betalingen. Rekeningnummers en overige querywaarden zijn weggelaten. [Chrome DevTools-handleiding voor HAR](https://developer.chrome.com/docs/devtools/network/reference/#save-as-har)

## CLI-overzicht

Gebruik `uv run --locked abnamro-mcp --help` voor de volledige opties. Zet voor browsercommando’s `--extra browser` vóór `abnamro-mcp`.

| Commando | Functie |
| --- | --- |
| `serve` | Start de lokale stdio-server. Met de browser-extra zijn de live Chrome-tools beschikbaar. |
| `card` | Start de aanmeld- en exportkaart op een besloten lokale URL. |
| `browse [--trace]` | Open Chrome voor herhaalde handmatige exports en archiveer geldige CAMT.053-downloads. |
| `download [--wait SECONDS]` | Wacht op één handmatige CAMT.053-download. Standaard 300 seconden, bereik 30 tot 600. |
| `import PATH` | Valideer en archiveer CAMT.053-XML of een ZIP met uitsluitend XML. |
| `soft-token-login [--pages N] [--payment-models] [--endpoint-probe SCOPE]` | Open het appcodeformulier en bewaar een snapshot. Gebruik `core` of `extended` voor een routerapport. |
| `soft-token-fetch [--pages N] [--payment-models] [--endpoint-probe SCOPE] [--helper PATH]` | Voer gegevens lokaal in via de terminal. Met `--helper` kies je de Rust-referentieclient voor mutaties. |
| `har-summary PATH` | Vat methoden, routes, statussen en contenttypes van een lokale Chrome-HAR samen. |
| `check-endpoints --method chrome\|app-code\|both [--extended]` | Rapporteer alleen-lezen routechecks zonder bankrecords. `chrome` vereist `--account-last-four`. `both` vraagt beide aanmeldingen en vergelijkt dezelfde rekening. |

Gebruik `--data-dir PATH` vóór het commando om een andere CAMT.053-map te kiezen. Voor een MCP-client zet je `ABNAMRO_MCP_DATA_DIR`. De standaardmap is `~/.local/share/abnamro-mcp/statements`. De mappen `pdf-statements`, `soft-token` en `traces` liggen naast de ingestelde CAMT.053-map.

Zie [bankieren en boekhouden](workflows.nl.md) voor de werkwijzen en [MCP-tools](tools.nl.md) voor zoeken en controleren.
