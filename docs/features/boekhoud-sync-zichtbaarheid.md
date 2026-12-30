# Boekhoud-sync zichtbaarheid

Een mislukte sync naar het boekhoudpakket moet opvallen voor de bakker. Voorheen
stond de foutreden wel in `AccountingSyncLog`, maar zag de bakker alleen een kale
"Sync mislukt"-badge. Deze feature toont de concrete reden in gewone taal.

## Wat de bakker ziet (per status)

| `accounting_sync_status` | Factuur-detailpagina | Factuuroverzicht (lijst) |
|---|---|---|
| `synced` | Groene badge "Gesynct", geen reden-regel. | Geen sync-badge (geen ruis). |
| `pending` | Geen sync-badge/reden (wacht nog op sync). | Geen sync-badge. |
| `failed` / `failed_permanent` | Rode badge "Sync mislukt" + een reden-regel eronder: "Sync mislukt · Reden: ...". | Kale rode badge "Sync mislukt" per rij (zonder reden). |

Onderscheid reden vs badge:
- De **reden-regel** ("Reden: ...") staat alleen op de **factuur-detailpagina**,
  bewust niet per rij in de lijst (simpeler, geen N+1, lager risico).
- De **kale badge** "Sync mislukt" staat óók per rij in het overzicht, maar alleen
  bij een gefaalde sync. Dat is goedkoop (de lijst-API geeft `accounting_sync_status`
  al mee, geen extra query) en helpt de bakker de probleemfacturen meteen te spotten.
  Implementatie: `static/js/invoices-list.js` (`isSyncFailed` + `syncLabel`) en de
  twee rij-renderers in `templates/orders/invoice_list.html` (desktop + mobiel).

## Wat er in het pakket zelf veranderde (Exact, sinds 26 november 2026)

Keuze eigenaar 26 nov: Exact is leidend en de administratie is van de klant. Wat het teruglezen vindt gaat naar de bakker zelf, niet naar MadeFlow-beheer. `orders/services/accounting_readback_notice.py` (`notify_bakery`, in de nachtketen na het teruglezen) zet per soort één melding in de bel; een soort die er niet meer is sluit zijn melding. Ontkoppelen sluit ze (`close_readback_alerts`, keuze eigenaar 26 nov, COMMIT_6a): zonder koppeling leest MadeFlow niets meer terug; de terugleesrijen blijven bewaard. Deze meldingen zijn systeembeheerd: wegklikken kan niet, want dan ging de bel (en bij te verwerken en inrichting ook de mail) de volgende nacht opnieuw aan (koude blik 26 nov). Een boeking met regels op verschillende datums heeft geen eigen boekdatum; dan telt de boekdatum van de regel.

| Melding (`alert_type`) | Wanneer | Kleur |
|---|---|---|
| `accounting_readback_gone` | Een boeking van MadeFlow is uit het pakket verwijderd | rood |
| `accounting_readback_changed` | Een boeking staat er anders in dan MadeFlow hem stuurde | rood |
| `accounting_unprocessed` | Boekingen nog te verwerken, de oudste ouder dan 14 dagen | oranje |
| `accounting_setup_incomplete` | De inrichting raakt onvolledig terwijl de koppeling al liep (bevinding 8) | oranje |

Op Instellingen > Boekhouding staat boven de inrichtkaart per soort een balk (`readback_card`, staten D, H en I uit de mockup): verwijderd en gewijzigd rood, nog te verwerken oranje, altijd zolang het zo is (de bel bij te verwerken pas na 14 dagen).

Klopt zo (keuze eigenaar 26 nov, 1a): onder de rode balk voor verwijderd en voor gewijzigd staat de knop "Klopt zo, niet meer melden" (`accept_readback`, view `accounting_readback_accept`). Die legt per getoonde terugleesrij een `ReconciliationAck` vast (scope `readback`, sleutel = id van de rij), sluit de bel van die soort als er niets meer van over is en logt `boekhouding_klopt_zo`. Alleen rijen die nu op de kaart staan; een rij die intussen is veranderd wordt geweigerd ("Bekijk hem opnieuw"). Het akkoord geldt voor de inhoud (boekdatum, bedragen, btw, verdwenen of niet), niet voor de status: verwerkt de boekhouder de boeking daarna, dan meldt het niet opnieuw. Wijzigt Exact de inhoud nog eens, dan wel (koude blik ronde 5). Er passen tot 5000 rijen in één klik. De balk en de mail zeggen bij verwijderd: boek hem zelf terug en klik dan op Klopt zo; MadeFlow boekt een verwijderde boeking niet opnieuw (zie het weigeren van opnieuw versturen).

Per mail: wat vannacht nieuw is (een terugleesrij van vannacht, of een bel die vannacht pas aanging) gaat in één mail naar het meldadres van de bakkerij (`notification_email`), mailtype `boekhouding_terugles_bakker` (`send_readback_mail`, idempotent per bakkerij en dag; template `templates/emails/boekhouding_terugles_bakker.html`). Dezelfde bevinding komt niet opnieuw, ook niet als de boekhouder de boeking daarna verwerkt: een nieuwe terugleesrij met dezelfde inhoud als de vorige van die poging telt niet als nieuw (`_new_tonight`, koude blik 6i). Zonder meldadres alleen een logregel.

De nachtmail aan MadeFlow-beheer houdt alleen wat bij MadeFlow ligt: niet verstuurd, niet aangekomen, of niet (volledig) teruggelezen. Mockup: `docs/plans/archive/PLAN_EXACT_KOPPELING_MOCKUP_MELDINGEN.html`.

## Herkomst van de reden

De reden komt uit de **meest recente** `AccountingSyncLog` voor die factuur
(`invoice.sync_logs.order_by("-timestamp").first()`). Er is bewust **geen nieuw
model-veld** en geen migratie: de log is de single source of truth. Faalde een
factuur meerdere keren, dan wint de laatste poging.

## Vertaallaag

`orders/services/accounting_sync_errors.py`:
- `get_latest_sync_error(invoice) -> str | None`: meest recente logregel, vertaald.
  `None` als er geen log is of de laatste regel geen `error_message` heeft.
- `humanize_sync_error(error_message) -> str`: matcht de rauwe (vaak technische)
  fouttekst tegen een whitelist van bekende patronen en geeft een nette NL-zin.
  Bekende patronen nu: Moneybird abo-limiet (`limit_reached`), rate limit, en
  ontbrekend klant-e-mailadres. Onbekende tekst valt terug op de **rauwe**
  `error_message` (nooit een lege regel, nooit een crash).

De view (`orders/views/invoice_detail.py`) zet bij `failed`/`failed_permanent`
de vertaalde reden in de context als `accounting_sync_error`, of een generieke
"Reden niet beschikbaar"-tekst als er geen logregel is. Het template toont die
regel in de bestaande muted-tekststijl (`var(--color-text-muted)`).

## Hoe testen

`python manage.py test orders.tests_boekhoud_sync_zichtbaarheid --keepdb`. Gedekt:
vertaallaag (bekend patroon + rauwe fallback), meest-recente-log wint, geen log
→ generieke tekst, tenant-isolatie, en de view-context per status.

## Eén definitie van "gefaald"

`FAILED_SYNC_STATUSES = ("failed", "failed_permanent")` in `orders/models/invoice.py`
is de **enige bron** voor wat als gefaalde sync telt. Een `failed_permanent` (na 5
pogingen opgegeven) herstelt niet vanzelf en moet net zo zichtbaar blijven als een
herstelbare `failed`. Deze constante wordt gebruikt door:

- het in-app belletje (`alerts/services.py`, `create_or_update_sync_alert`),
- de instellingen-teller "X facturen niet gesynct" (`core/views_settings_boekhouding.py`),
- de lijst-filter `?accounting_sync_status=failed` (`orders/views/invoice_list_api.py`),
- de kale badge per rij (`isSyncFailed` in `static/js/invoices-list.js`).

In de lijst-filter dekt de waarde `failed` daarom **beide** statussen; `failed_permanent`
is geen aparte filterwaarde meer. Het belletje en de doorklik vanuit de instellingen-tab
linken allebei naar dezelfde gefilterde lijst, zodat de getallen overal gelijk zijn
(voorheen telde het belletje 3 en de teller/doorklik 2).

## Niet doen

- Geen nieuw foutmeld-veld op het Invoice-model, geen migratie.
- Geen rauwe stacktrace zonder vertaal/fallback-net.
- De foutréden niet per rij in de facturenlijst tonen (`invoice_list_api`); de kale
  badge "Sync mislukt" per rij mag wel, de uitgeschreven reden blijft detail-only.
- De reden niet op de factuur-PDF, pakbon of klant-e-mail (interne status).
- De gefaald-telling niet per plek apart definiëren; altijd `FAILED_SYNC_STATUSES`.

## Zie ook

- `docs/features/moneybird-btw-mapping-fix.md` — de btw-fix die de zichtbaarheid
  van sync-fouten urgent maakte (29 facturen faalden stil op verkeerd tarief).
- `docs/features/dagomzet-robuust.md` — dezelfde zichtbaarheid voor **dagomzet**-sync-
  fouten: failed-status + belletje + de operator-digest (Koppelingen-blok). Deze pagina
  beschrijft de factuur-kant; de dagomzet-kant staat daar.
