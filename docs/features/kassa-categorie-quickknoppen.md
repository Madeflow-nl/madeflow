# Kassa categorie-quick-knoppen

## Wat

Op het kassa-verkoopscherm de **drukste categorieën als directe knoppen**, zodat de kassamedewerker in de piek in één tik naar een productgroep schakelt in plaats van eerst een uitklaplijst te openen. Bedoeld om het scherm **rustiger en sneller** te maken, niet voller. Hoort bij `docs/plans/PLAN_VRAAGVOORSPELLER_V2.md` (A4).

## Welke categorieën (de "top-5")

"Drukst" = **meest verkochte stuks** over een recent venster (default 8 weken), afgeleid uit afgeronde orders. Een product in meerdere categorieën telt in elke categorie mee (het gaat om "welke groep sla ik vaak aan").

De ranking is **gecachet** (Redis, 24u per tenant) zodat het verkoopscherm snel laadt: geen zware aggregatie bij elke schermlaad, maar één keer per dag, self-healing bij een cache-miss. Geen nieuwe cron nodig.

## Backend - A4a

- `kassa/services/top_categories.py::top_selling_category_slugs(tenant, limit=5, weeks=8, use_cache=True)` - telt `OrderLine.quantity` per categorie (`product__categories__slug`) uit afgeronde orders binnen het venster, top-N op stuks. Tenant-gescoopt via `order__tenant`. Lege lijst als er nog niks verkocht is (de UI verbergt dan de knoppenrij).
- `kassa/views.py::kassa_landing` leest de slugs en geeft ze als `quick_category_slugs_json` mee aan de shell, zodat de picker-factory ze inleest.

## Frontend - A4b

De picker-factory (`static/js/product-picker.js`) heeft een optie `quickCategorySlugs` + getter `quickCategories` (slugs -> categorie-objecten in serverorde, onbekende slug valt weg). In touch-modus toont `templates/orders/_product_picker.html` één rustige segmentbalk `[Alles] [top-5...] [Meer ▾]` (`.pos-quick-cats` in `cluster_b.css`): een zachte trog met randloze knoppen, de actieve categorie als wit vakje, horizontaal scrollbaar bij overloop. "Meer" opent een zwevend paneel "Alle categorieën" (`.pos-cat-layer` met `.pos-cat-backdrop` + `.pos-cat-dropdown`) over de productlijst: 3 kolommen omrande tegels, kruisje, Escape of tikken ernaast sluit; de producten blijven staan en dimmen. Staat de actieve categorie niet in de balk, dan draagt de "Meer"-knop haar naam (getter `activeOutsideQuick`). Gekozen na mockup `docs/mockups/kassa_categoriekeuze_varianten.html` (variant B, 24 nov 2026). Zonder verkoop-data (lege slugs) valt de picker terug op de bestaande categorie-knop; de backoffice-picker blijft sowieso ongemoeid. `templates/kassa/verkoop.html` geeft de slugs mee aan de factory-init.

## Startcategorie

De kassa opent op de **eerste categorie** in plaats van "Alles": de eerste quick-knop, of zonder verkoop-data de eerste uit de volledige lijst. Optie `startOnFirstCategory` van de picker-factory (alleen `templates/kassa/verkoop.html` zet hem aan), toegepast na het laden van de categorieën en alleen als de medewerker nog niets koos. "Alles" en "Losse verkoop" blijven één tik weg.

## Later (apart)

Een **instelbare override**: de bakker pint zelf categorieën als quick-knop in de backoffice; die winnen dan van de automatische ranking. Nog niet gebouwd.

## Tests

`kassa/tests_services.py::TopCategoriesServiceTests`: ranking op stuks, limit-afsnijding, leeg-zonder-verkoop, buiten-venster, tenant-scoping, cache-bevriezing. `tests-browser/unit/picker-quick-categories.spec.js`: de `quickCategories`-getter (serverorde, onbekende slug weg, leeg = geen rij).
