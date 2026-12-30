# Lightspeed-koppeling (kassa)

## Wat

Een koppeling tussen MadeFlow en de **Lightspeed Retail (X-Series)** kassa van een bakker. In **fase 1** (deze feature) duwt MadeFlow zijn producten naar de Lightspeed-catalogus: zet je een product in MadeFlow, dan verschijnt het automatisch en bijgewerkt in de kassa. Eenrichting (MadeFlow -> Lightspeed), geen geld-stromen.

De koppeling is een **eigen integratie**, los van de boekhoudkoppeling. Een bakker heeft één boekhouding (`AccountingConfig`, OneToOne met één provider-veld) maar kan daarnaast een kassa hebben; die twee staan los van elkaar. De koppeling leeft daarom in een eigen app (`integrations`) met een eigen per-tenant config en een eigen kaart in de instellingen (tab "Kassa").

## Waarom

Bakkers als Bakkerij De Molen en De Akkerkeuken werken in de winkel met een Lightspeed-kassa. Producten dubbel onderhouden (een keer in MadeFlow, een keer in de kassa) is foutgevoelig werk. Met deze koppeling is MadeFlow de bron en stroomt de catalogus automatisch door. Het is bovendien een concrete, demobaarde belofte uit de verkoopgesprekken van 23 juni 2026.

## Scope

**Fase 1 (deze feature):**
- OAuth-koppeling per tenant (verbinden, token-refresh, ontkoppelen).
- Producten pushen: alles wat te koop is (`is_active` en niet `is_archived` en niet `is_shipping_fee`). `hide_from_webshop` telt mee (toonbank-only is ook te koop).
- Varianten: elk als een eigen Lightspeed-product (eigen SKU/prijs).
- Idempotent (per-product mapping op `source_id` = MadeFlow-product-id), read-back-geverifieerd, fail-closed.
- BTW per bakker detecteren (tax-inclusief vs tax-exclusief store) en `VatCategory` -> Lightspeed-`tax_id` mappen. Geen match = product overslaan + melden.
- Levenscyclus: gearchiveerd/inactief in MadeFlow -> `is_active=false` in Lightspeed.
- Eerste vulling bij koppelen: meteen alle te-koop-producten (wachtrij, rate-limit-bewust).

**Buiten fase 1 (later):**
- **Fase 2**: bestellingen/verkopen naar de kassa (als *parked sale*: vooruit besteld, nog niet betaald, in de winkel afgerekend). Raakt geld, loopt over het oudere v0.9-pad, en moet op locatie getest worden.
- **Fase 1.5**: per-product/per-categorie instellen wat naar de kassa gaat, via hetzelfde mechanisme als de eigen-kassa-zichtbaarheid (`ProductCategory.show_in_pos`).
- Terug-sync via webhooks, customer-sync, voorraad/omzet teruglezen.
- Andere Lightspeed-edities (R-Series, K-Series). Aanname is X-Series Retail.

## Hoe (architectuur)

Het code-patroon is geleend van de boekhoud-sync (`orders/services/providers/` + dispatcher), maar met een **eigen** config:

- **App**: `integrations` (toekomstvast; een tweede extern systeem haakt later naast Lightspeed in). Lightspeed-specifiek onder `integrations/services/lightspeed/`, modellen in `integrations/models/lightspeed.py`.
- **Config** (per tenant): `LightspeedConfig` (OneToOne tenant) met versleutelde OAuth-tokens (`enc::`-prefix, Fernet, via `core/services/encrypted_credentials.py`), `domain_prefix`, status, een sync-aan/uit-toggle en de gecachete BTW-mapping.
- **Mapping**: `LightspeedProductLink` (per tenant+product) houdt het Lightspeed-product-id en een hash bij voor idempotentie en no-op-skip. `LightspeedSyncLog` voor de audit.
- **OAuth**: cross-domain connect/callback zoals Mollie (`payments/mollie_oauth.py`), authorize op `secure.retail.lightspeed.app/connect`, token op `{domain_prefix}.retail.lightspeed.app/api/1.0/token`, scope `products:write`. `domain_prefix` komt uit de callback en wordt per tenant opgeslagen.
- **Trigger**: een nieuwe `post_save`-receiver op Product (in `integrations/apps.py:ready()`) enqueuet een Celery-taak, met een guard tegen de rating-save-loop en alleen voor tenants met een actieve koppeling.
- **UI**: koppel-kaart op een eigen tab "Kassa" in de instellingen, in de stijl van de Mollie-/boekhoudkaart.

## Security en grenzen

- Eigen koppeling, geen vierde boekhoud-provider (semantisch los; een tenant kan beide hebben).
- Tokens via `enc::`/Fernet; `client_id`/`client_secret` global via SOPS-secrets (`LIGHTSPEED_*`), nooit in code.
- Fail-closed: ontbrekende config/creds/tax-match = stoppen, niet half pushen. De 200 op een create is niet de waarheid; read-back (GET) is dat wel.
- Input via Django Forms (ADR-0002, één pad); function-views onder de owner-gate; redirects via `url_has_allowed_host_and_scheme`.
- Tenant-isolatie op alle modellen; `log_activity()` op verbinden/ontkoppelen/sync-toggle.

## Externe afhankelijkheden (eigenaar)

Live-werking (niet de bouw) hangt op:
1. Een Lightspeed OAuth-app (client_id/secret/redirect_uri) in het X-Series developer-portal -> in SOPS. Snelle test: een Personal Token van één winkel.
2. Een X-Series testaccount/demo-store om de echte push + BTW-detectie + update-pad te verifiëren.
3. Editie-bevestiging van De Molen en De Akkerkeuken (screenshots van het opstartscherm).

## Plan en commits

Plan: `docs/plans/PLAN_LIGHTSPEED_PRODUCTEN_FASE1.md`. Commitplan: `docs/commitplan/lightspeed_producten_fase1/`.
