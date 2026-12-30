# Invoice PDF access

## Wat

Factuur-PDFs (en credit-note-PDFs) zijn niet publiek toegankelijk via `/media/...`. Ze worden alleen geserveerd via een geauthenticeerde Django-route, met expliciete role-check.

## Waarom

Een factuur-PDF bevat klantnaam, adres, BTW-nummer, KvK-nummer, bestelinhoud en bedragen. Onder de AVG is dat persoonsgegevens; ze mogen niet via een raadbare URL voor de buitenwereld bereikbaar zijn. Voorheen serveerde Caddy `/media/*` zonder authenticatie en filenames waren voorspelbaar (`factuur-2026-001.pdf`), waardoor een buitenstaander met een gegokte URL een PDF kon downloaden zonder login.

## Hoe

- **Backoffice-route**: `orders:invoice_pdf` op pad `facturen/<int:invoice_id>/pdf/`, beveiligd met `BackofficeLoginRequiredMixin + RoleRequiredMixin(ROLE_OWNER)`. Tenant-isolatie via `Invoice.objects.get(pk=invoice_id, tenant=tenant)` - andere tenant -> 404.
- **Disk-filename**: bevat een onraadbaar UUID-suffix (8 hex chars) als defense-in-depth, gegenereerd door `orders.services.invoice_pdf_naming.make_pdf_filename`. Voorbeeld: `factuur-2026-001-a3f9c2d1.pdf`, credit: `creditfactuur-2026-005-c0ffee42.pdf`.
- **Mail-attachment-naam**: blijft schoon (`factuur-2026-001.pdf`, `creditnota-2026-005.pdf`). Gegenereerd los van de disk-filename via `msg.attach(...)` in `invoice_email.py`. Klant ziet geen UUID in zijn mailbox.
- **`/media/`-route**: Caddy serveert `/media/*` zonder authenticatie (productfotos, branding zijn publiek-by-design voor de webshop). Voor invoices is dat veilig door de onraadbare UUID-suffix in de filename; directory listing staat uit, dus een aanvaller zou de exacte UUID moeten kennen om een PDF te kunnen opvragen. Caddyfile-block (`path /media/tenants/*/invoices/*`) is geprobeerd in COMMIT_3 en gerevert in `e627db9b` wegens (1) Cloudflare-cache met 4u TTL die de Caddy-laag omzeilde en (2) een `path`-matcher die niet matchte zoals aangenomen.
- **Bestaande PDFs**: eenmalig hernoemd met UUID-suffix via `python manage.py rename_invoice_pdfs_uuid` (per tenant uitvoerbaar via `--tenant-id`, met `--dry-run` voor verificatie).

## Waar de code leeft

- **View**: `orders/views/invoice_download.py` (`InvoicePdfView`, `InvoiceDownloadView`).
- **URL**: `orders/urls.py` (`invoice_pdf` op `facturen/<int:invoice_id>/pdf/`).
- **Filename-helper**: `orders/services/invoice_pdf_naming.py` (1 functie: `make_pdf_filename`).
- **PDF-genererende services**: `orders/services/invoice_email.py` (`_ensure_pdf`), `orders/services/credit_note_service.py` (`_generate_and_store_pdf`).
- **Rename-script (one-shot)**: `orders/management/commands/rename_invoice_pdfs_uuid.py` met `--dry-run` + `--tenant-id` flags. Idempotent via regex `r"-[0-9a-f]{8}\.pdf$"` op de basename; per-invoice atomic transaction, year-directory wordt behouden (storage rechtstreeks aangesproken om `upload_to` te omzeilen).

## Hoe testen

- **Filename-helper**: `orders/tests_invoice_pdf_naming.py` (4 tests: format-regex, uniqueness, credit-prefix, deterministisch via mock).
- **Rename-script**: `orders/tests_rename_invoice_pdfs_uuid.py` (10 tests: legacy-rename + UUID-skip + dry-run + credit-prefix + year-preservation + missing-file + empty-pdf + idempotency + cross-tenant isolation + regex matcht credit).
- **View-isolatie + permission**: `orders/tests_invoice_list_api.py::InvoiceDetailApiTests` (response-veld-isolatie, 403 voor non-owner, 404 voor andere tenant) en bestaande tests voor `InvoicePdfView`.
- **Post-deploy** (per tenant, gefaseerd):
  - Dry-run: `python manage.py rename_invoice_pdfs_uuid --tenant-id <pk> --dry-run` -> bevestig "Would rename" regels.
  - Echte run: zonder `--dry-run`.
  - Idempotency-check: re-run, verwacht `0 renamed, N already UUID`.
  - Backoffice "PDF downloaden" via UI op een net-hernoemde factuur -> 200 + correcte PDF.
  - Cloudflare cache purge voor `/media/tenants/*/invoices/*` paden (gecachte oude URLs invalideren).
  - Test-invoice email versturen -> attachment in mailbox is `factuur-<nummer>.pdf` zonder UUID.

## Wat niet doen

- Geen `/media/...invoice...`-URL retourneren vanuit een API-response (lekt het pad via DevTools).
- Geen extern bereikbare endpoint zonder auth aanleggen voor andere `/media/tenants/*`-paden zonder evaluatie. Productfotos, logos en branding zijn nu publiek-by-design (shop toont ze); voor packbons/templates of nieuwe gevoelige assets eerst beoordelen.
- Geen UUID-suffix in de mail-attachment-filename stoppen. Klant moet schone naam blijven zien; de UUID is defense-in-depth voor het on-disk-pad, niet customer-facing.
- Geen Caddy-block (matcher `path /media/tenants/*/invoices/*`) toevoegen om filenames moot te maken. Eerdere poging (commit `66944b55`) werkte niet door Cloudflare-cache + path-matcher glob-semantics; gerevert in `e627db9b`. Defense-in-depth zit nu in de UUID-suffix zelf, niet in een infra-block.
- Geen `pdf_file.save(filename, ContentFile(...))` voor in-place rename. De `tenant_upload_path_yearly` callable injecteert dan de huidige jaar-directory, los van waar het bestand origineel staat (bv. 2024 -> 2026). Gebruik altijd `pdf_file.storage.save(target_path, ContentFile(...))` met expliciet pad inclusief parent-dir (patroon: rename-script).

## Status

Live op prod sinds 2026-05-19 (v2.11.0 release). Rename-script gedraaid voor 20 bestaande PDFs van tenant 1; idempotency bevestigd door tweede dry-run (`0 to rename, 20 already UUID`). Nieuwe PDFs krijgen automatisch UUID-suffix via `make_pdf_filename` aanroep in `_ensure_pdf` en `_generate_and_store_pdf`. Cloudflare cache purge voor `/media/tenants/*/invoices/*` paden is pending (4u-TTL loopt vanzelf leeg, geen actieve abuse-indicatie).
