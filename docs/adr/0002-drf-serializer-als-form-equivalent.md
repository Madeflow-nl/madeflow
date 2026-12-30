# ADR-0002: DRF Serializer als Form-equivalent, business rules in twee lagen

- **Status**: Geaccepteerd
- **Datum**: 2026-04-09
- **Context**: Dry-run 3 startup conform `docs/START_HIER.md` en Tier 0 van `docs/plans/PLAN_REBUILD_UITVOERING.md`. Target feature was tekst-op-product (backoffice-kant). Tijdens de trace kwam een knelpunt in de werkwijze naar boven dat voor alle DRF-endpoints geldt.

## Context

De werkwijze (`docs/WERKWIJZE.md` DoD regel 1) en CLAUDE.md security conventies schreven voor:

> Elke view die POST data ontvangt MOET een Form class hebben.

Deze regel is geschreven met klassieke Django views in gedachten, waar een browser een full-page POST stuurt en Django de pagina met foutmeldingen opnieuw rendert. Dry-run 1 (shipping fee) en dry-run 2 (order_prefix) draaiden allebei op dit patroon en valideerden de werkwijze daar.

Tijdens de trace voor dry-run 3 bleek dat de backoffice product-edit niet via een Django view met Form loopt. `products/views.py::ProductCreateView` en `ProductUpdateView` zijn pure `TemplateView` subclasses die alleen de template renderen. Het opslaan gebeurt via DRF: `api/views.py::ProductViewSet` met `api/serializers.py::ProductManagementSerializer`. De frontend (`static/js/products-form.js`) is een JavaScript-gedreven pagina die PATCH/POST naar een JSON endpoint doet.

Als we de werkwijze letterlijk lezen, kan geen enkele commit die een DRF endpoint raakt groen zijn. Dat is onwerkbaar: een substantieel deel van de backoffice (producten, orders, kassa, webshop API) draait op DRF.

Daarnaast kwam tijdens de scope-discussie voor dry-run 3 een tweede vraag naar boven: waar hoort cross-field business rule validatie te staan, als de Serializer al valideert bij de deur? Alleen in de Serializer (één plek, simpel, maar kwetsbaar voor callers die de Serializer overslaan), of ook in de Service (defense in depth, ogenschijnlijk dubbel)?

## Beslissing

Twee regels worden vastgelegd.

### Regel 1: DRF Serializers tellen als de Form-laag voor DRF-endpoints

De werkwijze en CLAUDE.md worden bijgewerkt van "Form class voor elk POST-endpoint" naar "Form class (of Serializer voor DRF) voor elk POST-endpoint".

Voor DRF-endpoints gelden dezelfde principes als voor Django Forms:

- Nooit `request.data.get()` in een DRF view of viewset. De Serializer is de enige ingang.
- Single-field validatie in `validate_<fieldname>()` methodes, equivalent van `clean_<fieldname>()` in Django Forms.
- Cross-field validatie in `Serializer.validate(attrs)`, equivalent van `Form.clean()`.
- `ModelSerializer` vervult de rol die `ModelForm` in Django Forms heeft.
- Een Serializer hoort in `<app>/serializers.py` of `api/serializers.py`, zoals een Form in `<app>/forms.py` hoort.

Wat blijft: Django Forms voor klassieke server-rendered views (bijv. settings-tabs, login, password reset). DRF Serializers voor JSON endpoints (API's die JavaScript frontends of externe consumers bedienen). Geen nieuwe features mixen: een feature kiest één pad en blijft daarbij.

### Regel 2: Business rule validatie gaat altijd in twee lagen

Business rules zijn regels die niet uit het databaseschema volgen. Voorbeelden: "veld A mag alleen ingevuld zijn als veld B waar is", "deze combinatie van kortingen is niet toegestaan", "een order met status 'betaald' kan niet meer worden geannuleerd zonder credit-nota".

Deze rules worden altijd op twee plekken gecheckt:

1. **Aan de buitendeur** (Form of Serializer). Doel: nette UX-foutmelding voor de gebruiker, een 400 Bad Request met de veldnaam. Dit is wat de bakker in zijn browser ziet.
2. **In de Service** (of Model-methode als er geen service is). Doel: fail-closed bescherming van data-integriteit voor callers die de buitendeur overslaan. Denk aan management commands, bulk imports, Django shell, toekomstige code-paden, signals, tests.

Single-field validatie (bijv. "dit veld is verplicht", "dit is een geldig getal", "dit is een geldige URL") blijft alleen aan de buitendeur. Database `NOT NULL` en type constraints vangen de rest. Alleen *business rules* vragen om de dubbele check, omdat die niet in het schema vastliggen.

## Alternatieven overwogen

1. **Alleen Serializer, niet in Service** (de simpele optie). Afgewezen: als over een jaar een CSV bulk-import de service rechtstreeks aanroept, glipt een inconsistente rij erdoor. De service zou impliciet uitgaan van valide input van iedere caller, en die aanname wordt niet in code afgedwongen.

2. **Alleen Service, niet in Serializer**. Afgewezen: foutmeldingen worden lelijker (500 in plaats van 400 met veldnaam). De UX in de backoffice verslechtert voor een theoretisch voordeel dat Regel 1 al geeft.

3. **Per feature beslissen waar de validatie hoort**. Afgewezen: dat is precies de soort beslissing die ritme stagneert en inconsistenties veroorzaakt. De user-quote tijdens de beslissing: "laten we dat gewoon als habit vastleggen, dan hoef je daar niet elke keer over na te denken." Een habit is self-enforcing en een toekomstige architecture test kan het automatiseren.

4. **Alleen Django Forms blijven gebruiken, DRF verbieden voor nieuwe features**. Afgewezen: onrealistisch. Moderne backoffice schermen (product-edit met inline prijzen, allergenen, recepten) zijn met full-page Django Forms omslachtig. DRF is het juiste gereedschap voor JavaScript-gedreven schermen.

## Gevolgen

**Positief**

- Dry-run 3 en alle toekomstige commits die DRF-endpoints raken kunnen groen zijn onder de werkwijze.
- Defense in depth: business rules worden nooit per ongeluk overgeslagen, ongeacht hoe de code in de toekomst wordt aangeroepen.
- De regel is uniform: elke developer past dezelfde aanpak toe zonder per feature opnieuw na te denken over waar validatie hoort.

**Negatief / risico**

- Business rule logica staat op twee plekken. Als een regel wijzigt, moet zowel de Serializer (of Form) als de Service aangepast worden. Risico op drift als één van de twee vergeten wordt.
- Mitigatie: tests. Elke business rule wordt zowel via de API (buitendeur) als direct op de service getest. Een wijziging die maar één kant raakt, laat een test rood worden.

**Open**

- Een architecture test (Tier 1.4) kan dit in de toekomst helpen afdwingen, bijvoorbeeld door te checken dat elke write-functie in `*/services/*.py` een overeenkomstige validator-call heeft, of dat elke `Serializer.validate()` die een business rule noemt een bijbehorende service-test heeft. Nu is dit nog een handmatige discipline.
- Pre-commit hook `lint-on-save.sh` kan worden uitgebreid met een check op `request.data.get(` in DRF views, analoog aan de bestaande check op `request.POST.get(` in Django views.

## Bronnen

- `docs/WERKWIJZE.md` DoD regel 1 - de oorspronkelijke regel die alleen Django Forms noemde.
- `CLAUDE.md` sectie "Input: altijd via Django Forms" - dezelfde regel, uitgebreidere context.
- `docs/plans/PLAN_REBUILD_UITVOERING.md` Tier 0 - dry-run 3 startup die dit knelpunt vond.
- `docs/features/order-prefix-instelling.md` en `docs/features/bestelproces-verzendkosten.md` - dry-run 1 en 2, beide Django Form paden.
- `api/views.py::ProductViewSet` (regel 961) en `api/serializers.py::ProductManagementSerializer` (regel 605) - de concrete DRF-voorbeelden die dit ADR triggerden.
- `orders/services/free_line.py` - kanoniek voorbeeld van "één service, meerdere buitendeuren": dezelfde vrije-regel-service voedt de kassa-DRF-serializer (`_CheckoutLineSerializer`), de backoffice order-aanmaak-parser, én - sinds de Diversen-tile-herziening - de gedeelde `AddOrderLineSerializer` (order-detail + order-aanmaak-API), telkens met de fail-closed validatie als tweede laag. Zie `docs/features/vrije-verkoop.md`.
- `docs/adr/0001-werkwijze-eerste-bijstelling.md` - eerste werkwijze-bijstelling, precedent voor het ADR-format en de logica "regel bijstellen als de realiteit knelt, niet de realiteit dwingen".
