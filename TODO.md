# TODO

## Public release / Publieke release

- [ ] Decide which features to publish first. The offline CAMT.053 tools can be used without a live bank connection. / Kies de inhoud van de eerste release. De CAMT.053-tools werken ook offline.
- [ ] Ask ABN AMRO to clarify its terms before publishing the integrations that use undocumented bank routes. Review app-code storage, session renewal and transfer drafts before including them. / Vraag ABN AMRO om duidelijkheid over de voorwaarden voor de gebruikte ongedocumenteerde bankroutes. Beoordeel appcode-opslag, sessieverlenging en betaalconcepten vóór publicatie.
- [ ] Repeat the privacy and secret scan against the exact Git tree and built packages before tagging. / Controleer de exacte Git-inhoud en gebouwde pakketten op persoonsgegevens en geheimen vóór het taggen.

## Windows

- [ ] Add a PowerShell installer for Codex plugin and standalone MCP registration. / Voeg een PowerShell-installer toe voor de Codex-plugin en de losse MCP-server.
- [ ] Enforce private Windows ACLs for archive writes and snapshot reads. Add a Windows credential store if saved app-code support is included. / Controleer Windows-toegangsrechten bij archiefopslag en het lezen van snapshots. Gebruik een Windows-referentiekluis als appcodes op Windows bewaard mogen worden.
- [ ] Add Windows CI for synthetic tests. Verify the Codex card, visible Chrome QR sign-in, CAMT.053 download, import, search and logout on a Windows machine before marking Windows supported. / Voer de synthetische tests ook uit op Windows. Test op Windows de Codex-kaart, QR-aanmelding in zichtbaar Chrome, CAMT.053-download, import, zoeken en uitloggen voordat Windows als ondersteund wordt vermeld.
