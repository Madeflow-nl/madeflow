# Onboarding Playbook - Nieuwe Klant

**Doel**: Stap-voor-stap handleiding om een nieuwe bakkerij van nul naar live webshop te krijgen op MadeFlow.
**Rollen**: MadeFlow (jij) voert fase 1 en 3-4 uit, klant doorloopt fase 2 zelfstandig.

| Fase | Wie | Tijdsinschatting |
|------|-----|------------------|
| 1. Voorbereiding | MadeFlow | 15 min |
| 2. Wizard doorlopen | Klant | 30-45 min |
| 3. Samen testen | MadeFlow + Klant | 15 min |
| 4. Custom domain | MadeFlow | 10 min |

---

## Fase 1: Voorbereiding (MadeFlow, 15 min)

Technische setup die de klant niet ziet.

### 1.1 Scraper draaien (optioneel)

Als de klant een bestaande webshop heeft, draai de scraper om producten en branding over te nemen:

```bash
cd ~/webshop-scraper && python scraper.py <webshop-url>
```

Output komt in `output/<naam>/` met `seed.json`, productafbeeldingen en branding (logo, hero).

**Let op - branding submap bug**: logo en hero moeten in een `branding/` submap staan. Als de scraper ze in de root zet, verplaats ze handmatig:

```bash
mkdir -p output/<naam>/branding && mv output/<naam>/logo.png output/<naam>/branding/ && mv output/<naam>/hero.jpg output/<naam>/branding/
```

### 1.2 Tenant aanmaken

SSH naar de VPS en draai het `create_tenant` management command:

```bash
ssh deploy@prod-server
```

```bash
cd /srv/bakery-platform && docker compose -f docker-compose.prod.yml exec web python manage.py create_tenant --name "<Bakkerijnaam>" --domain "" --admin-email "<admin-email>" --admin-password "<tijdelijk-wachtwoord>"
```

Dit maakt in één keer aan: Tenant, admin user, VatCategories (laag/hoog/vrijgesteld), BrandKit, BakerySettings, PriceCategory (Particulier), systeemklant (Toonbankverkoop), PickupLocation, MaintenanceState.

**Let op**: `--domain ""` laat het domein leeg zodat de staging URLs actief worden (`{slug}.madeflow.nl`). Pas domain aan in fase 4 voor custom domain.

**Pas op**: zet het domein pas in fase 4 (na testen). Als het domein te vroeg wordt
ingesteld en de DNS niet naar de VPS wijst, werken afbeeldingen in emails niet
(logo, productfoto's). Staging URLs (`{slug}.madeflow.nl`) werken altijd.

**Verwachte output**:
```
  Aangemaakt: Tenant '<Bakkerijnaam>' (pk=<PK>)
  Aangemaakt: Admin user '<admin-email>'
  Aangemaakt: VatCategory 'Laag 9%'
  ...
  Tenant '<Bakkerijnaam>' klaar!
    Webshop:    https://<slug>.madeflow.nl
    Backoffice: https://<slug>-backoffice.madeflow.nl
    Admin:      <admin-email>
```

Noteer de tenant PK en slug.

**Alternatief** - handmatig via shell (als je meer controle nodig hebt):

```bash
docker compose -f docker-compose.prod.yml exec web python manage.py shell -c "from core.models import Tenant; t = Tenant.objects.create(name='<Bakkerijnaam>', slug='<slug>', domain='', hosting_mode='full', order_prefix='<PREFIX>', is_demo=False); print(f'Tenant {t.pk}: {t.get_shop_domain()}')"
```

### 1.3 Cloudflare routes toevoegen

Prod heeft geen wildcard-DNS: zonder deze twee routes geeft de host een kale
`404 Unknown domain` uit `core/middleware.py`, hoe goed de tenant er ook in staat.

Draai op de server:

```bash
ssh deploy@prod-server "docker exec bakery-platform-web-1 python manage.py shell -c \"
from platform_admin.cloudflare import add_staging_routes
print(add_staging_routes('<slug>').message)\""
```

Dit zet `<slug>.madeflow.nl` en `<slug>-backoffice.madeflow.nl` op de tunnel
(`platform_admin/cloudflare.py`). De functie is idempotent, dus opnieuw draaien is
veilig, en voegt in vóór de catch-all zodat de bestaande routes blijven staan.
`remove_staging_routes()` is de tegenhanger.

**Verificatie**: routes tellen voor en na (`_get_tunnel_config()`), catch-all nog als
laatste regel, en de afwijkende `potjes.madeflow.nl` (service `:3000`) nog intact.
Daarna `https://<slug>.madeflow.nl` en `https://<slug>-backoffice.madeflow.nl` openen:
je moet een lege webshop / login-pagina zien.

Handmatig kan ook, via Zero Trust > Networks > Tunnels > madeflow-tunnel >
Public Hostnames, met service `http://localhost:8080` op `madeflow.nl`. De tunnel is
remotely-managed (cloudflared draait met een token, er is geen
`/etc/cloudflared/config.yml`), dus dit kan alleen via de API of het dashboard,
niet op de VPS zelf.

### 1.4 Seed data importeren (optioneel)

Alleen als je in stap 1.1 de scraper hebt gedraaid.

Kopieer scraper output naar server en importeer:

```bash
scp -r ~/webshop-scraper/output/<naam>/ deploy@prod-server:/srv/bakery-platform/seed-data/
```

```bash
cd /srv/bakery-platform && docker compose -f docker-compose.prod.yml cp seed-data/<naam>/ web:/tmp/<naam>/ && docker compose -f docker-compose.prod.yml exec web python manage.py import_seed --tenant-id <PK> --path /tmp/<naam>/
```

Opties:
- `--dry-run` - preview zonder data aan te maken
- `--clear` - bestaande producten/categorieën verwijderen voor import
- `--skip-branding` - branding niet importeren

**Verwachte output**: X producten, X categorieën, X afbeeldingen, branding bijgewerkt.

**Verificatie**:

```bash
docker compose -f docker-compose.prod.yml exec web python manage.py shell -c "from branding.models import BrandKit; bk = BrandKit.objects.filter(tenant_id=<PK>).first(); print(f'logo: {bk.logo}, hero: {bk.hero_image}, accent: {bk.color_accent}')"
```

### 1.4b Recepten importeren (optioneel)

Recepten uit tenant 1 (Korenschoof) zijn geëxporteerd als herbruikbare seed. Deze bevatten 9 recepten, 26 ingrediënten en 6 categorieën met voordeegjes, composities en bereidingsstappen.

Het seed-bestand staat op de server: `/srv/bakery-platform/seed-data/recipes_seed.json`

**Importeren in een tenant:**

```bash
docker compose -f docker-compose.prod.yml cp seed-data/recipes_seed.json web:/tmp/recipes_seed.json && docker compose -f docker-compose.prod.yml exec web python manage.py import_recipes --tenant-id <PK> --path /tmp/recipes_seed.json
```

Opties:
- `--clear` — verwijder bestaande recepten, ingrediënten en categorieën voor import
- `--dry-run` — preview zonder data aan te maken

**Verwachte output**: 9 recepten, 26 ingrediënten, 6 categorieën, X composities.

**Eigen recepten exporteren** (bijv. om de seed te updaten):

```bash
docker compose -f docker-compose.prod.yml exec web python manage.py export_recipes --tenant-id 1 --output /tmp/recipes_seed.json && docker compose -f docker-compose.prod.yml cp web:/tmp/recipes_seed.json seed-data/recipes_seed.json
```

**Let op**: import resolvet op naam — ingrediënten en recepten die al bestaan (zelfde naam) worden overgeslagen. Bij `--clear` wordt alles eerst verwijderd.

### 1.5 Eigenaar uitnodigen

```bash
docker compose -f docker-compose.prod.yml exec web python manage.py shell -c "from core.services.staff_service import invite_staff; from core.models import Tenant; from django.contrib.auth.models import User; t = Tenant.objects.get(pk=<PK>); inviter = User.objects.get(username='madeflow'); staff = invite_staff(tenant=t, invited_by=inviter, email='<klant-email>', name='<Klantnaam>', role='owner'); print(f'Uitnodiging verstuurd naar {staff.user.email}')"
```

De eigenaar ontvangt een **MadeFlow-mail van de platformbeheerder** (`tenant=None`) met:
- Subject "Je webshop voor <Bakkerijnaam> staat klaar"
- Link naar `<slug>-backoffice.madeflow.nl/account/wachtwoord-instellen/{uid}/{token}/` (72 uur geldig)

De eigenaar stelt een wachtwoord in via de link en wordt daarna automatisch doorgestuurd naar de onboarding wizard.

### 1.5b Medewerker uitnodigen (door de eigenaar, in Instellingen > Bedrijf > Medewerkers)

De eigenaar nodigt medewerkers (Kassa/Medewerker/Bakker) uit via `/settings/medewerkers/`. Die krijgen een **tenant-branded mail van de bakkerij zelf** (`tenant=<tenant>`, afzender via `_get_from_email(tenant)`), géén MadeFlow-branding: subject "Je hebt toegang gekregen tot <Bakkerijnaam>", zelfde wachtwoord-link (72u).

### 1.5c Toegang herstellen (verlopen link / vergeten wachtwoord)

Op elke **actieve** medewerker-kaart staat een knop die een verse link mailt, met meebewegend label op `accepted_at`: nog nooit ingelogd = "Uitnodiging opnieuw sturen", al ingelogd = "Nieuwe wachtwoord-link sturen". Lost een verlopen uitnodigingslink (72u) of vergeten wachtwoord op zonder hulp van MadeFlow via de server. Zelfde rol-gebaseerde afzender als hierboven.

### 1.6 Demo invite versturen (alternatief voor 1.5)

Als je de klant een demo wil laten zien **zonder** de onboarding wizard (bijv. als sales-tool), maak dan een aparte demo-user aan en stuur een demo invite email:

**Stap 1: Demo-user aanmaken**

```bash
docker compose -f docker-compose.prod.yml exec web python manage.py shell -c "from core.models import Tenant, TenantStaff; from django.contrib.auth.models import User; t = Tenant.objects.get(pk=<PK>); u = User.objects.create_user(username='<slug>@madeflow.nl', email='<slug>@madeflow.nl', password='<wachtwoord>', first_name='<Naam>'); TenantStaff.objects.create(tenant=t, user=u, role=TenantStaff.ROLE_OWNER, is_active=True); print(f'Aangemaakt: {u.email} als owner van {t.name}')"
```

**Stap 2: Demo invite email versturen**

```bash
docker compose -f docker-compose.prod.yml exec web python manage.py send_demo_invite --tenant-id <PK> --name "<Voornaam>" --to "<klant-email>" --login-email "<slug>@madeflow.nl" --login-password "<wachtwoord>"
```

Opties:
- `--dry-run` — rendert de HTML naar stdout zonder te versturen (voor preview)

De email bevat:
- Persoonlijke intro met een foto van de platformbeheerder
- **"Bekijk je demo-webshop"** knop → `https://<slug>.madeflow.nl`
- **"Bekijk je backoffice"** knop → auto-login URL (signed token, 30 dagen geldig)
- Stap-voor-stap instructies met webshop + backoffice URLs
- Inloggegevens (email + wachtwoord) als backup
- Geruststelling ("niks kan kapot")

**Preview testen** (zonder te versturen):

```bash
docker compose -f docker-compose.prod.yml exec web python manage.py send_demo_invite --tenant-id <PK> --name "<Voornaam>" --to "<klant-email>" --login-email "<slug>@madeflow.nl" --login-password "<wachtwoord>" --dry-run > /tmp/demo_preview.html
```

Dan lokaal ophalen en openen:

```bash
scp deploy@prod-server:/tmp/demo_preview.html /tmp/demo_preview.html && open /tmp/demo_preview.html
```

**Let op**: de demo-user email (`<slug>@madeflow.nl`) hoeft niet te bestaan als mailbox — het is alleen een loginnaam. De invite email gaat naar `--to` (het echte emailadres van de klant).

**Verschil met 1.5 (eigenaar uitnodigen)**:
- 1.5 = klant doorloopt de onboarding wizard zelf (productie-flow)
- 1.6 = klant bekijkt een kant-en-klare demo (sales-flow)

Je kunt 1.6 eerst doen als demo, en later 1.5 als de klant klant wordt.

---

## Fase 2: Klant doorloopt wizard (Klant, 30-45 min)

De klant logt in op `<slug>-backoffice.madeflow.nl`. De `OnboardingMiddleware` redirect automatisch naar de 9-stappen wizard (sinds de juni-2026-redesign; Domein-stap toegevoegd vóór Live!, golive = STEPS-index 8). De klant kan terug navigeren naar eerder voltooide stappen, maar niet vooruit springen.

### Stap 0: Welkom

**Wat de klant ziet**: overzichtspagina met het aantal geïmporteerde producten (als seed data is geladen) en branding status. Geschatte doorlooptijd: 45 minuten.

**Actie**: lezen en doorklikken naar volgende stap.

### Stap 1: Uitstraling (Branding)

**Wat de klant ziet**: kleurenkiezer, font-keuze, tagline-invoer, logo- en hero-upload.

**Wat de klant invult**:
- **Accentkleur**: keuze uit 5 presets (goud, blauw, groen, roze, bordeaux) of eigen kleur via kleurenkiezer. Alle andere kleuren (achtergrond, tekst, knoppen) worden automatisch afgeleid via het K5-palet.
- **Font preset**: keuze uit beschikbare lettertype-combinaties (Google Fonts)
- **Tagline** (optioneel): verschijnt in de header van de webshop
- **Logo** (optioneel): wordt getoond in header en e-mails
- **Hero-afbeelding** (optioneel): grote afbeelding op de homepagina

**Aandachtspunt**: als de scraper een logo heeft geïmporteerd, staat dat al ingevuld. De klant kan het overschrijven met een betere versie.

### Stap 2: Bedrijfsgegevens

**Wat de klant ziet**: formulier met bedrijfsinformatie.

**Verplichte velden**: bedrijfsnaam, adres, postcode, plaats, telefoonnummer, notificatie-emailadres.

**Optionele velden**: KvK-nummer, BTW-nummer, IBAN.

**Aandachtspunt**: deze gegevens verschijnen op facturen; naam, adres, telefoon, e-mail, KvK- en BTW-nummer ook in de webshop-footer (IBAN niet). Met gevulde bedrijfsgegevens voldoet de webshop aan de website-eisen van Mollie (zichtbare bedrijfsidentiteit).

### Stap 3: Reviews (Google)

**Wat de klant ziet**: zoekfunctie om de bakkerij te koppelen aan een Google Places-vermelding.

**Wat de klant doet**:
- De bakkerij wordt automatisch gezocht op basis van bedrijfsnaam + adres
- Klant selecteert de juiste vermelding (toont rating en aantal reviews)
- Of overslaan als Google Reviews niet gewenst is

**Aandachtspunt**: dit koppelt de `google_place_id` aan de tenant. Reviews worden getoond op de webshop homepage.

### Stap 4: Bestelproces (Ordering)

**Wat de klant ziet**: drie genummerde blokken (redesign 2026-07): 1) Wanneer kunnen klanten bestellen? 2) Voor wie verkoop je? (klantgroepen) 3) Bijkomende kosten. De oude "Overzicht"-tabel is verwijderd.

**Blok 1 - Wanneer kunnen klanten bestellen?**:
- **Cutoff-tijd**: tot hoe laat bestellingen geplaatst kunnen worden (bijv. 20:00)
- **Besteldeadline**: minimaal aantal dagen voor afhaaldag (0-7)
- Productie-voorlooptijd (`production_lead_days`) en verlooptijd van onbetaalde bestellingen (`order_expiry_days`) zijn uit de wizard gesnoeid en staan nu als nette verborgen defaults; achteraf te wijzigen in de backoffice-instellingen.

**Blok 2 - Voor wie verkoop je? (per klantgroep = PriceCategory)**:
- Een standaard "Particulier" categorie is al aangemaakt (slug blijft `retail`; alleen de weergavenaam is Particulier)
- Elke klantgroep is een platte kaart met kop-band (naam + wie: particuliere/zakelijke klanten)
- Zelf-verklarende keuze-kaarten: **bezorging** (afhalen / bezorgen / allebei -> `fulfilment_mode`), **betaling** (direct online / afrekenen bij afhalen / op rekening), **BTW** incl/excl (`display_incl_vat`)
- **Korting-afleiding** (niet-standaardgroepen): eigen prijzen, of "Neem [groep] en haal er [x]% vanaf" (`source_category` + `discount_percentage`)
- Nieuwe B2B-categorieën aanmaken via de "+" knop, bestaande verwijderen via de verwijderknop

**Blok 3 - Bijkomende kosten** (tenant-breed, bovenop de productprijs):
- **Minimum bestelbedrag** (0 = geen minimum)
- **Verzendkosten** (0 = gratis bezorgen; maakt automatisch een verzendproduct aan)
- **Gratis verzending vanaf** (leeg = nooit automatisch gratis)
- Per-klantgroep afwijkend min-bedrag/verzendkosten zijn uit de wizard gesnoeid (verborgen defaults), achteraf per groep in te stellen in de backoffice

**Fulfilment-cascade**: instellingen worden toegepast in volgorde: klant-account override > klantgroep > tenant-standaard. Zie `pricing/services.py` voor de exacte logica.

**Aandachtspunten**:
- "Op rekening" is alleen beschikbaar voor B2B-categorieën en voor klanten met `allows_on_account` actief
- "Afrekenen bij afhalen" wordt automatisch verborgen als fulfilment op "alleen bezorgen" staat
- Minimaal bestelbedrag en gratis verzenddrempel kunnen ook per klantgroep apart ingesteld worden (buiten de wizard)

### Stap 5: Producten (Prijsmatrix)

**Wat de klant ziet**: tabelweergave van alle producten met per klantgroep een prijskolom en beschikbaarheids-toggle.

**Wat de klant doet**:
- **Prijzen aanpassen**: klik op een prijs in de matrix om te bewerken (per product per klantgroep)
- **Product aan/uit**: toggle om een product actief of inactief te maken
- **Beschikbaarheid per categorie**: toggle per combinatie product × klantgroep om aan te geven of dit product voor die groep beschikbaar is
- **Filteren**: op productcategorie
- **Nieuw product toevoegen**: naam, afbeelding (optioneel), gewicht (optioneel), categorie
- **Product archiveren**: soft-delete (is_archived=True), verdwijnt uit de lijst
- **Categorie toewijzen**: productcategorie wijzigen per product

**Aandachtspunt**: als seed data is geïmporteerd, staan alle producten al in de lijst. De klant hoeft alleen prijzen te controleren en producten aan/uit te zetten.

### Stap 6: Locaties

**Wat de klant ziet**: lijst van afhaallocaties met formulier voor toevoegen/bewerken.

**Wat de klant invult per locatie**:
- Naam (bijv. "Winkel Centrum")
- Adres
- Type: winkel, markt, wederverkoper, anders
- Telefoonnummer (optioneel)
- Afbeelding (optioneel, fallback naar Google Maps statische kaart)
- **Openingstijden per weekdag**: open/dicht toggle + van/tot tijden

**Aandachtspunten**:
- De eerste locatie wordt automatisch vooringevuld met de bedrijfsgegevens uit stap 2
- Er moet minimaal 1 actieve locatie zijn om door te gaan
- Locaties met gekoppelde bestellingen kunnen niet verwijderd maar wel gedeactiveerd worden

### Stap 7: Domein (capture-only)

**Wat de klant ziet**: 3 keuzes voor het webshop-adres — eigen subdomein (`bestellen.bakkerij.nl`, aanbevolen) / `<slug>.madeflow.nl` (snel starten) / heel eigen domein. Bij een eigen domein: het exacte DNS-record (CNAME) met kopieer-knop, een "stuur naar je websitebouwer"-mailto, en een status-tijdlijn.

**Aandachtspunten**:
- **Capture-only**: de wizard slaat `Tenant.domain` op maar zet **nooit** `domain_verified`. De DNS-verificatie + de Cloudflare-route + Caddy + TLS-activatie is admin/rood (fase 4), niet de wizard.
- Géén netwerk-call naar het opgegeven domein (geen SSRF); "stuur naar websitebouwer" is een `mailto:` (geen server-mail).
- Niet-blokkerend: live kan altijd op `<slug>.madeflow.nl`; het eigen domein komt erbij zodra de DNS klopt.

### Stap 8: Live!

**Wat de klant ziet**: overzichtspagina met status van alle voorgaande stappen + de koppelrijen:
- Producten: "X actief van Y totaal"
- Uitstraling / Bedrijfsgegevens / Locaties / Google Reviews: ingesteld/niet
- **Online betalingen (Mollie)**: gekoppeld of "Nog koppelen" + koppelknop (start de OAuth met `return_to="onboarding"`, keert terug in de wizard)
- **Boekhouding**: gekoppeld via provider, of koppelknoppen Moneybird/Exact (optioneel, niet-blokkerend)
- Harde blokkers (rood) + zachte waarschuwingen (geel), zie hieronder
- Links naar staging webshop en backoffice

**Actie**: klik op "Ga live!" om af te ronden — dit zet `onboarding_completed = True` en redirect naar het dashboard.

**Fail-closed grendel** (`onboarding/services.py::golive_readiness`, single source): live gaan kan **niet** zolang er een harde blokker is. Hard = geen actieve producten, geen afhaallocaties, of **online betalen (mollie) aangeboden terwijl Mollie niet gekoppeld is**. De grendel zit in twee lagen: de knop is `disabled` (buitendeur) én `post()` weigert te voltooien (vangnet). **Boekhouding én eigen domein blokkeren NOOIT** (zacht/display). Zachte waarschuwingen: bedrijfsgegevens/uitstraling leeg, producten zonder BTW of met prijs € 0,00, custom domein gezet (fase-4-specifiek).

---

## Fase 3: Samen testen (MadeFlow + Klant, 15 min)

### 3.1 Webshop controleren

Open de staging webshop op `https://<slug>.madeflow.nl`:
- [ ] Homepage toont hero, logo, accentkleur correct
- [ ] Producten zichtbaar en correct geprijsd
- [ ] Productcategorieën kloppen
- [ ] Afhaallocaties tonen op checkout-pagina
- [ ] Openingstijden kloppen per locatie

### 3.2 Testbestelling plaatsen

- [ ] Selecteer afhaallocatie en datum
- [ ] Voeg producten toe aan winkelwagen
- [ ] Checkout met Mollie test key (werkt voor alle tenants)
- [ ] Bestelbevestiging-email ontvangen
- [ ] Bestelling zichtbaar in backoffice dashboard

### 3.3 Email templates checken

- [ ] Bestelbevestiging-email bevat correcte gegevens
- [ ] Logo en kleuren kloppen in email

---

## Fase 4: Custom domain (MadeFlow, 10 min)

### 4.1 Domain instellen op tenant

```bash
docker compose -f docker-compose.prod.yml exec web python manage.py shell -c "from core.models import Tenant; t = Tenant.objects.get(pk=<PK>); t.domain = '<klantdomein.nl>'; t.save(update_fields=['domain']); print(f'Shop: {t.get_shop_domain()}'); print(f'Backoffice: {t.get_backoffice_domain()}')"
```

### 4.2 Cloudflare routes toevoegen

Voeg twee routes toe aan de tunnel:

| Subdomain | Domain | Service |
|---|---|---|
| `bestellen` | `<klantdomein.nl>` | `http://localhost:8080` |
| `backoffice` | `<klantdomein.nl>` | `http://localhost:8080` |

### 4.3 `.env` bijwerken

Op de VPS, voeg toe aan `/srv/bakery-platform/.env`:
- `ALLOWED_HOSTS`: `<klantdomein.nl>,bestellen.<klantdomein.nl>,backoffice.<klantdomein.nl>` toevoegen
- `CSRF_TRUSTED_ORIGINS`: `https://<klantdomein.nl>,https://bestellen.<klantdomein.nl>,https://backoffice.<klantdomein.nl>` toevoegen

### 4.4 Herstarten

```bash
cd /srv/bakery-platform && docker compose -f docker-compose.prod.yml down && docker compose -f docker-compose.prod.yml up -d
```

### 4.5 DNS omzetten

Klant wijzigt DNS: CNAME naar Cloudflare tunnel, of Cloudflare als nameserver.

**Dit is het point of no return** - de oude webshop is daarna niet meer bereikbaar op het domein.

### 4.6 Domain verificatie activeren

Pas na succesvolle DNS-verificatie:

```bash
docker compose -f docker-compose.prod.yml exec web python manage.py shell -c "from core.models import Tenant; t = Tenant.objects.get(pk=<PK>); t.domain_verified = True; t.save(update_fields=['domain_verified']); print(f'Domain geverifieerd: {t.get_shop_domain()}')"
```

Dit is het moment dat alle URLs (emails, media, links) overschakelen van staging naar het custom domain. Tot dit moment draait alles op de staging URLs.

### 4.7 Verificatie

- [ ] `https://bestellen.<klantdomein.nl>` toont de webshop
- [ ] `https://backoffice.<klantdomein.nl>` toont de backoffice
- [ ] Staging URLs (`<slug>.madeflow.nl`) blijven werken

---

## Bekende aandachtspunten

- **Scraper branding submap bug**: logo/hero moet in `branding/` submap staan, niet in root. Fix in scraper is backlog.
- **Container /tmp is vluchtig**: na container restart is `/tmp` leeg. Seed data altijd opnieuw kopiëren als nodig.
- **Cloudflare wildcards**: niet beschikbaar op huidige plan. Per tenant twee routes handmatig toevoegen (staging) + twee voor custom domain.
- **Mollie**: test key werkt voor alle tenants. Per-tenant live key instellen via `Tenant.mollie_api_key`. Mollie account aanvragen duurt 1-3 werkdagen - begin hier vroeg mee. Klant zonder Mollie kan dag 1 live met "afrekenen bij afhalen"; Mollie-aanvraag parallel begeleiden (KvK + zakelijke rekening nodig, Mollie keurt ook de website: bedrijfsgegevens-stap moet dan gevuld zijn).
- **Domain verificatie**: `Tenant.domain` kan te allen tijde worden ingevuld, maar URLs gebruiken het custom domain pas als `domain_verified=True`. Email from-adres wordt afgeleid van `mailgun_domain`, niet van `domain`. Dit voorkomt kapotte afbeeldingen en spam-markering.
- **Uitnodigingsemail afzender**: komt nu van `DEFAULT_FROM_EMAIL` (bestelling@koekenhuis.example). Moet MadeFlow afzender worden voor platform-emails. Backlog.
- **Wipe voor re-import**: `import_seed --clear` verwijdert alleen producten/categorieën. Bij volledige reset moet je ook orders, klanten, recepten, locaties, branding handmatig verwijderen. Automatiseren als management command is backlog.
- **Reserved slugs**: de volgende slugs kunnen niet gebruikt worden: www, api, mail, smtp, ftp, admin, staging, app, status, madeflow. Slug mag ook niet eindigen op `-backoffice`.

---

## Checklist per klant

### Fase 1: Voorbereiding (MadeFlow)
- [ ] Scraper gedraaid + branding submap gecheckt (of overgeslagen)
- [ ] Tenant aangemaakt via `create_tenant` (slug, naam, prefix)
- [ ] Cloudflare staging routes toegevoegd (shop + backoffice)
- [ ] Seed geïmporteerd via `import_seed` (of overgeslagen)
- [ ] Logo/hero aanwezig in BrandKit (als seed gebruikt)
- [ ] Recepten geïmporteerd via `import_recipes` (of overgeslagen)
- [ ] Eigenaar uitgenodigd via `invite_staff` (email verstuurd) **OF**
- [ ] Demo-user aangemaakt + demo invite verstuurd via `send_demo_invite`

### Fase 2: Wizard (Klant)
- [ ] Klant heeft wachtwoord ingesteld
- [ ] Stap 0: Welkom doorgelezen
- [ ] Stap 1: Uitstraling - accentkleur, font, logo
- [ ] Stap 2: Bedrijfsgegevens - naam, adres, KvK, BTW, IBAN
- [ ] Stap 3: Reviews - Google Places gekoppeld (of overgeslagen)
- [ ] Stap 4: Bestelproces - cutoff, klantgroepen, fulfilment per categorie, betaalwijzes per categorie
- [ ] Stap 5: Producten - prijsmatrix gecontroleerd, beschikbaarheid per categorie
- [ ] Stap 6: Locaties - minimaal 1 locatie met openingstijden
- [ ] Stap 7: Live! - wizard afgerond

### Fase 3: Testen (MadeFlow + Klant)
- [ ] Webshop gecontroleerd op staging URL
- [ ] Testbestelling geplaatst
- [ ] Checkout flow geverifieerd
- [ ] Email templates gecheckt

### Fase 4: Custom domain (MadeFlow)
- [ ] Domain ingesteld op tenant
- [ ] Cloudflare routes toegevoegd voor custom domain
- [ ] `.env` bijgewerkt (ALLOWED_HOSTS + CSRF_TRUSTED_ORIGINS)
- [ ] Container herstart
- [ ] DNS omgezet door klant
- [ ] `domain_verified = True` gezet na succesvolle DNS-verificatie
- [ ] Webshop + backoffice bereikbaar op custom domain
- [ ] Mollie live key ingesteld (als klant eigen account heeft)
- [ ] Seed data opgeruimd op server: `rm -rf /srv/bakery-platform/seed-data/<naam>/`
