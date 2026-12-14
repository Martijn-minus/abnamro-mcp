# MCP-tools en lokaal archief

[English](tools.md)

Zie [bankieren en boekhouden](workflows.nl.md) voor voorbeelden en [installatie](installation.nl.md) voor de CLI en aanmeldopties.

## Browsersessie en bankhandelingen

| Tool | Functie |
| --- | --- |
| `abnamro_server_info` | Toon de draaiende MCP-versie en of de server als Codex-plugin is gestart. |
| `abnamro_login` | Open de ABN AMRO-kaart in Codex. |
| `abnamro_local_login_card` | Geef een besloten lokale link naar de kaart. Die kaart en de MCP-verbinding gebruiken dezelfde Chrome-sessie. |
| `abnamro_open_login` | Open de officiële bankpagina in zichtbaar Chrome of zet haar vooraan. |
| `abnamro_sign_out` | Log op verzoek uit via de bankpagina en sluit de tijdelijke browsersessie. De tool meldt of die het uitlogscherm zag. |
| `abnamro_login_status` | Toon aanmeldstatus, tijdstip van de laatste gecontroleerde sessieverlenging, laatste CAMT.053-aantallen en laatste PDF-ontvangstbevestiging. |
| `abnamro_open_pdf_download` | Open afschriften en jaaroverzichten bij de bank. Je kiest en downloadt het document. De MCP bewaart de originele PDF of ZIP met alleen PDF’s. |
| `abnamro_continue_session` | Bevestig een zichtbare inactiviteitsmelding één keer. `continued` betekent dat de waarschuwing verdween en de sessie actief bleef. |
| `abnamro_set_session_extension` | Verleng of trek de tijdelijke toestemming van de kaart in. Toestemming vervalt als de kaart zich niet meer meldt. |
| `abnamro_list_download_accounts` | Toon de afgeschermde rekeningen die beschikbaar zijn voor CAMT.053 in de actieve sessie. |
| `abnamro_live_balance` | Lees het actuele saldo voor de gekozen rekening. Toont indien beschikbaar bestedingsruimte en reserveringen, met het uitleestijdstip. |
| `abnamro_recent_transactions` | Lees één tot vijf recente bankpagina’s. `has_more` betekent dat oudere pagina’s beschikbaar zijn. |
| `abnamro_export_transactions` | Download en importeer CAMT.053 voor één rekening en periode. De geselecteerde periode en waargenomen boekdatums komen in een lokaal exportbewijs. |
| `abnamro_payment_status` | Lees lopende en afgekeurde betalingen voor de geselecteerde rekening, inclusief uitvoerdatum, bedrag en reden als de bank die geeft. |
| `abnamro_scheduled_payments` | Lees instructies met `SCHEDULED` uit het Chrome-overzicht **Toekomst**. |
| `abnamro_open_payment_schedule` | Open geplande of periodieke betalingen in zichtbaar Chrome. Een gecombineerd overzicht geeft `future_view_opened`. De lijst blijft in Internet Bankieren. |
| `abnamro_open_direct_debits` | Open **Incasso’s** voor de gekozen betaalrekening met de rubrieken die de bank aanbiedt. |
| `abnamro_direct_debit_instructions` | Lees afgekeurde en geplande instructies uit de respons van **Incasso’s**. Het resultaat vermeldt de zichtbare rubrieken en het aantal instructies in de bankrespons. |
| `abnamro_find_payment_evidence` | Zoek bewijs voor een verwachte betaling in CAMT.053, een appcodesnapshot of live Chrome. Gebruik bij uitgaande Chrome-betalingen `include_scheduled` of `include_direct_debits`. CAMT.053 kan ook retouren en tegenboekingen op basis van een exact kenmerk tonen. |
| `abnamro_payment_models` | Lees de eerste pagina met bewaarde betaalmodellen, aliassen en afgeschermde rekeningnummers. |
| `abnamro_probe_endpoints` | Voer alleen-lezen diagnose uit voor een Chrome-`account_id`. `extended=true` voegt routes, mutatiefilters en overzichten voor **Toekomst**, **Periodiek** en **Incasso’s** toe. |
| `abnamro_inspect_transfer_form` | Controleer in een tijdelijk tabblad de bronrekening, ontvangerbediening, lege toestand, valuta, land en uitvoering van het betaalformulier zonder gegevens in te vullen. |
| `abnamro_open_task_list` | Open de officiële **Takenlijst** zodat de rekeninghouder bewaarde opdrachten kan bekijken. |
| `abnamro_prepare_transfer` | Vul een leeg Nederlands EUR-betaalformulier in. De rekeninghouder controleert en autoriseert de opdracht in Chrome. |
| `abnamro_prepare_own_account_transfer` | Vul een EUR-concept tussen eigen rekeningen in als de bank die keuze aanbiedt. Controle en autorisatie vinden plaats in Chrome. |
| `abnamro_download_statement` | Open Chrome en importeer één handmatig gekozen CAMT.053-bestand. |

Gebruik het `account_id` uit `abnamro_list_download_accounts` in dezelfde serversessie. Geef bij `abnamro_export_transactions` ook `start_date` en `end_date` mee. `abnamro_live_balance` en `abnamro_payment_status` hebben genoeg aan het ID. Bij `abnamro_download_statement` loopt `wait_seconds` van 30 tot 600, standaard 180.

`abnamro_recent_transactions` leest maximaal 150 regels en rapporteert wanneer ze zijn opgehaald. `pages` staat standaard op 1. De optionele lokale `filters` zijn `start_date`, `end_date`, `date_basis`, `query`, `direction`, `amount`, `currency` en `mutation_codes`. Gebruik voor een volledig datumbereik een CAMT.053-export.

`bank_amount_search: {"amount": "12.34", "direction": "outgoing"}` zoekt bij de bank op exact bedrag en richting. Geef dit mee aan `abnamro_recent_transactions` of `abnamro_open_soft_token_login`. Gebruik een positief bedrag en `incoming` of `outgoing`. Het appcodeformulier toont de criteria vóór import. De MCP controleert alle regels tegen die criteria en `has_more` verwijst naar extra pagina’s binnen de bankzoekopdracht.

`abnamro_prepare_transfer` gebruikt een `request` met `account_id`, `recipient_name`, `recipient_iban` en `amount`. `description` en `payment_reference` zijn optioneel. Geef bedragen als decimale tekst door, bijvoorbeeld `"12.34"`. `review_in_chrome` bevestigt de conceptvelden. De definitieve controle en toestemming gebeuren op de bankpagina.

`abnamro_prepare_own_account_transfer` gebruikt `source_account_id`, `destination_account_id`, `amount` en optioneel `description`. Gebruik beide ID’s uit dezelfde sessie. De bestemmingsrekening moet met haar volledige IBAN herkenbaar zijn in het eigen-rekeningenmenu van de bronrekening. Rond het concept in Internet Bankieren af als de bank een ander formulier toont.

## Offline archief en aansluiting

| Tool | Functie |
| --- | --- |
| `abnamro_import_statement` | Importeer lokale CAMT.053-XML of ZIP. |
| `abnamro_list_statements` | Toon bewaarde exports en afschriftindices. |
| `abnamro_list_export_receipts` | Lees vastgelegde Chrome-selecties voor een `file_id`, inclusief selectieperiode, waargenomen boekdatums en eventuele boekdatums daarbuiten. |
| `abnamro_balances` | Lees gerapporteerde saldi, typecodes en afschriftdatums. |
| `abnamro_closing_balance_at_date` | Zoek een gerapporteerd boekhoudkundig eindsaldo per rekeningachtervoegsel en datum. Met `include_earlier` mag het laatst beschikbare saldo ouder zijn. Verschillen bevatten bronverwijzingen. |
| `abnamro_transactions` | Lees gepagineerde boekingen en filter op boekdatum, omschrijving of kenmerk en richting. |
| `abnamro_transaction_details` | Lees detailregels, bedragvelden en kenmerken voor `file_id`, `statement_index` en `entry_sequence`. Meldt bij een bundel of de detailbedragen op het totaal aansluiten. |
| `abnamro_search_transactions` | Zoek over geïmporteerde CAMT.053-bestanden, desgewenst op de laatste rekeningcijfers. Treffende regels verwijzen naar hun bron. Overlappende exports kunnen dezelfde regel bevatten. |
| `abnamro_search_pdf_statements` | Zoek in PDF’s of ZIP’s met alleen PDF’s in de besloten map `pdf-statements` (modus `0700`). Vereist Poppler met `pdftotext`. Elke treffer noemt de pagina. |
| `abnamro_transaction_totals` | Tel ontvangsten, uitgaven en netto bedragen per valuta binnen één afschrift op. |
| `abnamro_archive_transaction_totals` | Tel geboekte CAMT.053-mutaties over bestanden heen voor één rekening en periode, met verwijdering van bewezen duplicaten en broninformatie over conflicten. |
| `abnamro_audit_statements` | Vergelijk openings- en eindsaldi met geboekte mutaties. Filter op bestand, rekeningachtervoegsel of uitkomst. Elke bevinding verwijst naar haar bron. |
| `abnamro_audit_statement_chain` | Vergelijk geboekte saldi tussen afschriften. Meldt aansluitende reeksen, ontbrekende aansluitingen en inconsistente saldi met bronnen. |
| `abnamro_statement_coverage` | Rapporteer gaten per rekening en periode vanuit bankvermelde CAMT.053-perioden en opgeslagen Chrome-selecties. De bronbestanden zijn optioneel. |

Datums zijn inclusief en gebruiken `YYYY-MM-DD`. `file_id` is de 64 tekens lange SHA-256 uit de import. `statement_index` begint op 1. Paginering gebruikt `offset` vanaf 0 en `limit`. Gebruik `next_offset` voor de volgende pagina. `direction` accepteert `incoming` en `outgoing`. Het uitgaand totaal is positief en `net` behoudt het teken.

`abnamro_transactions`, `abnamro_search_transactions`, `abnamro_transaction_totals` en `abnamro_soft_token_transactions` accepteren `amount` als positief bedrag en `currency` als drielettercode, bijvoorbeeld `EUR`. Combineer dit met `direction` om debet en credit te onderscheiden.

De drie CAMT.053-tools en `abnamro_archive_transaction_totals` accepteren `bank_transaction_families`. Gebruik bijvoorbeeld `["RDDT"]` met `direction: outgoing` voor geïncasseerde bedragen. Een conflicterende referentie kan een regel uitsluiten als een ander exemplaar een andere familie heeft. `booked_rows_without_bank_transaction_code` telt bronregels zonder bruikbare familiecode. [ISO-tabel met transactiecodes](https://www.handelsbanken.com/tron/xgpu/info/contents/v1/document/76-111396#page=2)

Chrome-mutaties en appcodesnapshots tonen boekdatum, valutadatum, status en mutatiecode indien aanwezig. `date_basis` staat standaard op `transaction`. Gebruik `booking` voor de boekdatum. `filter_coverage` toont hoeveel regels zijn bekeken en hoeveel passende regels de gevraagde datum misten. `has_more` beschrijft de bankpagina’s. `account_checked_rows` telt regels die de rekening expliciet bevestigen. De Python- en Chrome-clients stoppen bij een afwijkende opgegeven rekening. Oudere opnames en de Rust-helper kunnen nul rapporteren. [Wiki over mutatievelden](https://github.com/kinnay/ABN-Amro/wiki/Mutations-Service#mutation)

`payment_reference` zoekt in CAMT.053 op een volledig kenmerk zonder onderscheid tussen hoofd- en kleine letters en zonder omringende spaties. De zoekopdracht omvat gestructureerde kenmerken, gelabelde kenmerken in vrije tekst en volledig overeenkomende ongelabelde velden. Gelabelde vrije tekst verschijnt als `unstructured_payment_reference`. `detail_index` wijst naar de detailregel in de boeking. Totalen gebruiken het volledige geboekte bundelbedrag. De detailtool meldt het CAMT.053-bronveld van elk bedrag en gebruikt de richting van de boeking als die bij een detail ontbreekt. [ABN AMRO CAMT.053-rapportage](https://www.abnamro.nl/en/commercialbanking/products/payments/sepa/reporting/index.html)

## Appcodesnapshots

| Tool | Functie |
| --- | --- |
| `abnamro_open_soft_token_login` | Open het lokale appcodeformulier. Gebruik `balance_only=true` voor het saldo, `choose_after_login=true` voor een vervolgstap of `probe_only=true` met `endpoint_probe` voor alleen routecontrole. |
| `abnamro_soft_token_login_status` | Lees status en eventueel live saldo, afgeschermde importbevestiging of technisch rapport. |
| `abnamro_compare_snapshot_to_archive` | Vergelijk opgeslagen mutaties met CAMT.053 op boekdatum, valuta en bedrag met teken. Toont aantallen kandidaten en bronlocaties. Accepteert `file_ids`. |
| `abnamro_list_soft_token_snapshots` | Toon bewaarde snapshots met afgeschermde rekening, opnametijd, aantal regels en eventuele bankvervolgpagina’s. |
| `abnamro_soft_token_balance` | Lees het saldo uit het rekeningcontract en het laatst vastgelegde saldo na mutatie. Beide kunnen afzonderlijk ontbreken. |
| `abnamro_soft_token_payment_models` | Lees de afgeschermde betaalmodellen van snapshots die met `include_payment_models=true` zijn gemaakt. |
| `abnamro_soft_token_endpoint_report` | Lees het routerapport uit een snapshot met `endpoint_probe="core"` of `"extended"`. |
| `abnamro_soft_token_transactions` | Lees een lokaal snapshot op ID. Filter op datum, tekst, bedrag, richting, valuta of mutatiecode. |

`pages` loopt van 1 tot 10, standaard 1. Geef `credential_action` alleen mee als de gebruiker al `once`, `remember` of `use_saved` heeft gekozen. Bij een gevraagde aanmelding volgt `choose_after_login=true` met `use_preferred=true` het eerder gekozen standaardprofiel en de rechten. `keychain_save` meldt de uitkomst als de gebruiker om bewaren vroeg. [Sleutelhanger instellen](installation.nl.md#appcode-bewaren-en-hergebruiken-op-macos)

Met `choose_after_login=true` toont **Andere rekening kiezen** de beschikbare betaal- en spaarrekeningen afgeschermd. De gekozen rekening bepaalt de mutaties, het saldo en het importbewijs. Voor automatische sessies moet de gebruiker rekeninggegevens lezen en mutaties opslaan hebben toegestaan.

Voor het actuele saldo meldt de gebruiker aan met het gewenste IBAN en `balance_only=true`. Bij `balance_read` bevat `live_balance` het contractsaldo, eventueel bestedingsruimte en het uitleestijdstip. Deze controle maakt geen transactiesnapshot. `balance_unavailable` betekent dat het passende contract geen bruikbaar saldo gaf.

Gebruik het `snapshot_id` uit het importbewijs. Lokale paginering geldt voor de opgeslagen regels. `has_more` in het importbewijs geldt voor bankpagina’s. `account_balance` komt uit het contract tijdens de opname. `latest_mutation_balance` komt uit de laatste vastgelegde boeking met bruikbaar saldo en vermeldt boekdatum en transactietijd. Valuta komt uit het contract waar beschikbaar. Het resultaat markeert conflicten op hetzelfde tijdstip en behoudt de oorspronkelijke pagina- en bedragfilters.

Voor een offline betaalcontrole geef je `app_code_snapshot_id` mee aan `abnamro_find_payment_evidence`. `app_code_snapshot` toont het opnametijdstip, paginadekking en kandidaten. De tool controleert de laatste rekeningcijfers. Een afwijkend bedrag of een afwijkende richting ten opzichte van het bankfilter krijgt `outside_bank_amount_search`.

Betaalmodellen zijn beschikbaar via Chrome of op expliciet verzoek bij de appcode-aanmelding. Beide lezen de eerste pagina met `total_models` en `has_more`. Per appcodesnapshot is de uitkomst `not_requested`, `available` of `unavailable`.

## Lokaal archief

De standaardmap is `~/.local/share/abnamro-mcp/statements`. Gebruik `ABNAMRO_MCP_DATA_DIR` of `--data-dir` voor een andere map. Het bestands-ID is de SHA-256 van de originele bytes en wordt bij het lezen gecontroleerd. De map moet op macOS en Linux modus `0700` hebben. Een ZIP kan meerdere afschriften bevatten, ieder met een eigen index. CAMT.053 en de uitgepakte ZIP-inhoud zijn begrensd op 20 MiB. Een ZIP mag maximaal 1.024 bestanden bevatten.

Filters op boekdatum sluiten ongedateerde mutaties uit. Een gebundelde boeking telt als één regel. Gerapporteerde saldi zijn momentopnamen uit het afschrift. Kies bij een jaarcontrole de rekening en peildatum met `abnamro_closing_balance_at_date`. Een lege lijst bevat geen passend eindsaldo. Met `include_earlier` verschijnt de feitelijke datum van het meest recente eerdere saldo per valuta. De tool geeft maximaal tien bronverwijzingen per valuta plus het totale aantal. Selecteer een bronbestand als meerdere rekeningen dezelfde laatste vier cijfers hebben.

De audit vergelijkt ieder afschrift afzonderlijk. `OPBD` of `PRCD` dient als openingssaldo en `CLBD` als eindsaldo. Beschikbare saldi en expliciet voorlopige of informatieve regels tellen niet mee. Een verschil betreft de inhoud van het betreffende afschrift. [ISO 20022-saldodefinities](https://www.swift.com/swift-resource/252088/download#page=81)
