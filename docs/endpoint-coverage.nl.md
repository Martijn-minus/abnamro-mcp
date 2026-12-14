# Endpointdekking per aanmeldmethode

[English](endpoint-coverage.md)

Deze pagina beschrijft de wiki-routes die relevant zijn voor de boekhoudfuncties van de MCP. Chrome gebruikt de door de gebruiker bevestigde banksessie. Appcode-aanmelding gebruikt een afzonderlijke, kortdurende sessie. Een geslaagde controle geldt voor de gebruikte methode en rekening.

Op 11 december 2026 zijn met beide aanmeldmethoden 14 routes gecontroleerd. Een tweede ronde omvatte ook de drie mutatiefilters hieronder. De Chrome-tools werkten voor het Products-saldo, de lijst met lopende en afgekeurde betalingen en één pagina recente mutaties.

Een herhaling controleerde 14 directe lezingen via Chrome en 17 via appcode. Sessie, contracten, mutaties en betaalmodellen gaven met beide methoden de verwachte JSON. Via Chrome kwamen ook het Products-saldo, de betalingsstatussen en 20 recente mutaties terug. Voor saldo en mutaties was één herhaling nodig. De appcodecontrole bevestigde de rekening op alle 20 regels van de eerste mutatiepagina. Die controle maakte geen transactiesnapshot.

De vervolgcontrole op 0.2.2 omvatte 19 directe lezingen per aanmeldmethode en drie Chrome-pagina’s. Dezelfde vier JSON-lezingen werkten. De Chrome-overzichten **Toekomst** en **Incasso’s** leverden bij herhaling dezelfde uitkomst. Het rechtstreekse incassofilter gaf HTTP 405 in Chrome en HTTP 500 met appcode. De appcodecontrole maakte ook hier geen snapshot.

## Onbeschikbare of onduidelijke routes

**Onbeschikbaar** betekent dat de test een geweigerde toegang, ontbrekende bron of onbeschikbare dienst opleverde. **Onduidelijk** duidt op bijvoorbeeld een redirect, een fout zonder uitsluitsel of een werkwijze die nog niet live is bevestigd.

| Route of bewerking | Chrome QR na aanmelden | Appcode na aanmelden | Dekking in de MCP |
| --- | --- | --- | --- |
| `GET /my-abnamro/apis/account-balances/v3/` rechtstreeks | HTTP 403. | HTTP 401. | Chrome leest de werkende Products-paginarespons. Appcode gebruikt saldo uit `/contracts` v2 als de bank dat levert. |
| `GET /paymentinstructions/single` rechtstreeks | HTTP 405 en 500 in verschillende pogingen. | HTTP 405 en 500 in verschillende pogingen. | De Chrome-pagina gaf wel lopende en afgekeurde betalingen. Dezelfde lijst via appcode is onbevestigd. |
| `GET /paymentinstructions/single` met `SCHEDULED` | Rechtstreeks HTTP 405 of 500. De pagina **Toekomst** gaf HTTP 200 voor `INPROGRESS,REJECTED,SCHEDULED` en één geplande regel voor de gekozen rekening. | Dezelfde directe statuscombinatie gaf HTTP 500. | `abnamro_scheduled_payments` leest de gecontroleerde Chrome-respons. Uitgebreide diagnose meldt beide directe controles en de afzonderlijke paginacontrole. |
| `GET /paymentinstructions/single` met `REJECTED,SCHEDULED` | Rechtstreeks HTTP 405. **Incasso’s** gaf HTTP 200 met drie regels die bij de gekozen rekening hoorden. | Het exacte filter gaf HTTP 500 zonder bruikbare instructies. | Uitgebreide diagnose meldt beide directe controles. De Chrome-pagina gebruikt dezelfde rekening- en statusvalidatie als de incassotool. |
| `GET /paymentinstructions/single/sepa/{id}` | Onbevestigd met een bestaand instructie-ID. | Onbevestigd met een bestaand instructie-ID. | De lopende en afgekeurde lijst geeft bewijs op rekeningniveau. Een detailtest vereist een bekend instructie-ID waarvoor toestemming bestaat. |
| `GET /documents` | HTTP 302. | HTTP 302. Een eerdere test die doorverwees kreeg HTML. | Chrome kan de officiële PDF-downloadpagina openen. Directe verzoeken leverden geen afschriften op. |
| `GET /accruedinterests/{accountKey}` | HTTP 404 voor de gecontroleerde rekening. | HTTP 404 voor de gecontroleerde rekening. | Opgebouwde rente op andere rekeningen is onbevestigd. |
| `GET /creditcardaccounts` | HTTP 302. | HTTP 302. | Creditcardgegevens via deze route zijn onbevestigd. |
| `GET /mul/accounts/v1` | HTTP 503. | HTTP 503. | De test leverde geen rekeninggegevens op. |
| `GET /outputprofiles/v1/session` | HTTP 302. | HTTP 302. | De test leverde geen exportprofiel op. |
| `GET /paymentevent` | HTTP 302. | HTTP 302. | De test leverde geen betaalgebeurtenissen op. |
| `GET /paymentinstructiontypeoptions` | HTTP 400. | HTTP 400. | Geaccepteerde parameters zijn onbevestigd. |
| `GET /savingtargets` | HTTP 302. | HTTP 302. | De test leverde geen spaardoelen op. |
| `GET /signitems` | Aangemelde controle nog open. | Aangemelde controle nog open. | Uitgebreide diagnose meldt het type respons zonder taken terug te geven. Chrome kan de officiële takenlijst apart openen. |
| `GET /paymentmodels` na de eerste pagina | Paginering onbevestigd. | Paginering onbevestigd. | Beide tools geven de eerste pagina. |
| `GET /mutations/{iban}` met tekst of boekdatum | Tekst gaf HTTP 500. De datumaanvraag gaf HTTP 200, met regels buiten de gevraagde datum. | Tekst gaf HTTP 400 en 500. De datumaanvraag gaf HTTP 200, met regels buiten de gevraagde datum. | De MCP past die filters lokaal toe op de gelezen pagina’s. Zie [mutaties zoeken](#mutaties-zoeken). |
| `GET /mutations/{iban}` met refresh | Onbevestigd. | Onbevestigd. | De wiki beschrijft benodigde `source inquiry numbers`. Het geaccepteerde formaat en de herkomst zijn onbevestigd. De MCP gebruikt de zoek- en pagineringsroute. |

[Wiki over serviceroutes](https://github.com/kinnay/ABN-Amro/wiki/Service-Endpoints) · [Wiki over de refreshvariant](https://github.com/kinnay/ABN-Amro/wiki/Mutations-Service#get-mutationsiban-refresh)

Een extra controle met de bestaande Chrome-plugin herhaalde HTTP 405 op de rechtstreekse statusroute. Het bankoverzicht werkte. Die test gebruikte een eerdere toolcatalogus. Na een nieuwe QR-aanmelding werkten saldo, recente mutaties en lopende en afgekeurde betalingen. **Toekomst** opende `#/future` op dezelfde rekening, zonder aparte zichtbare knop voor geplande of periodieke betalingen. Een latere aanmelding bevestigde `abnamro_scheduled_payments` en de uitgebreide paginacontrole.

Bij een aparte appcode-aanmelding op 11 december 2026 zijn 18 uitgebreide routecontroles uitgevoerd. Sessie, contracten, mutaties en betaalmodellen gaven de verwachte JSON. De rekening kwam overeen op alle 20 mutatieregels. De directe betalingsroutes gaven HTTP 500 voor zowel lopend en afgekeurd als de combinatie met geplande betalingen. Het rapport bleef beschikbaar in de MCP-sessie zonder transactiesnapshot.

Vóór aanmelding gaven creditcardrekeningen, exportprofielen, betaalgebeurtenissen en spaardoelen HTTP 302. De multirekeningroute gaf HTTP 503 en de betaaltype-opties HTTP 401. De bank documenteert creditcardtransacties via de app en betaalbatches via Access Online. [Creditcard in de ABN AMRO-app](https://www.abnamro.nl/nl/prive/service-en-contact/index/path-detail/Passen/Creditcard/Creditcard-in-de-ABN-AMRO-app.html) · [Batches controleren in Access Online](https://www.abnamro.nl/nl/zakelijk/producten/access-online/hulp/batch-controleren.html)

## Werkende routes en browserfuncties

| Bewerking | Chrome QR | Appcode |
| --- | --- | --- |
| `GET /session` | HTTP 200 met verwacht sessieobject. | HTTP 200 met verwacht sessieobject. |
| `GET /contracts` (v2) | HTTP 200 met bruikbaar saldo. De live saldotool gebruikt Products. | HTTP 200 met bruikbaar saldo voor de gekozen rekening. De appcode-import bewaart dit waar beschikbaar. Het losse `balance_only`-formulier gebruikt dezelfde parser en wacht nog op een volledige livecontrole. |
| Products-saldo | Chrome observeert het antwoord van `/my-abnamro/apis/account-balances/v3/` uit de Products-pagina. | Appcode gebruikt `/contracts` v2. |
| `GET /mutations/{iban}` | HTTP 200 met de verwachte mutatielijst. Elk van de 20 gecontroleerde regels meldde een saldo na mutatie. | HTTP 200. Elk van de 20 gecontroleerde regels meldde een saldo na mutatie. Snapshots bewaren dat saldo. |
| Lopende en afgekeurde betalingen | `abnamro_payment_status` werkte via het bankoverzicht dat `/paymentinstructions/single` aanroept. | Onbevestigd. Zie de directe controle hierboven. |
| `GET /paymentmodels` | HTTP 200 met JSON. `abnamro_payment_models` leest de eerste pagina. | HTTP 200 met `paymentModelList.paymentModels`. Vraag de afgeschermde eerste pagina aan bij appcode-aanmelding en lees haar via `abnamro_soft_token_payment_models`. |

Het appcodeformulier gebruikt `/contracts` v2 om andere betaal- en spaarrekeningen te tonen vóór import. Synthetische tests controleren een andere rekening kiezen, een onbekende keuze afwijzen en een mislukte lezing herkansen. Een live-import voor een tweede rekening is nog niet bevestigd. [Wiki Accounts Service](https://github.com/kinnay/ABN-Amro/wiki/Accounts-Service) · [Wiki Mutations Service](https://github.com/kinnay/ABN-Amro/wiki/Mutations-Service)

## Werkwijzen die nog live moeten worden getest

| Werkwijze | Huidige controle |
| --- | --- |
| PDF-afschriften en jaaroverzichten | `abnamro_open_pdf_download` controleert de officiële downloadpagina. Synthetische tests controleren een redirect naar aanmelden en het archiveren van een PDF. Een echte geselecteerde PDF-download via de tool is onbevestigd. |
| Binnenlands EUR-betaalconcept | Het lege formulier en de bronrekeningbediening zijn bekeken in aangemeld Chrome. Synthetische tests controleren wisselen van bronrekening, behoud van ingevulde ontvangergegevens en invullen van een leeg concept. Live invullen is onbevestigd. |
| Concept tussen eigen rekeningen | Aangemeld Chrome toonde een bestemmingsmenu. Keuze op volledig IBAN en invullen hebben synthetische tests. Live invullen is onbevestigd. |
| Uitvoermoment betaalconcept | Synthetische tests dekken directe uitvoering, een eenmalige datum en behoud van een bestaande toekomstige of periodieke instelling. Live compatibiliteit van het datumveld is onbevestigd. |
| Bewaarde opdrachten in **Takenlijst** | `abnamro_open_task_list` controleert het officiële adres en de zichtbare paginakop. Synthetische tests dekken de pagina en aanmeldredirect. Zowel live openen als `GET /signitems` staat open. |
| Direct aanmaken, uitlezen of verifiëren van een SEPA-opdracht | Deze routes zijn niet opgenomen in de live diagnose. De MCP ondersteunt het invullen van een concept in Chrome. De rekeninghouder controleert en autoriseert bij de bank. |
| Geplande en periodieke betalingen | Aangemeld Chrome las consequent één geplande regel. Periodiek openen gaf eerder `future_view_opened` en in twee 0.2.2-controles `unavailable`. De bank documenteert **Periodiek** onder **Toekomst**. Een aparte knop en gestructureerde periodieke gegevens zijn onbevestigd. |
| Incasso’s | Chrome opende **Incasso’s** voor de geverifieerde betaalrekening en herkende afgekeurde instructies. De controle van 11 december 2026 valideerde alle drie HTTP 200-regels met dezelfde parser als `abnamro_direct_debit_instructions`. Geboekte en geretourneerde incasso’s zijn in CAMT.053 te controleren. |

[ABN AMRO-hulp voor Internet Bankieren](https://www.abnamro.nl/nl/prive/internet-en-mobiel/internet-bankieren/help/index.html) · [Rekeningen en bij- en afschrijvingen](https://www.abnamro.nl/nl/prive/internet-en-mobiel/internet-bankieren/help/veelgestelde-vragen-rekeningen-bijschrijvingen-afschrijvingen.html) · [Incasso’s controleren](https://www.abnamro.nl/nl/prive/betalen/geld-overmaken/automatische-incasso-checken.html)

## Controles herhalen

```sh
uv run --locked --extra browser abnamro-mcp check-endpoints --method chrome --account-last-four 1234
uv run --locked abnamro-mcp check-endpoints --method app-code
uv run --locked --extra browser abnamro-mcp check-endpoints --method both --extended
```

`--method both` vraagt lokaal om appcode-aanmelding en opent daarna Chrome voor QR-aanmelding. Chrome moet dezelfde rekening aanbieden. Het rapport koppelt status, soort respons, filterbewijs en controletijd. Bankrecords en rekening-ID’s zijn weggelaten. De steekproeven voor tekst, bedrag en datum komen voor elke methode afzonderlijk van haar eerste pagina.

`--extended` voegt zeven wikiroutes, drie mutatiezoekcontroles en instructiefilters voor **Toekomst** en **Incasso’s** toe. `payment_account_checked_rows` telt regels die de directe respons aan de rekening konden koppelen. Voor geplande betalingen verschijnt ook `scheduled_payment_rows`. De MCP controleert bovendien de bankpagina’s in tijdelijke Chrome-tabs. Gebruik voor een bestaande Chrome-sessie `abnamro_probe_endpoints` met `account_id` en eventueel `extended=true`.

In de gecombineerde diagnose leggen `chrome_future_page` en `chrome_direct_debits_page` de waarnemingen via de bankpagina vast. `chrome_routes` bevat een gefilterde lijst van eigen GET-responsen die begonnen bij het openen van het gekozen overzicht, na rekeningselectie. Alleen bekende statusfilters blijven zichtbaar. `chrome_routes_truncated` meldt de limiet van 100 aanvragen. Als de verificatie mislukt, staat er `unavailable` en blijven waargenomen routes beschikbaar.

`chrome_recurring_page.payment_schedule_view` onderscheidt een bevestigde aparte weergave (`view_opened`) van het gecombineerde overzicht (`future_view_opened`). Bij ontbrekende tabkop controleert de MCP `#/future`, de zichtbare rekening en de passende HTTP 200-respons. Dat bevestigt de pagina. De afzonderlijke periodieke opdrachten blijven onbevestigd. Bij een aparte weergave begint de routeopname zodra de MCP die opent.

Geef bij appcode `endpoint_probe=core` of `extended` aan `abnamro_open_soft_token_login`. Het lokale formulier toont de scope vooraf. Lees na de import het snapshot-ID uit `abnamro_soft_token_login_status` en vraag `abnamro_soft_token_endpoint_report` op. Het rapport werkt offline en toont bewerkingen, HTTP-statussen en responsvormen. De CLI-opties `soft-token-login` en `soft-token-fetch` bieden dezelfde scopes.

Gebruik `probe_only=true` voor een controle zonder snapshot of kies met `choose_after_login=true` voor **Alleen bankroutes controleren**. Zodra de fase `probed` is, staat het rapport in `abnamro_soft_token_login_status` van dezelfde server.

De diagnose volgt redirects niet. `expected_json` betekent dat een bekend veld de verwachte structuur bevat. `json_unverified` betekent dat JSON terugkwam met nog onbekende structuur. De rentecheck draait alleen bij een unieke rekeningsleutel. Products en betaalstatus krijgen via de bankpagina de benodigde browsercontext. Bij betaalmodellen is de paginering nog onbevestigd en de documentenroute leverde in deze controles geen export op.

Gebruik `abnamro_compare_snapshot_to_archive` voor offline vergelijking op boekdatum, valuta en bedrag met teken. Zie [appcode en recente mutaties](workflows.nl.md#recente-mutaties-met-de-appcode) voor grenzen aan rekening- en periodedekking.

## Mutaties zoeken

De MCP past tekst- en boekdatumfilters lokaal toe op de gelezen pagina’s. Beide aanmeldmethoden ondersteunen `bank_amount_search` voor exact bedrag en richting bij de bank. De uitgebreide diagnose toetst wikiparameters met een fictieve zoekterm en een voorbeeldbedrag en boekdatum uit de basispagina. Rapporten bevatten geen rekeningnummers, zoektermen, bedragen, boekdatums of bankrecords.

`filter_evidence` meldt of de respons past bij de geteste beperking, regels daarbuiten bevatte of leeg was ondanks een passende basisregel. Als de data geen onderscheid toelaten tussen filteren en dezelfde respons terugkrijgen, blijft de uitkomst onbeslist. `mutation_account_checked_rows` telt de gematchte rekening-ID’s op de gelezen pagina. Een afwijkend ID maakt de pagina onbruikbaar voor de filtercontrole. [Wiki over mutaties zoeken](https://github.com/kinnay/ABN-Amro/wiki/Mutations-Service#get-mutationsiban-search)

| Controle op 11 december 2026 | Chrome QR | Appcode |
| --- | --- | --- |
| Tekst met fictieve zoekterm | HTTP 500. | HTTP 400, daarna HTTP 500 bij herhaling. |
| Exact bedrag en richting | HTTP 200 met regels die bij het filter pasten. | HTTP 200 met regels die bij het filter pasten. |
| Eén boekdatum in ISO-formaat | HTTP 200 met regels buiten de gevraagde datum. | HTTP 200 met regels buiten de gevraagde datum. |

Bij de herhaalde appcodecontrole gaven bedrag en richting vier passende regels. De datumaanvraag gaf opnieuw regels buiten de gevraagde datum. Beide pagina’s doorstonden de rekeningcontrole. [Wiki over mutaties zoeken](https://github.com/kinnay/ABN-Amro/wiki/Mutations-Service#get-mutationsiban-search)
