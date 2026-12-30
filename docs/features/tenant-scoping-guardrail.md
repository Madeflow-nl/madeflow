# Tenant-scoping guardrail (statische check)

Een statische test-tijd check die de codebase scant op **ongescoopte queries
op tenant-modellen**: `<TenantModel>.objects.{all,filter,get,...}` zonder een
tenant-scoping-signaal. Zulke queries kunnen over tenant-grenzen heen lekken
(IDOR), zoals de twee gaten gedicht in commit b675f905.

De check draait *voordat* code live gaat (test-tijd, niet runtime), dus
near-zero outage-risico. De keerzijde: alleen statisch herkenbare patronen
worden gevangen.

## Bestanden

- `audit_checks/tenant_scoping.py` - de check (AST-walker + model-registry +
  `enforcement_enabled` + `main`).
- `tests/test_tenant_scoping.py` - tests van de check zelf: snippet-asserties,
  registry-pin (`TenantModelRegistryTests`), exclusie-zelftests
  (`TenantScopingTreeExclusionTests`) en de codebase-gate
  (`TenantScopingGateTests`).
- `audit_checks/guardrails.py` - rapporteert dezelfde violations op het
  audit-dashboard (zie "Relatie tot guardrails.py").

## Wat de check vangt

Een violation is `<TenantModel>.objects.<methode>(...)` waarbij:

- `<TenantModel>` een model is met een forward `ForeignKey`/`OneToOneField`
  naar `Tenant` (introspectie via `apps.get_models()`), en
- de eerste methode na `.objects` een standaard ORM-query is
  (`all`, `filter`, `get`, `exclude`, `update`, `delete`, ... zie
  `QUERY_METHODS`), en
- er **geen** scoping-signaal in de keten zit.

Scoping-signalen (een ervan is genoeg om door te laten):

- `.for_tenant(tenant)` ergens in de chain;
- een `tenant=`, `tenant_id=` of `tenant__<lookup>=` keyword-argument;
- de `.unscoped`-manager i.p.v. `.objects`;
- een `# tenant-unscoped: <reden>`-marker bij de query.

## Welke code wordt bewaakt

Alleen klant-gerichte app-code. Bewust **niet** bewaakt (per definitie
cross-tenant, geen klant-input, een klant kan deze paden nooit aanroepen):

- `*/management/commands/*` - operator/cron management commands;
- `scripts/` - losse dev-/onderhoudsscripts;
- `platform_admin/` - de SaaS-beheerdersview die juist over alle tenants telt;
- `*/admin.py` - Django-admin (alleen operator);
- `migrations/` en test-bestanden (`test*`).

Een gemiste scoping in een van die paden is geen IDOR (geen onvertrouwde
klant-input die een tenant-grens oversteekt). De uitsluitingen staan in
`_EXCLUDED_PARTS` / `_TOOLING_PARTS` in `audit_checks/tenant_scoping.py`.

## Een legitieme ongescoopte query markeren

Soms is een query in bewaakte code wél veilig maar herkent de check dat niet
(indirect gescoopt via een al-tenant-gebonden FK, een vooraf-gefilterde
id-lijst, een correlated subquery, of een tenant in een `Q`-variabele). Twee
manieren om zo'n query vrij te stellen:

1. **`.unscoped`-manager** als het model die heeft:
   ```python
   Order.unscoped.all()  # nooit geflagd: .unscoped is geen .objects
   ```
2. **Marker-comment**, op de query-regel of op de regel direct erboven (handig
   als de query al tegen de 100-tekens regellengte aanzit):
   ```python
   Order.objects.all()  # tenant-unscoped: platform-admin overzicht
   # tenant-unscoped: ids uit tenant-gescoopte orders
   Order.objects.filter(pk__in=order_ids)
   ```

Gebruik de marker spaarzaam en altijd met een reden, zodat een reviewer de
afweging kan zien.

## Wat de check NIET vangt (gedocumenteerde grenzen)

Bewust statisch en pragmatisch; deze patronen vallen buiten bereik:

- `self.model.objects...` (geen directe `ModelName`-naam in de AST);
- dynamische aliassen (`M = Order; M.objects...`) en `apps.get_model(...)`;
- `Q(tenant=...)` of andere geneste expressies (alleen *directe* keyword-args
  van de chain-calls worden gelezen);
- een positioneel doorgegeven tenant (`Order.objects.filter(some_q)`);
- custom manager-methodes (alleen standaard ORM-methodes staan in
  `QUERY_METHODS`, zodat intern-scopende custom methodes geen false positive
  geven).

100% dekking is geen doel: dit is een vangnet voor de statisch detecteerbare
gevallen, geen vervanging van tenant-aware code review.

## De gate (fail-modus) en de escape

De check is een **harde gate**: de test
`tests/test_tenant_scoping.py::TenantScopingGateTests` scant de hele bewaakte
codebase en faalt zodra er een ongemarkeerde violation bijkomt. Hij draait in
de gewone test-suite, dus `make check` (Postgres-pariteit) is de gate. Ook
`main()` (`python -m audit_checks.tenant_scoping`) enforce't by default en
eindigt met exit 1 bij violations.

**Escape:** de env-var `TENANT_SCOPING_ENFORCE=0` degradeert de gate naar
rapporteren - de gate-test wordt geskipt en `main()` eindigt met exit 0. Dit is
de bewuste noodklep zodat een onverwachte false-positive nooit een hotfix-deploy
of CI blokkeert. Gebruik hem alleen tijdelijk; de norm is enforce.

```bash
# normaal: gate afgedwongen
python manage.py test tests.test_tenant_scoping

# noodgeval: gate degraderen naar rapporteren
TENANT_SCOPING_ENFORCE=0 make check
```

## Model-registry pinnen

`EXPECTED_TENANT_MODEL_COUNT` (45) is gepind in
`tests/test_tenant_scoping.py::TenantModelRegistryTests`. Een nieuw model met
een FK naar `Tenant` laat die test bewust falen, zodat de scoping-implicaties
expliciet worden afgewogen voor de telling wordt opgehoogd.

## Lokaal draaien

De hele codebase scannen (print violations; exit 1 bij violations, exit 0 als
schoon):

```bash
python -m audit_checks.tenant_scoping
```

De check zelf testen:

```bash
python manage.py test tests.test_tenant_scoping --settings=bakery_backoffice.settings.test
```

## Relatie tot guardrails.py en de runtime-manager

Er zijn twee plekken die ooit "tenant-scoping" claimden te bewaken:

- **`core/managers.py` `SafeTenantManager`** - een runtime-manager die `.all()`
  zou blokkeren. Die mechaniek is kapot (caller-inspectie ziet altijd Django's
  manager-wrapper, `inspect.stack()` is bovendien extreem traag) en wordt op
  geen enkel model gebruikt. Hij blijft staan maar is GEEN bron van waarheid;
  opruimen is een apart besluit.
- **`audit_checks/guardrails.py`** - flagde vroeger elk tenant-model als "mist
  SafeTenantManager" (HIGH). Dat gaf vals vertrouwen: aanzetten hielp niet.
  Sinds deze feature rapporteert guardrails in plaats daarvan de échte
  `tenant_scoping`-violations (check-id `guardrails:tenant_scoping`) op het
  platform-audit-dashboard, met dezelfde module als bron.

Daardoor is er één consistente bron van waarheid: `audit_checks.tenant_scoping`.
De test-suite-gate dwingt af (test-tijd), het audit-dashboard rapporteert
(monitoring). Geen tegenstrijdige boodschap meer.

## Uitbreiding ORM-ketens (5 november 2026)

De scanner herkent nu ook ketens die beginnen met `order_by`, `only`, `defer`,
`distinct`, `reverse`, `using` of `alias`. Een filter verderop moet nog steeds een
expliciet tenantsignaal bevatten. Snippetregressies staan in
`tests/test_tenant_scoping_chains.py`; custom manager-methodes behouden hun bestaande contract.
Ook select_related, prefetch_related en select_for_update vallen nu onder de controle.
De 32 aanvullende treffers zijn afzonderlijk onderzocht: twee al gescoopte Django-shortcuts,
twee bestaande markers bij multiline toewijzingen en 28 queries met een expliciet beschreven
indirecte of interne grens. Per-query review staat intern in d1-query-review.json.
Veertien mailrenderers krijgen een negatieve tenanttest vóór context/rendering.

Shortcutfilters tellen uitsluitend voor een luie eerste querysetparameter van een expliciet
geïmporteerde Django-shortcut; een rebound naam telt niet. Eerder geëvalueerde get/first-calls
worden hierdoor niet vrijgesteld. Markers vóór een multiline assignment behoren bij die ene
query. Uitzonderingen blijven zichtbaar naast hun call; geen nieuwe mapuitsluiting.

De querybeoordeling verandert geen applicatie-SQL. Een groene scanner bewijst niet dat alle
invarianten in een bestaande database kloppen of dat iedere race is afgedekt. De afzonderlijk
bekende betaalkeyfallbacks (D3) blijven open; een provider-id-lookup is geen rechtenvrijgave.
