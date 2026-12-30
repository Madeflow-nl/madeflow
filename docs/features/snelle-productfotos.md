# Snelle productfoto's

De webshop toont productfoto's op kleine plekken (tegels, mandje, zoeken, account) met een kleine
versie in plaats van de volle foto. Het productvenster blijft de grote foto tonen.

## Wat er gebeurt

- Elke productfoto (`image` en `image_secondary`) wordt bij uploaden al verwerkt tot 800x800 WebP
  (`products/services/image_processing.py`). Daarna maakt `products/services/thumbnails.py` een
  kleine versie: 360x360, vierkant uit het midden, WebP kwaliteit 68 (meestal 10-25 KB).
  Oude foto's van voor de vierkant-uitsnede bij upload zijn soms niet vierkant (lokaal: 800x531,
  370x800). Die houden hun verhouding (korte zijde 360, nooit vergroot): een vierkante uitsnede zou
  in de 4:3-tegel een ander, ingezoomd stuk tonen dan de klant nu ziet.
- Pad: naast de map van de volle foto, binnen de tenant:
  `tenants/<id>/products/images/brood_ab12.webp` -> `tenants/<id>/products/thumbs/brood_ab12-360.webp`.
  Oude dubbel-geneste paden (`.../products/images/products/images/x.webp`) gaan naar
  `.../products/thumbs/products/images/x-360.webp`: nooit binnen `products/images/`, zodat
  `fix_image_paths --clean-orphans` ze niet als wees weggooit.
  Geen databaseveld; de naam volgt uit de volle foto. Een nieuwe foto krijgt altijd een nieuwe naam,
  dus de kleine versie ververst vanzelf (en is ouder dan de volle foto, dan wordt hij opnieuw gemaakt).
- Lukt het maken niet (kapot bestand), dan wordt er een waarschuwing gelogd en slaat het product
  gewoon op.

## Url krijgen

- Python/templates: `product.image_small_url` en `product.image_secondary_small_url`.
  Bestaat de kleine versie (nog) niet, dan krijg je de url van de volle foto; zonder foto `None`.
- API (`/api/products/`): `image_small` en `image_secondary_small` naast `image`.
- Op naam (bv. `values_list`): `thumbnail_url_for_name(naam, storage)`.

## Waar de kleine foto gebruikt wordt (servers)

- `/api/products/`: `image_small`, `image_secondary_small` (tegels, mandje, zoeken, lege lade, categorietegels).
- Mandje-regels die de server opbouwt: nog eens bestellen (`shop/services/reorder.py`) en
  boeklinks (`shop/services/boeklink.py`) zetten `image` op de kleine foto.
- Account: bestelling wijzigen (`shop/views/order_edit.py`) en vaste bestelling (`shop/views/recurring.py`), `image_url`.
- Vaste bestelling, levering-kaart (`recurring_orders/services/levering_preview.py`), `image_url`.
- 404-categorietegels (`shop/services/winkelweergave.py::categorie_tegels`).
- Backoffice sorteerpaneel (`products/views_sort.py`, `thumbnail`).

Bewust de volle foto: productvenster en productpagina, og:image/structured data, e-mails.

## Bestaande foto's

```
python manage.py maak_kleine_fotos --dry-run          # tellen
python manage.py maak_kleine_fotos                    # alle tenants
python manage.py maak_kleine_fotos --tenant 1         # een tenant
python manage.py maak_kleine_fotos --force            # opnieuw maken (bv. na andere maat)
```

Idempotent: bestaande, actuele kleine versies blijven staan (`thumbnails.is_current`). Per tenant
meldt het wat er gemaakt is, wat al actueel was, welke bestanden ontbreken op schijf en wat mislukte;
een ontbrekend of kapot bestand stopt de run niet.

## Frontend

Kleine plekken laden met `loading="lazy"`, `decoding="async"` en vaste `width`/`height`, en vloeien
zacht in (`img.mf-fade`, `static/js/webshop/foto-invloeien.js`). Zonder JS zijn de foto's gewoon
zichtbaar: alleen als het script draait (klasse op `<html>`) start een foto onzichtbaar.

Templates met de kleine foto: `webshop/products/_kaart.html` (ook de hover-foto, zonder invloeien
omdat die zelf op opacity draait), `_cart_sidebar.html`, `_sticky_bar.html`, `_zoeker.html`,
`_tabs_zoeken.html`, `_lege_lade.html`, `_categorievak.html`, `webshop/_add_product_modal.html` en
in `shop/account/`: `bestellingen.html`, `order_edit.html`, `_order_edit_readonly_actions.html`,
`_vaste_bestelling_lijst.html`, `_levering_orderkaart.html`. Het mandje krijgt de kleine url al in
het mandje-item (`products-page.js`); oude mandjes in localStorage houden hun volle url, dat werkt.

## Testen

`python manage.py test products.tests_services_thumbnails products.tests_maak_kleine_fotos`
