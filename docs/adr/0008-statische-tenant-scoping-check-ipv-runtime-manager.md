# ADR-0008: Statische tenant-scoping check in plaats van een runtime-manager

- **Status**: Geaccepteerd
- **Datum**: 2026-06-07
- **Context**: Red-team sweep juni 2026 vond twee cross-tenant IDOR-gaten (gefixt in b675f905). Vervolgvraag: hoe voorkomen we structureel dat een ongescoopte tenant-query in productie belandt. Uitgewerkt in `docs/plans/PLAN_TENANT_SCOPING_GUARDRAIL.md`.

## Context

MadeFlow is multi-tenant: vrijwel elk model heeft een forward FK naar `Tenant` (43 modellen). Een query als `Order.objects.filter(...)` zonder tenant-grens kan rijen van een andere bakkerij teruggeven. De red-team sweep liet zien dat dit echt gebeurt (lookup op een raadbaar token zonder `tenant=`).

De bestaande poging om dit te voorkomen was `SafeTenantManager` (`core/managers.py`): een runtime-manager die `.objects.all()` zou blokkeren met een `RuntimeError` en `.for_tenant(tenant)` zou afdwingen. Die mechaniek werkt niet. `.all()` blokkeren vereist weten wie de caller is, maar caller-inspectie ziet altijd Django's eigen manager-wrapper (Django roept intern `.all()` aan bij `.filter()`, prefetch, related managers). `inspect.stack()` als noodgreep is ~68000x trager dan `sys._getframe` en zou het query-evaluatiepad van alle tenant-modellen raken: het meest outage-gevoelige pad dat er is. Bovendien gebruikte geen enkel model de manager (0 van 43), dus hij deed feitelijk niets.

Erger nog: `audit_checks/guardrails.py` flagde elk tenant-model als "mist SafeTenantManager" (HIGH). Dat gaf vals vertrouwen: het advies (zet de manager aan) hielp niet, en het dashboard suggereerde een oplossing die er geen was.

Een runtime-block die het query-pad raakt is dus zowel kapot als het meest risicovol. De vraag werd: kunnen we tenant-scoping afdwingen zonder dat runtime-pad te raken.

## Beslissing

### Regel 1: Een statische test-tijd check is de bron van waarheid

`audit_checks/tenant_scoping.py` scant de codebase met een AST-walker en vindt `<TenantModel>.objects.<method>(...)` waar een tenant-scoping-signaal ontbreekt. Het draait vóór code live gaat (test-tijd, niet runtime), dus near-zero outage-risico. Tenant-modellen worden gedetecteerd op een forward FK/OneToOne naar `Tenant` (geen veldnaam-heuristiek); het verwachte aantal (43) is gepind zodat een nieuw tenant-model een bewuste afweging afdwingt.

### Regel 2: Markeer-conventie voor legitieme ongescoopte queries

Een query is veilig als er `.for_tenant(tenant)`, een `tenant=`/`tenant__`-lookup, of een `.unscoped`-manager in de keten zit. Indirect-gescoopte queries (via een al-tenant-gebonden FK, een vooraf-gefilterde id-lijst, een correlated subquery, of een `Q`-variabele) die de check niet kan zien, krijgen een `# tenant-unscoped: <reden>`-marker (op de query-regel of de regel erboven).

### Regel 3: Alleen klant-gerichte code wordt bewaakt

Tooling die per definitie cross-tenant is en geen klant-input verwerkt wordt uitgesloten: management commands, `scripts/`, `platform_admin/` en `admin.py`. Een klant kan die paden nooit aanroepen, dus een gemiste scoping daar is geen IDOR. Hierdoor blijft de gate scherp op de plek die telt.

### Regel 4: Harde gate met bewuste escape

De check is enforce-by-default: de suite-test `TenantScopingGateTests` faalt (en daarmee `make check`) zodra er een ongemarkeerde violation bijkomt. De env-var `TENANT_SCOPING_ENFORCE=0` degradeert hem naar rapporteren - een bewuste noodklep zodat een onverwachte false-positive nooit een hotfix-deploy of CI blokkeert.

### Regel 5: guardrails.py rapporteert dezelfde violations

`audit_checks/guardrails.py` flagt niet langer "mist SafeTenantManager". Het rapporteert nu de echte `tenant_scoping`-violations op het audit-dashboard (`guardrails:tenant_scoping`), met dezelfde module als bron. De test-suite dwingt af, het dashboard rapporteert; één consistente boodschap.

### Regel 6: SafeTenantManager blijft staan maar is niet de bron van waarheid

De kapotte runtime-manager wordt niet opgeruimd in deze beslissing (dat is een apart besluit), maar is expliciet geen guardrail meer. Niemand hoort hem op modellen aan te zetten.

## Alternatieven overwogen

1. **De runtime `SafeTenantManager` repareren en aanzetten op alle 43 modellen.** Afgewezen omdat `.all()`-blokkade via caller-inspectie niet betrouwbaar werkt (Django roept intern `.all()` aan) en de enige werkende variant (`inspect.stack()`) het query-evaluatiepad van elk tenant-model raakt: ~68000x trager en het meest outage-gevoelige pad in de app.
2. **Een grep-based check in plaats van AST.** Afgewezen omdat `core/managers.py` en `audit_checks/patterns.py` `.objects.all()` als string-literal bevatten; grep flagt die false-positief. Een AST-check ziet dat het strings zijn en negeert ze.
3. **100% dekking nastreven (ook dynamische paden: `self.model.objects`, aliassen, `apps.get_model()`).** Niet gekozen omdat dat de check fragiel en false-positive-gevoelig maakt; de bewuste grens is statisch detecteerbare directe queries, met de markeer-conventie als ontsnapping voor de rest. Geen vervanging van tenant-aware code review.

## Gevolgen

**Positief**
- Tenant-scoping wordt afgedwongen zonder het runtime query-pad te raken: near-zero outage-risico, de hoofdeis.
- De twee bekende IDOR-patronen worden als acceptatielat geflagd; een nieuwe ongescoopte query faalt de suite.
- Het audit-dashboard liegt niet meer: 43 valse "mist SafeTenantManager"-HIGH-findings verdwijnen, vervangen door de echte (nu 0) violations.
- Eén bron van waarheid (`audit_checks.tenant_scoping`) voor zowel de gate als het dashboard.

**Negatief / risico**
- De check vangt alleen statisch detecteerbare patronen. Dynamische paden (`self.model.objects`, aliassen, `apps.get_model()`, `Q(tenant=...)`, positionele tenant-args, custom manager-methodes) glippen erdoor.
- Tooling-code (commands, scripts, platform_admin, admin) wordt niet bewaakt; een IDOR daar zou niet gevangen worden (maar is geen klant-bereikbaar pad).
- De markeer-conventie kan misbruikt worden om een echt gat weg te markeren; dat leunt op code-review van de reden.

**Mitigaties**
- De markeer-reden is verplicht en zichtbaar in review; de baseline-triage (COMMIT_2) verifieerde elke marker (51 stuks, 0 echte gaten).
- De escape (`TENANT_SCOPING_ENFORCE=0`) is bewust tijdelijk; de norm blijft enforce.

**Open**
- De runtime `SafeTenantManager` opruimen is een apart besluit.
- Een latente `Order.objects.all()`-fallback (`orders/services/order_query_service.py`, `tenant is None`) is gemarkeerd maar niet fail-closed gemaakt; mogelijk een los tracker-item.

## Bronnen

- `docs/features/tenant-scoping-guardrail.md` - volledige feature-documentatie (wat de check vangt, grenzen, markeer-conventie, escape).
- `docs/plans/PLAN_TENANT_SCOPING_GUARDRAIL.md` - plan + tripwires (waaronder: baseline was 147 i.p.v. ~4-6, allemaal false positives; black verplaatst markers buiten range).
- `audit_checks/tenant_scoping.py` - de check (AST-walker, model-registry, `enforcement_enabled`).
- `tests/test_tenant_scoping.py` - tests + de codebase-gate `TenantScopingGateTests`.
- `audit_checks/guardrails.py` - rapporteert de violations op het audit-dashboard (`guardrails:tenant_scoping`, meta.version 1.1).
- `core/managers.py` - de verlaten runtime `SafeTenantManager`.
- commit b675f905 - de twee IDOR-fixes die de acceptatielat leveren.
