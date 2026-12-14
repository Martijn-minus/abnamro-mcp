# Bankieren en boekhouden met de MCP

[English](workflows.md)

Begin bij [installatie en aanmelden](installation.nl.md). De voorbeelden gebruiken fictieve datums en rekeningachtervoegsels. Laat je assistent de tools aanroepen of voer ze zelf uit in je MCP-client.

## Mutaties voor een maand of jaar bewaren

1. Open de ABN AMRO-kaart, start Chrome en bevestig de QR-aanmelding op je telefoon.
2. Selecteer de rekening op naam en laatste vier cijfers. Stel de eerste en laatste dag in en kies **Download en importeer**.
3. Bewaar de importbevestiging. Die vermeldt de geselecteerde datums, afgeschermde rekening, aantallen en het SHA-256-ID van de export. `abnamro_list_statements` toont de afschriftdatums en indices.
4. Herhaal dit per rekening en openstaande periode. Deel het bereik op als de bank het weigert of het bestand groter is dan 20 MiB. Controleer de dekking voor je een boekjaar als volledig beschouwt.

Gebruik `abnamro_local_login_card` voor een client zonder ingebouwde kaart. De lokale koppeling deelt de browsersessie met die MCP-verbinding. Om Chrome rechtstreeks te openen, gebruik je `abnamro_open_login` en `abnamro_login_status`. Vraag na aanmelding `abnamro_list_download_accounts` op en geef het `account_id` met beide datums mee aan `abnamro_export_transactions`. Vraag de rekeninglijst na een nieuwe aanmelding opnieuw op.

ABN AMRO beperkt hoe ver transactionele downloads teruggaan. Download voor oudere maanden beschikbare PDF-afschriften en volg de PDF-werkwijze hieronder. [Downloadopties van ABN AMRO](https://www.abnamro.nl/nl/prive/betalen/bij-en-afschrijvingen/downloaden.html)

## Opgeslagen mutaties zoeken

`abnamro_search_transactions` zoekt in CAMT.053-bestanden. Dit voorbeeld zoekt uitgaande betalingen voor rekeningachtervoegsel `1234` in januari.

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

Herhaal met `offset` gelijk aan `next_offset` tot `next_offset` leeg is. Elke treffer toont het bronbestand en het afschrift. Gebruik `abnamro_transactions` voor één afschrift of `abnamro_transaction_totals` voor totalen per valuta. Een mutatie kan in overlappende exports herhaald worden. Kies één bron voor het overlapgebied of controleer duplicaten voordat je bedragen optelt.

`abnamro_archive_transaction_totals` telt geboekte mutaties voor één rekening en periode over exports heen. Met `file_ids` beperk je de bronset. De tool telt identieke afschriften één keer, evenals identieke mutaties met dezelfde bankreferentie `AcctSvcrRef` uit verschillende exports. Conflicterende referenties zijn uitgesloten en worden met bronvoorbeelden gemeld. Regels zonder referentie blijven behouden en worden afzonderlijk geteld. De eerste en laatste gevonden boekdatum beschrijven de beschikbare mutaties. Controleer de periode met de exportbewijzen. [ISO 20022 CAMT.053](https://www.iso20022.org/sites/default/files/documents/messages/mdr_part_2/ISO20022_MDRPart2_BankToCustomerCashManagement_2018_2019_v1_0.pdf)

Voor recente boekingen gebruik je `abnamro_recent_transactions` met het actieve Chrome-`account_id`. Vraag maximaal vijf pagina’s en kijk voor oudere boekingen naar `has_more`. Voor een hele maand of een jaar gebruik je CAMT.053.

Voor een verwacht bedrag geef je `bank_amount_search` mee met een positief bedrag en de richting. Dit werkt ook bij een appcode-import. Een gefilterd snapshot dekt uitsluitend die zoekopdracht. Bekijk de paginadekking voordat je het als betaalbewijs gebruikt.

Bewaar na `abnamro_export_transactions` het `file_id`. Via `abnamro_list_export_receipts` zie je de door de bankpagina geaccepteerde selectie, de eerste en laatste gedateerde boeking en het aantal ongedateerde regels. De bewijzen staan onder `export-receipts` binnen het privéarchief. Voor een bestaande import kunnen ze ontbreken. `archive_observation: null` bij een nieuwe download betekent dat het origineel is opgeslagen en de metadata niet kon worden geschreven. De gekozen datums leggen de aanvraag vast. Volgens ABN AMRO kunnen weekendboekingen rond de maandgrens in het volgende maandoverzicht staan. [Downloaden bij ABN AMRO](https://www.abnamro.nl/nl/prive/betalen/bij-en-afschrijvingen/downloaden.html)

## PDF-afschriften en jaaroverzichten bewaren en doorzoeken

1. Meld aan in Chrome en kies **PDF-afschriften en jaaroverzichten** op de kaart of gebruik `abnamro_open_pdf_download`.
2. Kies in de banktab de rekeninghouder en het gewenste document. Selecteer voor jaarstukken **Financieel Jaaroverzicht** en het jaar. [Financieel Jaaroverzicht bij ABN AMRO](https://www.abnamro.nl/nl/prive/betalen/financieel-jaaroverzicht/index.html)
3. Controleer `last_pdf_import` in `abnamro_login_status` voor naam, SHA-256, grootte en documentaantal. De MCP bewaart de originele PDF of ZIP met alleen PDF’s in `pdf-statements`, naast de CAMT.053-map.

Plaats eerder gedownloade documenten in diezelfde besloten map met modus `0700`. Installeer Poppler voor `pdftotext`. Op macOS controleert de tool ook de standaard Homebrew-paden.

Geef een factuurnummer of handelsnaam mee aan `abnamro_search_pdf_statements`. Met het `file_id` zoek je in één export. Een resultaat vermeldt het originele bestand, de documentindex en het paginanummer. Voorbeeldpagina’s die uit afbeeldingen bestaan vereisen externe OCR. Bevestig bedrag en datum in de oorspronkelijke PDF.

## Saldo opvragen of een peildatum aansluiten

Voor het actuele saldo meld je aan, lees je de rekeninglijst en geef je het `account_id` aan `abnamro_live_balance`. Het resultaat toont het saldo, eventueel bestedingsruimte en reserveringen, en het uitleestijdstip.

Voor een peildatum gebruik je `abnamro_closing_balance_at_date` met de laatste rekeningcijfers en `as_of`, bijvoorbeeld `2025-12-31`. Standaard vereist de tool een door de bank gemeld eindsaldo op die datum. Met `include_earlier` krijg je zo nodig een ouder saldo en de werkelijke `balance_date`. Bekijk de bronnen bij afwijkende saldi. `abnamro_audit_statements` controleert per afschrift de aansluiting van beginsaldo, mutaties en eindsaldo.

`abnamro_statement_coverage` toont per rekening en periode inclusieve gaten en hoeveel afschriften geen periode vermelden. Gebruik `file_ids` om bekende bronnen te selecteren, bijvoorbeeld bij gelijke laatste rekeningcijfers. `reported_period_coverage` gebruikt door de bank opgegeven perioden. `export_selections` gebruikt aantoonbare selecties van Chrome-exports en legt vast wat is aangevraagd. Exporteer een gat nadat de gebruiker daarom heeft gevraagd.

`abnamro_audit_statement_chain` zoekt aansluitende perioden wanneer afschriftmetadata ontbreekt. `connected_segments` geeft eerste en laatste bronverwijzingen plus het aantal geverifieerde koppelingen. Een koppeling vereist overeenkomende datum, bedrag en valuta tussen het eindsaldo (`CLBD`) en het eerdere eindsaldo (`PRCD`) van het volgende aangesloten afschrift. Pagineer met `connected_segments_next_offset` of `next_offset` voor bevindingen. Voor kalenderdekking tellen de door de bank gemelde perioden. [SWIFT-saldotypen](https://www.swift.com/swift-resource/252088/download#page=53)

## Lopende of afgekeurde betalingen controleren

`abnamro_payment_status` geeft voor de gekozen live-rekening de status en waar aanwezig uitvoerdatum, bedrag, omschrijving en redencode. Een lege lijst betekent dat de bank in het huidige overzicht geen lopende of afgekeurde instructies voor die rekening meldde. Zoek bij oudere betalingen naar de boeking, een retour of een herhaling in het archief. De bank toont afgekeurde betalingen tot 45 dagen terug. [Betaalstatus bij ABN AMRO](https://www.abnamro.nl/nl/prive/betalen/geld-overmaken/status-betaling.html)

`abnamro_scheduled_payments` leest `SCHEDULED` uit **Toekomst**. `abnamro_open_payment_schedule` met `schedule=scheduled` of `recurring` opent de betreffende weergave in een Chrome-tab. De tool controleert de rekening en meldt `view_opened` voor het aparte overzicht of `future_view_opened` voor de gecombineerde weergave. [Hulp bij geplande betalingen](https://www.abnamro.nl/en/personal/internet-and-mobile/internet-banking/new-transaction-overview-internet-banking.html)

`abnamro_open_direct_debits` opent **Incasso’s** en meldt de herkende rubrieken in `sections`. `abnamro_direct_debit_instructions` leest uit dat overzicht de bankinstructies met `REJECTED` en `SCHEDULED`. `response_count` telt alle instructies uit de respons vóór toepassing van `limit`. Gebruik afschriften voor verwerkte incasso’s. [Incasso’s controleren bij ABN AMRO](https://www.abnamro.nl/nl/prive/betalen/geld-overmaken/automatische-incasso-checken.html)

Voor incassomutaties kun je `mutation_codes: ["247", "249"]` meegeven onder `filters` bij `abnamro_recent_transactions` of direct bij `abnamro_soft_token_transactions`. Volgens de wiki staan de codes voor SEPA- en B2B-incasso. `"411"` is de code voor periodieke overboekingen. `matching_rows_without_mutation_code` telt regels die aan de andere criteria voldoen. Controleer boekdatum en betaalstatus voor je ze als boeking meetelt. [Wiki-mutatiecodes](https://github.com/kinnay/ABN-Amro/wiki/Mutations-Service#mutation-codes)

Voor CAMT.053 zoek je met `bank_transaction_families: ["RDDT"]` naar aangeboden incasso’s en met `"IDDT"` naar incasso’s vanuit de crediteurenkant. `bank_transaction_code` toont domein, familie en subfamilie uit de bron. Gebruik richting, boekstatus en retourkenmerken om debet, credit en terugboekingen te onderscheiden. Regels zonder gestructureerde familie kunnen niet met dit filter overeenkomen. [ISO-tabel met transactiecodes](https://www.handelsbanken.com/tron/xgpu/info/contents/v1/document/76-111396#page=2)

### Bewijs voor een verwachte betaling

Roep `abnamro_find_payment_evidence` aan met `account_last_four`, `start_date`, `end_date`, `direction`, `amount` en `currency` in `request`. Gebruik `query` voor tekst in kenmerk of omschrijving. Een Chrome-`account_id` voegt lopende en afgekeurde uitgaande betalingen toe. Het archief gebruikt boekdatums. Het live-overzicht gebruikt de uitvoerdatums van de bank.

- `include_scheduled=true` doorzoekt bij een uitgaande betaling met een Chrome-rekening ook **Toekomst**. `scheduled` toont planning op uitvoerdatum. Zoek voor uitvoering naar een aparte bevestiging of boeking. Andere bronnen blijven beschikbaar als **Toekomst** niet bereikbaar is.
- `include_direct_debits=true` doorzoekt voor die rekening **Incasso’s** op periode, bedrag, valuta en eventueel tekst. `direct_debits` meldt de omvang van de bankrespons en de kandidaten. Dezelfde afwijzing kan ook in `live` staan. Gebruik het archief om uitvoering of retour te bevestigen.
- Met `recent_pages` van 1 tot 5 zoek je ook live in recente mutaties. `recent_mutations` geeft de gelezen pagina’s, eventuele vervolgpagina’s en passende regels zonder boekdatum. Kandidaten tonen beschikbare datums en betaalstatus.
- Met `app_code_snapshot_id` uit `abnamro_list_soft_token_snapshots` controleer je een opgeslagen appcode-opname. Nieuwe snapshots gebruiken intern de geselecteerde rekening om CAMT.053 en Chrome te koppelen. Oudere snapshots melden `account_identity: suffix_only`. Bij combinatie met Chrome melden ze `account_unverified` en leveren ze geen snapshotkandidaten op. `has_more` betekent dat de bank extra pagina’s meldde. `clear_cache_requested` betekent dat de bank om een nieuwe lezing vroeg.

`status_candidates_without_booking_date` vermeldt voor beide mutatiebronnen passende regels op transactiedatum met expliciete status lopend of afgewezen. Boekdatumkandidaten staan in `candidates`. Gebruik de live betaalstatus voor de actuele lijst.

`payment_reference` zoekt exact in CAMT.053, ook in vrije tekst met `Kenmerk:`. Ongelabelde vrije tekst moet volledig overeenkomen. Chrome en appcodesnapshots geven `reference_unavailable` bij een exacte kenmerkzoekopdracht. Gebruik `query` voor tekstvergelijking over alle bronnen. [ABN AMRO-betaalkenmerken](https://www.abnamro.nl/en/commercialbanking/products/payments/sepa/reporting/index.html)

Controleer bij gevonden boekingen het bronbestand en afschrift. Overlap kan dezelfde boeking herhalen. Per bron verschijnen maximaal 20 kandidaten. Het archief rapporteert dekking en maximaal 20 `uncovered_periods`. Gebruik `abnamro_statement_coverage` om meer gaten op te vragen. Nul kandidaten betekent dat de geraadpleegde bronnen geen overeenkomst bevatten.

`abnamro_open_task_list` opent **Takenlijst** voor opdrachten die zijn bewaard voor later. De rekeninghouder moet ze nog autoriseren. Voor bewijs van uitvoering gebruik je de bankbevestiging of een boeking. [Hulp bij Internet Bankieren](https://www.abnamro.nl/nl/prive/internet-en-mobiel/internet-bankieren/help/index.html)

`booked_detail_candidates` toont passende regels binnen geboekte bundels waarvan de detailbedragen in dezelfde valuta aansluiten op het bundeltotaal. Een exact kenmerk moet op de detailregel zelf voorkomen. Zowel het bundelbedrag als het detailbedrag blijven zichtbaar. `abnamro_transaction_details` toont ook bundels met ontbrekende waarden of afwijkende totalen. [CAMT.053-bedragvelden](https://www.betaalvereniging.nl/wp-content/uploads/2026/03/IG-Bank-to-Customer-Statement-CAMT-053-v1-1.pdf#page=65)

Bekijk `adjustment_candidates` voor een mogelijke retour of tegenboeking van hetzelfde bedrag en valuta. `bank_marked_return` verwijst naar een CAMT.053-retourkenmerk bij één transactie. `opposite_direction_exact_reference` verwijst naar de omgekeerde richting met hetzelfde exacte `payment_reference`, ook als de omschrijving afwijkt. Raadpleeg het bronafschrift en bedrag met teken. Verruim de periode als een mogelijke retour later geboekt kan zijn. Een retourkenmerk van een bundelregel classificeert alleen die regel. [Nederlandse CAMT.053-richtlijnen](https://www.betaalvereniging.nl/en/wp-content/uploads/sites/4/2025/11/IG-Bank-to-Customer-Statement-CAMT-053-v1-1.pdf#page=56)

Bij overlap met de zoekperiode bevat het archiefresultaat ook de aanwezige Chrome-exportbewijzen. `reported_period_coverage` blijft gebaseerd op de perioden in CAMT.053. `unreadable_receipt_sources` telt bestanden waarvan de bewijsmetadata niet kon worden gecontroleerd. De geboekte kandidaten komen uit de oorspronkelijke afschriften.

## Een betaalconcept voorbereiden

`abnamro_inspect_transfer_form` opent voor het gekozen bron-`account_id` een tijdelijke tab. De tool meldt of de juiste rekening geselecteerd is, welke ontvangerbediening zichtbaar is, of het formulier leeg is en of valuta, land en uitvoering passen bij een standaardconcept. Een bestaand concept in een andere tab blijft beschikbaar.

1. Bevestig bronrekening, ontvanger, Nederlands IBAN, EUR-bedrag en eventueel kenmerk of omschrijving bij degene die de betaling gaat autoriseren.
2. Roep `abnamro_prepare_transfer` aan met het huidige `account_id` en de bevestigde gegevens. Chrome controleert het lege formulier en de geselecteerde bron. Stuurt de bank eerst naar een spaarrekening, dan controleert de MCP op een gekozen interne bestemming voordat die wisselt. De bron moet uniek herkenbaar zijn op het volledige IBAN. Als de tool om handmatige selectie vraagt, kies je de rekening in Chrome en probeer je het lege formulier opnieuw.
3. Controleer bronrekening, ontvanger, IBAN, bedrag, uitvoerdatum en kenmerk in Chrome. Ga zelf verder en autoriseer via de bediening van de bank.

`review_in_chrome` bevestigt dat de conceptvelden zijn gevuld en gecontroleerd. Na het verlaten van het bedragveld leest de MCP bedrag, valuta en bij een binnenlandse betaling ook het bestemmingsland terug. Bij vooraf ingevulde velden stopt de MCP voor controle. Het concept staat in een eigen tab, zodat andere tools een andere tab kunnen gebruiken.

`execution_timing` meldt de gecontroleerde instelling. Voor een eenmalige betaling in de toekomst geef je `execution_date` op als `YYYY-MM-DD`. De MCP zoekt een herkende uitvoeroptie en bewerkbaar datumveld en leest de datum terug na invoer van het bedrag. Controleer zelf het bankoverzicht voor autorisatie. Controleer een al aanwezige geplande of periodieke instelling in Chrome. Via **Uitvoering** stel je periodieke overboekingen in. [Periodieke overboekingen bij ABN AMRO](https://www.abnamro.nl/nl/prive/betalen/geld-overmaken/periodieke-overboekingen.html)

`abnamro_prepare_own_account_transfer` gebruikt twee ID’s uit `abnamro_list_download_accounts`. De bank moet de bestemming voor die bron aanbieden in het menu met eigen rekeningen. Controleer beide rekeningen, bedrag en uitvoering in Chrome.

Zoek bewaarde aliassen via `abnamro_payment_models` of gebruik appcode-aanmelding met `include_payment_models=true` en lees vervolgens `abnamro_soft_token_payment_models`. Beide geven de eerste bankpagina. Controleer het volledige bestemmings-IBAN in Internet Bankieren vóór gebruik van een bewaard model.

## Recente mutaties met de appcode

Voor een saldo op aanvraag open je `abnamro_open_soft_token_login` met `balance_only=true`. Meld aan voor de beoogde rekening en lees `live_balance` via `abnamro_soft_token_login_status`. Het bevat het leestijdstip en eventuele aparte bestedingsruimte. Het resultaat is bereikbaar binnen de huidige MCP-sessie.

Volg [appcode-aanmelding](installation.nl.md#recente-mutaties-ophalen-met-de-appcode) voor een snapshot. Vul gegevens direct op het lokale formulier in. Het importbewijs geeft het aantal regels en met `has_more` eventuele vervolgpagina’s. Doorzoek het snapshot offline via `abnamro_soft_token_transactions`.

`abnamro_compare_snapshot_to_archive` vergelijkt een `snapshot_id` met CAMT.053-boekingen op boekdatum, valuta en bedrag met teken. Bij meerdere bronregels in een groep is de koppeling dubbelzinnig. Beperk overlappende afschriften met `file_ids`. Oudere opnames melden `suffix_only`. Selecteer één rekening als achtervoegsels samenvallen.

Eén kandidaat betekent dat de drie vergelijkingsvelden overeenkomen. Controleer de bronstukken om de transactie te identificeren. `archive_date_coverage` toont of de boekdatum binnen een door de bank vermelde periode valt. `no_candidate_coverage` telt de uitkomsten voor groepen zonder kandidaat. Bekijk `has_more`, `clear_cache_requested` en `bank_amount_search` om de snapshotdekking te beoordelen. Regels zonder boekdatum of met onbevestigde status blijven buiten de vergelijking. [Wiki-mutatievelden](https://github.com/kinnay/ABN-Amro/wiki/Mutations-Service#mutation)

`export_selection_covers_date` toont of een opgeslagen Chrome-selectie de boekdatum omvat. Voor bruikbaar bewijs moet het bestand de integriteitscontrole doorstaan en moeten alle boekingen gedateerd zijn binnen de geselecteerde periode. Een ontbrekende waarde betekent dat geen bruikbaar bewijs beschikbaar was. `no_candidate_groups_in_export_selection` telt ontbrekende matches binnen die selecties.
