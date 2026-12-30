# ADR-0005: Feature-server-E2E in Definition of Done voor mail- en side-effect-features

- **Status**: Geaccepteerd
- **Datum**: 2026-05-15
- **Context**: Mollie refund-borging plan, follow-up fix `b59c7772`. Tijdens E2E-test op feature-server (order KRS-2026-0020) bleek de klant-cancel-mail GEEN refund-info te bevatten ondanks dat er wel een refund was gestart. Unit-tests waren groen omdat ze `refunded_at=timezone.now()` direct zetten, wat de echte timing in `OrderCancelService.cancel` (transition vóór refund_only) niet simuleerde.

## Context

De werkwijze (`docs/WERKWIJZE.md` Definition of Done) eist:
- Tests groen via `python manage.py test`.
- Mypy strict groen, ruff groen, pre-commit hooks groen.
- Feature-doc bijgewerkt.

Niet expliciet geeist: een handmatige of geautomatiseerde test op de feature-server vóór merge naar main. In de meeste gevallen is dat ook niet nodig: een form-validatie of database-query is in unit-tests prima te valideren met fixtures.

Voor een specifieke klasse van features faalt deze aanpak. Tijdens de Mollie refund-borging-commits ontdekten we de volgende patronen waar unit-tests structureel achterlopen:

1. **Mail-content die afhangt van service-volgorde**. Voorbeeld: de klant-cancel-mail-context wordt gebouwd door `build_order_cancelled_context` als side-effect van `OrderStatusService.transition(order, "cancelled")`. Wat in die context terechtkomt hangt af van wat eerder in de cancel-flow is gebeurd. Unit-tests die de context direct testen kunnen de timing-volgorde mis hebben.

2. **Side-effects via webhook arrival**. Een Mollie refund-webhook arriveert minuten tot uren na de refund-create-call. Unit-tests mocken die volledig weg, waardoor de echte flow (Mollie-create → wachten → webhook → status-update → order.refunded_at) nooit empirisch gevalideerd is.

3. **Multi-laag-context-bouw**. Een mail-context combineert tenant brandkit, order, payment, en Refund-records uit verschillende lagen. Unit-tests kunnen de losse lagen testen, maar de combinatie pas correct als ze in een echte request-flow zijn samengevoegd.

Het concrete voorbeeld van vandaag: de klant-cancel-mail's `refund_info`-context werd in COMMIT_1 gefixed naar `order.refunded_at is not None`. Drie unit-tests valideerden dit (`refunded_at=timezone.now()` direct gezet). Allemaal groen, in elke commit. Maar in productie zou `OrderCancelService.cancel` eerst `transition` aanroepen (klant-mail verstuurd) en pas daarna `refund_only` (waar `order.refunded_at` mogelijk wordt gezet). Op moment van mail-versturing was `refunded_at` altijd None.

De bug werd alleen zichtbaar toen we de hele flow op de feature-server hebben gedraaid en de context-output via Django shell hebben geïnspecteerd. Geen enkele unit-test had hem opgevangen, ook niet de query-budget-test of de tenant-isolation-test.

## Beslissing

### Regel 1: Feature-server-E2E in Definition of Done voor specifieke feature-types

Een feature die een van de volgende patronen raakt, is niet "klaar" zonder een geslaagde E2E-test op de feature-server:

1. **Mail-content** (klant of bakker): elke wijziging in een `notifications/`-module, een `templates/emails/*`-template, of een context-builder die mail-context vult.
2. **Side-effect tussen services** met variabele timing: wijziging in `OrderStatusService`-transitions die mails of context-mutaties triggeren als side-effect; wijziging in webhook-handlers; wijziging in de volgorde van service-aanroepen in een cancel/refund/order-flow.
3. **Async/scheduled flows** waar timing relevant is: webhook-arrival, mail-queue, refund-status-overgang.
4. **Multi-laag-features** met meer dan 3 productie-files in dezelfde commit (signaal dat de feature niet meer als atomaire unit te valideren is).

Voor features die niet in een van deze categorieën vallen (pure data-laag, form-validatie, query-optimalisatie, view-routing) blijft unit-tests + pre-commit hooks de Definition of Done.

### Regel 2: De E2E-test is een artifact in de commit-thread

De E2E-test op feature-server resulteert in een artifact dat aan de commit gerelateerd is. Toegestane vormen:

- Plak-text uit `docker logs`/Django-shell met de verifieerbare assertions (timestamp, mollie_id, mail-template, recipient).
- Een Tripwire-entry in het actieve plan als de E2E-test iets onverwacht heeft gevonden.
- Een korte sectie in het PR-bericht of de feature-doc met datum + observatie.

Het doel is dat een toekomstige sessie kan reconstrueren: "is deze feature daadwerkelijk op de feature-server gevalideerd, en wat was de output op dat moment".

### Regel 3: Geen merge naar main zonder geslaagde feature-server-E2E

Voor features die onder Regel 1 vallen, mag `feature` pas naar `main` mergen als de feature-server-E2E is gedaan EN het artifact uit Regel 2 bestaat. Bypass via "tests waren toch groen" is niet legitiem.

## Alternatieven overwogen

1. **Beter unit-tests die de service-volgorde simuleren**. Afgewezen omdat unit-tests die productie nabootsen blijven simulaties; een test die de cancel-flow exact mimeet kan zelf een drift krijgen t.o.v. de echte code, waardoor de bug verschuift maar niet verdwijnt. Bewijs: vandaag was de unit-test met `refunded_at=timezone.now()` correct geformuleerd volgens spec, maar de spec zelf was de bug.
2. **Integration-tests die echte mail-renderen + render-output asserteren**. Beter dan unit-tests, maar nog steeds geen feature-server. Het detecteert wel context-bugs maar niet timing-bugs tussen services (omdat Django TestCase de transactie-rollback achter de feiten zit). Acceptabel als aanvulling op feature-server-E2E, niet als vervanging.
3. **CI-job die feature-server-E2E automatisch draait bij elke merge**. Wenselijk maar buiten scope: vereist een dedicated test-tenant met Mollie testmode-keys, fixtures, cleanup-scripts. Nu te bouwen zou de ADR vertragen. Toekomstig pad: bouwen, dan de handmatige stap vervangen.
4. **Alleen voor features die expliciet als "high-risk" worden geflagged**. Afgewezen omdat "high-risk" subjectief is en developers (zowel mens als Claude) hun eigen werk consistent onderschatten. Concrete trigger-criteria (Regel 1 categoriën) zijn objectief verifieerbaar.

## Gevolgen

**Positief**
- Mail/side-effect-features worden voortaan op de feature-server gevalideerd vóór merge. Bugs zoals de refund_info-timing van vandaag worden niet meer in productie ontdekt.
- Tripwire-log groeit met echte feature-server-observaties, waardoor toekomstige sessies van empirisch bewijs kunnen leren ipv blind doc-vertrouwen.
- De Definition of Done wordt scherper en eerlijker: "tests groen" wordt niet meer overcontextueel toegepast op klassen van features waar tests structureel achterlopen.

**Negatief / risico**
- Elke mail/side-effect-feature kost extra tijd: deploy naar feature-server + handmatige verificatie + cleanup van test-data. Geschat 15-30 minuten per feature.
- Feature-server-toegang is afhankelijk van een werkende deploy-pijplijn. Bij uitval staat de DoD vast en kunnen features niet mergen.
- Risico op test-pollutie op feature-server als cleanup vergeten wordt (orders, tenant-keys, Mollie-records).

**Mitigaties**
- **Cleanup-script** bij elke E2E-test: orders verwijderen, tenant-fields resetten, eventuele Mollie-test-payments documenteren. Vandaag uitgevoerd handmatig (orders 41+42 verwijderd, tenant.mollie_api_key leeggemaakt); kan later in een management-command.
- **Deploy-pijplijn-stabiliteit**: bestaande `make deploy-test` werkt al, met healthcheck. Als de pijplijn uitvalt is dat een aparte ops-issue (niet ADR-scope).
- **Test-tenant op feature-server**: gebruik de bestaande `Test Bakker (feature)` tenant ipv productie-tenants. Geen risico op echte klantdata.
- **CI-automatisering als toekomstige uitbreiding** (zie alternatief 3): vervangt de handmatige stap zodra de infrastructure er is.

## Werkwijze-impact

`docs/WERKWIJZE.md` Definition of Done wordt bij implementatie van deze ADR uitgebreid met een sectie "Feature-server-E2E (voorwaardelijk)" die de Regel 1-categoriën noemt en het artifact-vereiste uit Regel 2.

`docs/KOMPAS.md` Fase 4 (Verificatie) wordt aangevuld met een sub-stap voor feature-server-E2E bij features die onder Regel 1 vallen.

Geen wijziging aan bestaande pre-commit hooks of test-suites.
