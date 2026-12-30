# Feature: alleen-kassa-vlag (hide_from_webshop op product + categorie)

Een product (of een hele productcategorie) markeren als "alleen aan de kassa verkopen, niet tonen in de webshop". Wordt in losse commits opgebouwd; dit document beschrijft het datamodel (COMMIT_1) plus het ontwerp van de read-side- en UI-lagen die er nog op volgen.

## Wat

Twee additieve `BooleanField`s, beide `default=False`:

- `Product.hide_from_webshop` (`products/models/product.py`): dit ene product alleen aan de balie verkopen.
- `ProductCategory.hide_products_from_webshop` (`products/models/category.py`): alle producten van deze categorie uit de webshop houden.

De effectieve regel (vanaf COMMIT_2) is een OR: een product is "alleen kassa" als zijn eigen vlag aanstaat OF (een van) zijn categorie-vlag(gen) aanstaat. Een product kan via de M2M `categories` in meerdere categorieen zitten.

## Waarom

Kassa-verbeteringen standalone #8. De bakker wil sommige producten alleen in de winkel verkopen (balie-only assortiment) zonder ze in de webshop te tonen of bestelbaar te maken, maar wel gewoon aan de kassa kunnen afrekenen.

## Het onderscheid met "te koop" (is_available) — kernpunt

Er bestaat al een webshop-toggle (`ProductWebshopToggleView`, `api/views/product_mgmt.py`) die alle `ProductPrice.is_available` zet. Die is NIET hetzelfde:

- **`is_available=False`** = nergens te koop, ook niet aan de kassa. `create_order` (`orders/services/order_create.py:201`) eist een `is_available=True`-prijs; zonder een beschikbare prijs kan de kassa het product niet afrekenen. Dit is "uit de verkoop".
- **`hide_from_webshop=True`** = wel te koop aan de balie (prijs blijft `is_available=True`), maar niet zichtbaar in de webshop en niet bestelbaar via de webshop-checkout. Dit is "alleen kassa".

Twee verschillende assen. Daarom een NIEUW veld in plaats van `is_available` hergebruiken: de prijs moet beschikbaar blijven voor de kassa. En omdat de prijs beschikbaar blijft, laat de webshop-checkout een alleen-kassa-product nu nog toe — die wordt apart geblokkeerd (COMMIT_3).

## Waar de code leeft

- **Datamodel (COMMIT_1, dit commit)**: de twee velden hierboven + migratie `products/migrations/0057_product_hide_from_webshop_and_more.py` (strikt additief, `default=False`, zodat bestaande producten zichtbaar blijven).
- **Read-side display-enforcement (COMMIT_2)**: een gedeelde queryset-helper (`ProductQuerySet.kassa_only`/`not_kassa_only`) met de OR-regel, toegepast in `products/models/_queryset.py::visible_for_customer` (dekt catalogus, sitemap en crawler-detail in één punt) plus de twee losse punten `CategoryListView`-telling (via een pk-subquery) en `homepage_service.get_featured_products`.
- **Webshop-checkout-blokkade (COMMIT_3)**: de webshop-checkout weigert een alleen-kassa-product op twee lagen (serializer `OrderCreateSerializer._validate_no_kassa_only_products` + fail-closed guard in `create_order_view`), zonder de gedeelde `create_order` te raken.
- **Backoffice-toggles (COMMIT_4 + UI-consolidatie na feedback)**: product-vlag via `ProductManagementSerializer` (+ `tracked_fields` audit). Het UI-label is overal **"Zichtbaar in webshop"** (aan = zichtbaar; geinverteerd t.o.v. het veld `hide_from_webshop`): op de product-edit Instellingen-card en als snel-toggle in de quickview (`qvToggleWebshopVisible` via de `toggle`-action op `ProductViewSet`). Categorie-vlag via `CategoryUpdateSerializer` op `category_update_api` (ADR-0002, geen rauw `body.get` meer).
- **Categorie-UI = één werkende toggle (na feedback)**: de categorie-tabel heeft kolommen Naam | Webshop | Grootboek | Actief. De **"Webshop"-toggle** stuurt beide velden tegelijk (`catToggleWebshop`): aan = `show_in_webshop=True` + `hide_products_from_webshop=False`, uit = omgekeerd. Dus "Webshop uit" haalt het tabblad én de producten uit de webshop. De oude "Kassa"-kolom (`show_in_pos`) is uit de UI verwijderd: de kassa-picker (`picker_categories`) negeert die vlag bewust, het was een dode knop (het veld blijft in de database). Bewust GEEN data-migratie op bestaande categorieen; alleen wat de beheerder voortaan omzet volgt de nieuwe regel. Multi-categorie: een product is verborgen als één van z'n categorieen `hide_products_from_webshop=True` heeft (OR-regel uit COMMIT_2).
- **Productenlijst = één status-stip**: de aparte Webshop-stip-kolom is samengevoegd met de Status-kolom. Eén stip per rij: groen = actief (online + balie), oranje = alleen kassa, grijs = uit (inactief of geen enkele prijs te koop). Uitleg via het generieke `data-tooltip`-vakje. Logica client-side in `products-list/helpers.js` (`_productStatus`), gevoed door het read-only serializer-veld `kassa_only` (eigen vlag OF categorie-vlag, leest uit de categories-prefetch).
- **Kassa-picker (ongewijzigd)**: `orders/services/picker_query.py::_filter_products` negeert webshop-filters bewust — een alleen-kassa-product blijft daar zichtbaar en afrekenbaar.

## Hoe testen

- **Datamodel**: `products/tests_models.py` (`HideFromWebshopFieldTests`) — beide velden bestaan, `default=False`, zetbaar.
- **Read-side**: `products/tests/test_visibility_queryset.py` (`KassaOnlyQuerySetTests`) + `api/tests/test_webshop_visibility.py` (`KassaOnlyChannelTests`, alle kanalen + query-budget) + `shop/tests_featured_products.py` + de picker-borging `orders/tests_picker_kassa_only.py`.
- **Webshop-checkout**: `api/tests/test_webshop_order_kassa_only.py` (serializer + endpoint) + de kassa-mag-wel-borging in `kassa/tests_afrekenen.py`.
- **Backoffice-toggles**: dedicated serializer-tests voor product + categorie. Draaien: `python manage.py test products api shop kassa --keepdb`.

## Wat NIET

- Geen wijziging aan `is_available`, `show_in_webshop` (categorie-navigatie) of `create_order` — dat blijft zoals het is. `create_order` is gedeeld met de kassa en moet alleen-kassa-producten juist wél kunnen verkopen.
- Geen bulk-actie "markeer X producten als alleen-kassa" (buiten scope).

## Ook bij wijzigen en vaste bestelling (audit 23 nov 2026, M-07, POS-4)

De checkout weigerde een alleen-kassa-product al; het wijzigen van een bestelling, een extra regel
bij een vaste bestelling en het wijzigen van de regels van een vaste bestelling doen dat nu ook,
via `ensure_customer_products_allowed` (`orders/services/product_rules.py`).
