# Tonen als nieuw

## Wat

De toggle **"Tonen als nieuw"** in het productformulier zet `is_new_until = vandaag + 30 dagen`.
De model-property `Product.is_new` (`True` zolang `is_new_until >= vandaag`) is de **enige bron van
waarheid** voor "nieuw". Een product is dus precies tot en met de ingestelde datum nieuw; daarna
verdwijnt de "Nieuw"-aanduiding automatisch, zonder ingreep.

## Waarom

Voorheen luisterde de webshop-badge naar een los, admin-only veld `badge_type='new'`. De toggle
"Tonen als nieuw" schreef `is_new_until`, maar de badge keek daar niet naar - dus de toggle deed
in de webshop **niets zichtbaars**. Twee ongekoppelde bronnen voor hetzelfde begrip "nieuw".
Zie tracker-bug `342810d2` ("tonen als nieuw heeft geen effect in webshop") en Akkerkeuken-feedback
Akkerkeuken #12. De fix: alle read-side plekken lezen `is_new` / `is_new_until`; `badge_type` kent geen
`'new'` meer.

## Read-side map (waar "nieuw" wordt gelezen)

Dit is de kern-les van de bug: er mag maar één bron zijn. Alle onderstaande plekken lezen
`is_new_until` / `is_new`, nergens anders.

- **Webshop-badge**: `templates/webshop/products/_content_grid.html` - via `product.is_new`.
- **Klant-account "Nieuwe producten"**: `accounts/views/shop_self_service.py:95`
  (`is_new_until__gte=today`) + `shop/templates/shop/account/bestellingen.html:111-133`.
- **Reminder-mails**: `accounts/services/__init__.py:139` (`is_new_until__gte=...`).
- **API read**: `api/serializers/webshop_catalog.py:96` (`is_new`, gedefinieerd op regel 60).
- **Schrijf-kant**: `api/serializers/product_mgmt.py:134` (`is_new_until`), via
  PATCH `/api/products/manage/` vanuit het productformulier.

## Badge-voorrang in de webshop

Er past maar één badge in de hoek van de productkaart. Vaste volgorde (besloten 2026-06-07):

> uitverkocht -> bijna-op -> nieuw -> personaliseer

Een nieuw product met lage voorraad toont dus "Bijna op", niet "Nieuw" (schaarste boven nieuwheid).
"Nieuw" wint wel van "Personaliseer".

## Hoe testen

- `python manage.py test products accounts api --keepdb -v0`
- Browser-render-check webshop: toggle aan -> opslaan -> "Nieuw"-badge zichtbaar; verlopen product
  (`is_new_until` in het verleden) zonder badge.

## Niet doen

- `badge_type` GEEN `'new'`-waarde meer geven. Die waarde is uitgefaseerd (COMMIT_3) - niet terugzetten.
- Geen tweede "nieuw"-bron herintroduceren. `is_new` / `is_new_until` is de enige bron; elke nieuwe
  read-side plek leest daarvan.
