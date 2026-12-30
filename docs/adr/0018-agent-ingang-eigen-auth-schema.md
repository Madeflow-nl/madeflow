# ADR-0018: Agent-ingang met een eigen auth-schema op een vaste set agent-routes

- **Status**: Geaccepteerd
- **Datum**: 2026-11-19
- **Context**: Plan `docs/plans/PLAN_AGENT_INGANG_MCP.md` (besluiten 1a-6a van de eigenaar, 19 nov
  2026). Een AI-assistent (Claude Code, Codex, een script) moet bestellingen van de eigen bakkerij
  kunnen lezen en kleine wijzigingen kunnen voorstellen en uitvoeren, zonder medewerkersessie.
  ADR-0013 staat één eigen schema toe op één apparaatroute; dit ADR voegt een tweede, begrensde
  uitzondering toe.

## Context

MadeFlow gebruikt voor DRF uitsluitend `SessionAuthentication`. Basic en DRF TokenAuthentication
zijn verboden door de auth-entrypointguard (`tests/test_auth_entrypoints.py`). ADR-0013 en
ADR-0017 regelen de enige uitzondering tot nu toe: het `OvenScreen`-schema voor de ovenwekker.

De aanleiding (19 nov 2026): één broodzak bij een bestelling zetten kostte Chrome-klikwerk en een
omweg via de pagina-JS. Het alternatief, `manage.py shell` op productie, is voor een AI-assistent
terecht verboden terrein: die shell kan schrijven, mailen en betalingen aanroepen. Een smalle,
gecontroleerde ingang is veiliger dan beide.

Een AI-assistent is geen apparaat en geen medewerker. Hij leest data waarin klanten vrije tekst
kunnen zetten (opmerkingen, adresregels), dus prompt-injectie hoort bij het dreigingsmodel. Hij
draait op de laptop van de eigenaar, dus een gestolen sleutel ook. Het dreigingsmodel D1-D12 staat
in het plan en in `docs/features/agent-ingang.md`.

## Beslissing

### Regel 1: één eigen schema, exact `Agent`

De agent-routes gebruiken exact deze header:

```http
Authorization: Agent <secret>
```

De schemanaam is hoofdlettergevoelig. De header bevat exact één credentialwaarde. `Bearer`,
`Basic`, `Token`, `OvenScreen` en een sessiecookie worden niet als agentcredential geaccepteerd.
De authenticator staat expliciet op elke agent-view en wordt niet toegevoegd aan
`REST_FRAMEWORK["DEFAULT_AUTHENTICATION_CLASSES"]`.

### Regel 2: de principal is de sleutel, niet de maker

Na geslaagde authenticatie is de principal een dedicated agentprincipal: het `AgentToken` met zijn
tenant en scopes. `request.user` krijgt geen `User` en geen sessie- of staffrechten. Een
`IsAuthenticated`-toekenning is nooit genoeg; elke view heeft een expliciete scope-permission.

De maker van de sleutel (een owner) staat alleen in de audit (`actor_user`, met
`actor_type=api` en het sleutellabel). Bij elke aanroep moet die maker nog een actieve
`TenantStaff` met rol owner van dezelfde tenant zijn; anders faalt de sleutel (D11).

### Regel 3: alleen op routes onder `/api/v1/agent/`, elk apart geregistreerd

Het schema geldt alleen op routes onder `/api/v1/agent/`. Elke route wordt met zijn authenticator
apart geregistreerd in `tests/auth_entrypoints.json`, zodat de entrypointguard een vergeten of
ongeregistreerde route blokkeert. De session-only default blijft voor alle andere routes
ongewijzigd.

### Regel 4: scopes, verloop, hash-only, intrekbaar

- Scopes uit een gesloten lijst: `bestellingen.lezen`, `bestellingen.regels`,
  `capaciteit.overrulen`. Overrulen vereist ook `bestellingen.regels` en wordt alleen door een
  owner uitgegeven.
- Verloop is verplicht en hooguit 90 dagen; er is geen "nooit".
- Het geheim heeft prefix `mfa_` (herkenbaar voor secret-scanners), wordt één keer getoond en
  alleen als SHA-256-hash bewaard, zoals ADR-0013 Regel 3. Het geheim en de hash komen nooit in
  logs, responses of exceptions.
- Intrekken werkt direct en is definitief (`revoked_at`, het record blijft voor audit).
- Hosttenant en sleuteltenant moeten exact overeenkomen (ADR-0013 Regel 4).
- Alle credentialfouten geven dezelfde 401 (ADR-0013 Regel 5).
- Uitgeven via de backoffice vraagt een verse 2FA-code; uitgeven en intrekken sturen een melding
  aan alle owners van de tenant, zonder het geheim.

### Regel 5: schrijven alleen in twee stappen, nooit mail, geld of status

Een wijziging is eerst een voorstel dat niets schrijft. Uitvoeren is een aparte aanroep met het
voorstel-id: eenmalig, 10 minuten geldig, gebonden aan een versiehash van de bestelling en
hercontroleerd onder lock. De client geeft de uitvoer-tool nooit een automatische toestemming,
zodat de mens elke wijziging ziet en bevestigt.

De agent-ingang heeft geen routes voor statusovergangen, annuleren, verwijderen, prijzen,
betalingen, refunds, facturen of mail. De bestaande service-locks (gefactureerd, lopende
bijbetaling, afgerond) blijven gelden.

### Regel 6: afwijking van ADR-0013 Regel 6 (geen writes op lezen)

Anders dan de ovenroute schrijft de agent-ingang wel bij lezen: één `AgentCallLog`-regel per
aanroep (zonder vrije tekst, alleen ids) en `last_used_at`/`last_used_ip` op de sleutel, hooguit
eens per minuut. Reden: een AI-assistent is geen voorspelbaar apparaat, en naspeurbaarheid van wat
het las weegt zwaarder dan een zuiver read-only pad. Het oproeplog wordt na 180 dagen opgeruimd.

### Regel 7: noodschakelaar in twee lagen

`AGENT_API_ENABLED` (env, standaard uit) en de tenantvlag `agent_api_actief` (standaard uit).
Staat een van beide uit, dan geven alle agent-routes 404. Een self-hoster heeft na installatie
niets open zonder bewuste keuze. Rate limiting gebeurt per IP (vóór de sleutelcontrole) en per
sleutel, in de gedeelde cache.

## Alternatieven overwogen

1. **Chrome-automatisering in de backoffice blijven gebruiken**. Afgewezen: breekbaar, geen
   scopes, en de agent erft de volle sessierechten van de eigenaar.
2. **`manage.py shell` op productie**. Afgewezen: onbeperkte rechten, inclusief mail en geld.
3. **DRF TokenAuthentication of Bearer/JWT**. Afgewezen om dezelfde redenen als in ADR-0013
   (verboden door de guard, usergebonden, complexe vernieuwing).
4. **Een remote MCP-endpoint in Django**. Afgewezen: meer protocoloppervlak op productie
   (streaming, sessies) zonder winst; de grens hoort in de API te zitten, elke client gebruikt die.
5. **OAuth voor AI-clients**. Uitgesteld: netter voor een remote MCP, maar veel meer oppervlak.
   Kan later als bakkers erom vragen.
6. **De globale DRF-default verbreden**. Afgewezen: elk bestaand endpoint zou dan het nieuwe
   schema accepteren.

## Gevolgen

**Positief**

- Gerichte wijzigingen zonder Chrome en zonder shell, met scopes, verloop en intrekken.
- Elke wijziging staat in de audit met de sleutel en de maker; elke aanroep in het oproeplog.
- De session-only default en het verbod op Basic en Token blijven ongewijzigd.

**Negatief en risico**

- Een tweede eigen authenticatiemechanisme om te testen, registreren en beheren.
- Prompt-injectie via klanttekst blijft een risico voor de AI-assistent zelf; de ingang beperkt de
  schade (geen mail, geld of status; uitvoeren alleen na menselijke bevestiging), maar voorkomt
  niet dat de AI-assistent iets verkeerds voorstelt.
- Een gestolen sleutel geeft toegang tot het verloop of het intrekken; daarom korte looptijd,
  smalle scopes en een melding aan alle owners bij uitgifte.

**Verplichte bewaking**

- Tests per dreiging D1-D12 (zie de feature-doc), waaronder: sessie alleen geeft 401, verkeerd
  schema geeft 401, tenantmismatch faalt, maker zonder owner-rol faalt, noodschakelaar uit geeft
  404, `mail.outbox` blijft leeg na elke schrijfactie.
- De entrypointguard koppelt elke agent-route aan de agent-authenticator.

## Gerelateerd

- ADR-0002 (Serializer als buitendeur, service als fail-closed vangnet)
- ADR-0013 en ADR-0017 (het OvenScreen-schema; dit ADR volgt hun regels 3-5)
- `docs/features/agent-ingang.md`
