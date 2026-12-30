# Design System — MadeFlow Platform

**Status**: LEVEND DOCUMENT — groeit mee met de frontend
**Branch**: `platform`
**Scope**: Volledig platform (webshop + backoffice)
**Eigenaar**: de productowner
**Laatste update**: 20 maart 2026
<!-- TODO(productowner): DESIGN_SYSTEM.md niet inhoudelijk gecontroleerd op token-wijzigingen sinds februari 2026 -->

---

## 0. Waarom dit document

Dit is het ene design-document voor het hele MadeFlow platform. Elke bakkerij krijgt een eigen webshop en backoffice via MadeFlow. De look & feel verschilt per bakkerij (logo, kleuren, font), maar het **systeem** is identiek.

- **Webshop** (bestellen.{bakkerij}.nl) — klantgericht, mobile-first. Het gevoel van de toonbank.
- **Backoffice** — de werkplek van de bakker. Desktop-first, mobiel bruikbaar voor snelle checks.

Beide gebruiken hetzelfde K5 tokensysteem en dezelfde visuele taal. Dit document legt vast:

- **Wat** de bouwstenen zijn (tokens, componenten, patronen)
- **Waarom** ze er zo uitzien (ontwerpprincipes)
- **Hoe** ze zich gedragen (states, interacties, responsive regels)

BrandKit levert de kleuren en het logo. Dit document levert de structuur waarin die kleuren leven.

---

# DEEL 1: GEDEELDE BASIS

Alles in dit deel geldt voor zowel webshop als backoffice.

---

## 1. Ontwerpprincipes

### Platformbreed

| # | Regel | Betekenis |
|---|-------|-----------|
| 1 | **Diepte zonder drukte** | Interactieve elementen hebben diepte via tinted shadows en lift bij hover, press bij active. Flat kleuren, geen gradients. Geen ambient animaties. |
| 2 | **Warm, niet klinisch** | Zachte schaduwen, warme tinten, ronde hoeken. De interface voelt ambachtelijk, niet corporate. |
| 3 | **Duidelijk, niet druk** | Eén accent-kleur domineert. Hiërarchie via grootte en gewicht, niet via kleur-explosies. Witruimte is een ontwerpkeuze, geen restruimte. |
| 4 | **Hergebruik voor je verzint** | Eerst grep bestaande componenten, eerst kijk in `mf-ui-kit.html` en `BACKOFFICE_UI_KIT.md`. Nieuw component pas met expliciete reden waarom bestaand niet past. |

### Webshop-specifiek

| # | Regel | Betekenis |
|---|-------|-----------|
| 4 | **Mobile-first, niet mobile-also** | Ontwerp voor de duim. 44px minimum tap targets. Drawer in plaats van overlay. Sticky bars voor cruciale acties. Desktop is de bonus, niet andersom. |
| 5 | **Vertrouwen, niet twijfel** | De klant weet altijd: wat kost het, wat zit er in de wagen, wat is de volgende stap. Totaal altijd zichtbaar. Foutmeldingen menselijk. Bevestigingen onmiddellijk. |
| 6 | **Het gevoel van de toonbank** | De webshop voelt als bestellen bij de bakker zelf. Warm, eerlijk, geen haast. De interface ademt vakmanschap — niet door opvallend design, maar door zorgvuldige details die je onbewust opmerkt. |

### Backoffice-specifiek

| # | Regel | Betekenis |
|---|-------|-----------|
| 7 | **Desktop-first ontworpen, mobiel volwaardig bruikbaar** | Bakker werkt vanaf werkplek in de bakkerij, niet alleen vanaf bureau. Elke backoffice-pagina werkt op 375px breed zonder horizontale scroll, klik-targets 44px minimum, leesbaar zonder zoomen. Sommige flows zijn mobile-first (productie raadplegen, order checken aan balie, dashboard-glance). Configuratie-flows mogen desktop-first blijven. Zie de "Backoffice flow-classificatie" subsectie hieronder voor concrete categorieen. |
| 8 | **Functioneel eerst** | Elk element dient een doel. Geen decoratie omwille van decoratie. |
| 9 | **Dashed borders** | Op order-items en prijsopbouw (bonnetje-gevoel). |

### Backoffice flow-classificatie

Niet elke backoffice-flow heeft dezelfde mobiel-behoefte. Drie categorieen:

- **Mobile-first**: productie-overzicht, order-detail-view, dashboard stat tiles, kassa-handelingen, "check snel even" flows. Ontwerpen voor 375px, desktop is de bonus.
- **Mobile-also**: order-lijst, klantenlijst, recepten-overzicht. Desktop-first ontworpen, mobiel bruikbaar via kaartweergave (zie `BACKOFFICE_TABLE_SPEC.md`).
- **Desktop-only acceptabel**: settings, branding-configuratie, bulk-imports, complexe reports. Mobiel hoeft niet, wel duidelijke melding "deze functie werkt op desktop".

---

## 2. Kleurensysteem (K5)

Kleuren worden niet hardcoded maar via het **K5 kleurensysteem** toegewezen — 16 benoemde velden in het BrandKit model. BrandKit vult de concrete waarden in per bakkerij. Dit document beschrijft de rollen en verhoudingen; de technische implementatie borgt dat ze overal beschikbaar zijn.

### K5 schema (16 velden)

Het BrandKit model (`branding/models.py`) bevat 16 kleurvelden. Dit is de single source of truth.

| Code | Modelveld | Ontwerprol | Default | Waar toegepast |
|------|-----------|-----------|---------|----------------|
| A | `color_accent` | Primaire accentkleur | `#c9a961` | Knoppen, logo, links, geselecteerde states, kalender beschikbare dagen |
| B | `color_accent_light` | Accent licht | `#e5d4a8` | Achtergrond geselecteerde tiles, checkbox checked, hover-hints |
| C | `color_background` | Pagina-achtergrond | `#faf8f4` | Body achtergrond, lichtste tint |
| D | `color_background_light` | Achtergrond licht | `#ffffff` | Card achtergrond, hover-achtergronden, input achtergrond |
| E | `color_background_dark` | Achtergrond donker | `#f5f1eb` | Sectie-achtergronden, active states, tab hover |
| F | `color_text_accent` | Tekst accent / donker accent | `#a6893f` | Accent-hover, prijzen (korstgoud), donkere accent-variant |
| G | `color_text` | Primaire tekst | `#3d3526` | Koppen, labels, body text, hoogste contrast |
| H | `color_text_light` | Lichte tekst | `#7a6f5f` | Subtitels, omschrijvingen, hulptekst, nav links |
| I | `color_border` | Randkleur | `#d4c5b0` | Placeholder tekst, disabled states, niet-beschikbare kalenderdagen |
| J | `color_border_light` | Randkleur licht | `#e8ddd0` | Standaard randen van kaarten, inputs, tiles |
| K | `color_success` | Succes | `#6b8e5a` | "Toegevoegd" feedback, gratis verzending, groene vinkjes |
| L | `color_warning` | Waarschuwing | `#d4a574` | Waarschuwingsmeldingen |
| M | `color_danger` | Fout/gevaar | `#c17a6b` | Foutmeldingen, verwijder-hover |
| N | `color_text_button` | Knoptekst | afgeleid | Tekst op accent-gekleurde knoppen, selected kalenderdag. **Afgeleid**: wit (#ffffff) of donker (#1a1a1a) op basis van WCAG AA contrast met knopkleur. Nullable in DB — None = berekend door derive_palette() |
| O | `color_button` | Knopkleur | afgeleid | Primaire knop achtergrond. **Afgeleid**: accent kleur, eventueel bijgesteld voor contrast. Nullable in DB — None = berekend door derive_palette() |
| P | `color_button_hover` | Knop hover | afgeleid | Hover state van primaire knop. **Afgeleid**: donkerdere variant van knopkleur (min 6pt lightness verschil). Nullable in DB — None = berekend door derive_palette() |

### Mapping: K5 velden → CSS custom properties

De CSS variabelen in templates zijn afgeleid van de K5 velden. Sommige design system rollen zijn **berekend** (opacity-varianten) in plaats van direct uit een K5 veld.

| CSS variable | Bron | Berekening |
|-------------|------|------------|
| `--color-accent` | A (`color_accent`) | Direct |
| `--color-accent-light` | B (`color_accent_light`) | Direct |
| `--color-background` | C (`color_background`) | Direct |
| `--color-background-light` | D (`color_background_light`) | Direct |
| `--color-background-dark` | E (`color_background_dark`) | Direct |
| `--color-text-accent` | F (`color_text_accent`) | Direct |
| `--color-text` | G (`color_text`) | Direct |
| `--color-text-light` | H (`color_text_light`) | Direct |
| `--color-border` | I (`color_border`) | Direct |
| `--color-border-light` | J (`color_border_light`) | Direct |
| `--color-success` | K (`color_success`) | Direct |
| `--color-warning` | L (`color_warning`) | Direct |
| `--color-error` | M (`color_danger`) | Direct. Let op: de palette-sleutel heet `danger`, de CSS-variabele `--color-error`. `--color-danger` bestaat niet. |
| `--color-text-button` | N (`color_text_button`) | Afgeleid als leeg: wit of donker op basis van contrast met knopkleur |
| `--color-button` | O (`color_button`) | Afgeleid als leeg: accent kleur, bijgesteld voor WCAG AA |
| `--color-button-hover` | P (`color_button_hover`) | Afgeleid als leeg: donkerdere variant van knopkleur |

### Technische route

Hoe K5 kleuren van database naar pixel komen:

```
BrandKit model (Django admin)
    │
    ├─► branding/services.py: get_color_tokens() → dict met 16 K5 velden
    │
    ├─► branding/views.py: /branding/brandkit.css → CSS custom properties (gecached, ETag)
    │
    ├─► core/context_processors.py: brandkit() → kleuren + tenant-data in alle templates
    │
    ├─► templates/webshop/base.html → CSS custom properties via context processor
    │
    ├─► templates/admin/base_site.html → Django admin overschrijft :root met K5-waarden
    │
    └─► BrandKit.load() + get_packbon_color_*() → PDF/pakbon met fallback naar K5
```

**Oude aliassen** (`color_primary` / `color_primary_light` / `color_primary_dark`) zijn opgeruimd in issue #44. Alles loopt nu via de K5-namen.

### derive_palette() - automatische kleurafleiding

Het systeem kan alle 16 K5 tokens afleiden uit 1 accentkleur. Dit wordt gebruikt in:
- Tenant Settings (bakker kiest 1 kleur, rest wordt berekend)
- Onboarding (automatisch palet genereren)

**Algoritme** (Python: `branding/services.py`, JS: `static/js/palette.js` - exact dezelfde formules):

1. **Input**: 1 hex kleur (de accentkleur)
2. **Conversie**: hex naar HSL
3. **Afleiding per groep**:
   - Achtergronden: zelfde hue, zeer lage saturatie, hoge lightness (95-100%)
   - Tekst: zelfde hue, lage saturatie, lage lightness (15-25%)
   - Borders: zelfde hue, lage saturatie, medium lightness (75-85%)
   - Knoppen: zie stap 4 (adaptieve logica)
   - Status kleuren: vaste hue's (groen/oranje/rood), aangepaste saturatie
4. **Adaptieve knopkleuren** (tokens N/O/P):
   - **O (button)**: accent kleur behouden voor merkidentiteit. Bij onvoldoende contrast met zowel wit als donker: accent minimaal donkerder gemaakt zodat wit leesbaar is. Zeer donkere knoppen (L<28) worden opgetild naar L=35 als contrast behouden blijft.
   - **N (text_button)**: adaptief — wit (#ffffff) als contrast met knopkleur ≥ 4.5:1, anders donker (#1a1a1a). Garandeert leesbare knoptekst op elke accentkleur.
   - **P (button_hover)**: donkerdere variant van knopkleur, minimum 6pt lightness verschil, saturatie licht verhoogd.
5. **Contrast check**: `ensure_contrast()` controleert elke tekst-op-achtergrond combinatie tegen WCAG AA (4.5:1 ratio). Bij onvoldoende contrast wordt de lightness iteratief bijgesteld.
6. **Output**: dict met alle 16 K5 hex waarden

**Tokens N/O/P in de database**: deze drie kleurvelden zijn nullable in het BrandKit model. Bij `None` (default) worden ze on-the-fly berekend door `derive_palette()`. Een bakker kan ze handmatig overschrijven via Django admin, maar standaard worden ze niet opgeslagen.

**Client-side sync**: `palette.js` bevat `derivePalette(accentHex)` met exact dezelfde HSL-formules. Wordt gebruikt voor live preview in tenant settings - de bakker ziet direct het resultaat van een kleurwijziging zonder server round-trip.

### Aanvullende design-rollen (afgeleide kleuren)

Naast de 16 K5 velden gebruikt het design system enkele **afgeleide rollen** die niet in het model zitten maar server-side berekend worden in Python (`branding/services.py: get_derived_color_tokens()`).

Deze worden via de context processor (`brandkit_derived`) als CSS custom properties beschikbaar gesteld in `templates/webshop/base.html`. Dit garandeert browser-compatibiliteit (geen CSS `color-mix()` nodig).

| Afgeleide rol | CSS variable | Bron | Berekening |
|---------------|--------------|------|------------|
| Accent light bg | `--accent-light-bg` | A | `rgba(accent, 0.08)` |
| Accent border | `--accent-border-color` | A | `rgba(accent, 0.25)` |
| Green dark | `--green-dark` | K | 15% donkerder (mix met zwart) |
| Red light bg | `--red-light-bg` | M | `rgba(danger, 0.06)` |
| Green light bg | `--green-light-bg` | K | `rgba(success, 0.08)` |
| Tinted shadow | `--shadow-color` | A | `rgba(accent, 0.08)` |
| Hover tint | `--hover-tint` | A | `rgba(accent, 0.06)` |
| Footer bg | `--footer-bg` | G | `color_text` 35% lichter (beschikbaar maar niet gebruikt in webshop footer) |
| Footer accent | `--footer-accent` | B | `color_accent_light` (beschikbaar maar niet gebruikt in webshop footer) |
| Footer tekst | `--footer-text` | J | `color_border_light` (beschikbaar maar niet gebruikt in webshop footer) |

#### Webshop-scoped kleuren (alleen de publieke webshop)

Vijf vars die de tenant los van de globale tokens kan instellen (velden `shop_color_background`/`shop_color_tile`, leeg = afgeleid). Tekst kantelt per vlak/rol mee via `pick_readable_text()` (hoogste-contrast, donker vs wit). Backoffice/kassa/e-mail raken ze niet. Zie `docs/features/branding.md` → "Webshop-scoped kleuren".

| Afgeleide rol | CSS variable | Fallback (leeg veld) | Berekening tekst |
|---------------|--------------|----------------------|------------------|
| Webshop-pagina bg | `--shop-bg` | `colors["background"]` (C) | — |
| Product-tile bg | `--shop-tile` | `colors["background_light"]` (D, = live `.card`) | — |
| Paginatekst | `--shop-text` | — | `pick_readable_text(shop-bg, text)` |
| Tile naam/prijs | `--shop-card-text` | — | `pick_readable_text(shop-tile, text_accent)` |
| Tile gedempt | `--shop-card-muted` | — | `pick_readable_text(shop-tile, text_light)` |

### Hardcoded uitzonderingen (backoffice)

Deze whitelist is canonical. Nieuwe hex toevoegen aan de codebase vereist een entry hier; defaults is K5-token gebruiken. Tier 4 kleur-migratie (2026-05-04) heeft de lijst structureel uitgebreid op basis van `docs/plans/baselines/tier-4-kleur-mapping.md`.

**Universele kleuren**

- `#fff` / `#ffffff`: wit waar functioneel "absoluut wit" bedoeld is (knop-tekst op accent, badge-tekst, modal-bg). Niet aanpassen via brandkit.
- `#000`: zwart, zelden gebruikt buiten overlay-rgba.

**Maintenance / system banners**

- Maintenance banner bg: `#fff3cd`, border: `#ffc107`, tekst: `#856404`. Bootstrap-style alert-conventie, externe kleur-set.

**Status-badges** (specifieke kleur-tints per orderstatus, geen K5-equivalent):

- Processing badge: `rgba(234,179,8,.12)` bg, `#92400e` tekst.
- Success badge: `rgba(90,138,74,.12)` bg.
- Error / cancelled badge: `rgba(176,90,74,.1)` bg.
- Error light bg variant: `#fee2e2` (mogelijk later naar `--red-light-bg` afgeleide).
- Warning light bg variant: `#fef3c7`.
- Success light bg variant: `#dcfce7` (mogelijk later naar `--green-light-bg` afgeleide).

**Klantgespecificeerd**

- Opm-tag (klantopmerking): `#d07030`, gedefinieerd als CSS-var `--opm-color`. Specifieke kleur voor "klant heeft opmerking", niet uit K5 (geen functionele rol).

**Rapportage-grafiek** (`reports.css`, scope `.page-container` op de rapportage-pagina)

- `--mf-green: #5a8a4a`: MadeFlow-merkgroen voor de datalijn van de lijngrafiek (= bestaande success-tint-basis rgb(90,138,74)). Bron: `static/landing/css/landing.css`.
- `--mf-green-dark: #4a7340`: donkere variant voor piek-label + groene trend-chip-tekst op de faint success-tint; >= 4,5:1 contrast.
- `--chip-red-text: #a8543f`: donkerrode trend-chip-tekst op de faint error-tint; >= 4,5:1 contrast.

**Overlays en schaduwen**

- Dialog overlay: `rgba(0,0,0,.4)`.
- Toast shadow: `rgba(0,0,0,.12)`.
- Sidebar overlay (mobiel): `rgba(0,0,0,.7)`.
- Badge border voor contrast op gekleurde bg: `rgba(0,0,0,0.15)`.

**Role-colors** (recepten, gedefinieerd in main.css `:root`):

- `--role-prep-color: #5a8a4a` — voorbereiding (groen).
- `--role-main-color: #b8860b` — hoofddeeg (goud).
- `--role-finish-color: #7a6b8a` — afwerking (paars).
- Plus afgeleide bg/border varianten via rgba.

**Extra utility-tokens** (gedefinieerd als CSS-var, raw hex alleen in `:root`):

- `--color-neutral: #9a8d7e` — warm taupe voor neutrale badges/accenten.
- `--color-temp: #b86e2a` — temperatuur-indicatie.
- `--color-warning-light: #f59e0b` — felle warning-variant.

**Externe merken**

- `--color-whatsapp: #25D366` — WhatsApp logo-kleur, externe merk.

### Kleurverhoudingen

```
Licht ──────────────────────────────────────────── Donker

bg-page → bg-card-light → bg-card → bg-card-dark → text-secondary → text-primary
                                                                          │
                                                          accent (apart pad, eigen helderheid)
```

- **Achtergronden** vormen een ladder van licht naar donker (4 treden)
- **Tekst** heeft twee niveaus (primary + secondary)
- **Accent** staat los van de licht-donker ladder — het is de kleur van de bakkerij
- **Borders** zitten qua helderheid tussen achtergrond en tekst in

### Vuistregels voor nieuwe kleuren

1. Nooit een nieuwe kleur toevoegen als een bestaande K5-rol het dekt
2. Nieuwe afgeleide rollen zijn OK (opacity-varianten, donkerder/lichter) — maar de **bron** moet altijd een K5 veld zijn
3. Accent (A) is de énige "merk-kleur" — al het andere is neutraal/warm
4. Green (K) en red (M) zijn functioneel, niet decoratief
5. Bij twijfel: gebruik text-secondary (H) of border-light (J)
6. Hardcoded hex-waarden in CSS = fout. Altijd via custom property die uit K5 komt

---

## 3. Typografie

### Drie fontrollen

Alle drie font-rollen zijn configureerbaar via BrandKit (`branding/models.py`):

| Rol | Variable | BrandKit veld | Gebruik | Karakter |
|-----|----------|---------------|---------|----------|
| **Heading** | `--font-heading` | `font_family_heading` | Logo, productnamen, paginatitels, kalender maandnaam | Persoonlijkheid. Dit is de "stem" van de bakkerij. Mag speels, mag sierlijk, mag bold. |
| **Body** | `--font-body` | `font_family` | Productomschrijvingen, langere teksten, hero-ondertitel | Leesbaarheid. Serif of sans-serif — afhankelijk van bakkerij-karakter. |
| **UI** | `--font-ui` | `font_family_ui` | Labels, knoppen, navigatie, prijzen, formulieren, micro-copy | Functionaliteit. Default: system sans-serif stack. Altijd goed leesbaar op kleine formaten. |

### Font presets

Bakkerijen kiezen uit vier voorgedefinieerde font-presets via `BrandKit.font_preset`. Elk preset bepaalt heading, body en UI font in een keer:

| Preset | DB value | Heading | Body | UI | Karakter |
|--------|----------|---------|------|----|----------|
| **Ambachtelijk** | `artisan` | Caveat | Libre Baskerville | Inter | Speels, handgeschreven, warm |
| **Klassiek** | `classic` | Fraunces | Source Serif 4 | Inter | Verfijnd, traditioneel, sierlijk |
| **Modern** | `modern` | DM Sans | DM Sans | Inter | Strak, clean, eigentijds |
| **Speels** | `playful` | Baloo 2 | Quicksand | Inter | Vrolijk, rond, toegankelijk |

De presets zijn gedefinieerd in `branding/services.py: FONT_PRESET_MAP`. Google Fonts URL wordt automatisch samengesteld per preset via `get_google_fonts_url()`.

De Koekenhuis test-shop gebruikt preset "artisan" (Caveat + Libre Baskerville + Inter).

Andere bakkerijen krijgen een ander preset via BrandKit. Het systeem blijft gelijk.

### Typografie-schaal (webshop)

| Element | Font-rol | Grootte desktop | Grootte mobile | Gewicht | Extra |
|---------|----------|----------------|----------------|---------|-------|
| Paginatitel (h1) | Heading | 32-44px | 26-32px | 700 | Accent-kleur |
| Productnaam (card) | Heading | 28px | 19px | 700 | Accent-kleur |
| Sectielabel | UI | 11px | 11px | 700 | Uppercase, letter-spacing 1.5px |
| Body tekst | Body | 13-14px | 12-13px | 400 | Line-height 1.55 |
| Knoptekst | UI | 12-13px | 12px | 700 | Uppercase, letter-spacing 1.2px |
| Prijs | UI | 16-20px | 16px | 700 | Korstgoud-kleur |
| Prijseenheid | UI | 11px | 11px | 400 | Text-secondary |
| Nav links | UI | 11px | 13px | 500-600 | Uppercase, letter-spacing 1.8px |
| Hulptekst | UI | 10-11px | 10-11px | 400-500 | Text-secondary |
| Foutmelding | UI | 11px | 11px | 400 | Red |
| Tags/badges | UI | 10px | 10px | 500 | Met 4px radius |

### Backoffice font-mapping

In de backoffice domineert `--font-ui` — het is een functionele werkplek, niet een merkervaring.

| Token | Backoffice doel |
|-------|-----------------|
| `--font-heading` | Logo, pagina-titels, summary values |
| `--font-body` | Niet actief gebruikt (UI-heavy omgeving) |
| `--font-ui` | Alles: sidebar, tabellen, formulieren, knoppen |

### Typografie-regels

1. **Heading font alleen voor identiteit**: logo, productnamen, paginatitels, kalender maandnaam. Nooit voor formulierlabels of knoppen.
2. **UI font voor alles functioneels**: alles waar de gebruiker mee interacteert of wat informatie geeft.
3. **Body font voor verhalen**: productomschrijvingen, "over ons", langere teksten.
4. **Uppercase + letter-spacing** alleen voor: sectielabels, knopteksten, nav-links. Nooit voor lopende tekst.
5. **Italic** alleen voor: subtekst onder ingrediënten ("* = biologisch"), hero-ondertitel. Spaarzaam.

---

## 4. Spacing & sizing

### Basisraster

Spacing is gebaseerd op een **4px grid**. Gangbare waarden:

| Token | Waarde | Gebruik |
|-------|--------|---------|
| xs | 4px | Margins tussen icon en tekst |
| sm | 6-8px | Padding in compacte elementen, gap in tags |
| md | 10-12px | Gap in grids, padding in tiles |
| lg | 14-16px | Sectie-padding, card-padding |
| xl | 20-24px | Pagina-padding, grote secties |
| 2xl | 28-32px | Ruimte tussen grote blokken |
| 3xl | 40px | Hero padding, footer padding |

### Touch targets

**Minimaal 44×44px** voor alles wat je aantikt op mobile:
- Knoppen
- Kalender cellen
- Navigatiepijltjes
- Quantity +/- knoppen
- Category tabs
- Location tiles (veel groter, maar minimaal 44px hoog)

### Border radius

Vier niveaus plus radio-uitzondering. Backoffice-ladder geldt platformbreed: geen 12px, 20px of pill (50px) meer.

| Waarde | Waar |
|--------|------|
| 4px | Badges, tags, status-pills, allergeen-tags, inbox-badge, sidebar-badge, kbd-indicator |
| 6px | Cart-count, avatars, icon buttons, week-day-chips, checkbox, inbox-dot, kleine vierkant-vormige indicatoren |
| 8px | Knoppen, inputs, toasts, quantity-counters, tiles, toggle-switch |
| 10px | Cards, dialogen, secties, containers, drawer-corners |

Uitzondering: **radio button** behoudt 50% (cirkel) als functioneel onderscheid t.o.v. checkbox. Enige toegestane uitzondering op de ladder; geldt platformbreed.

### Schaduw-ladder

| Niveau | Box-shadow | Gebruik |
|--------|-----------|---------|
| **Rust** | `0 1px 3px var(--shadow-color), 0 1px 2px rgba(0,0,0,0.04)` | Cards, tiles, sidebar |
| **Hover/lift** | `0 6px 20px var(--shadow-color)` | Tiles bij hover |
| **Floating** | `0 6px 24px rgba(0,0,0,0.15-0.2)` | Toast, drawer |
| **Accent glow** | `0 2px 4-6px rgba(accent, 0.25-0.35)` | Selected states, primaire knop |

---

## 5. Timing & animatie

### Timing-regels

| Type | Duur | Easing |
|------|------|--------|
| Hover/focus | 150-200ms | ease |
| State change (show/hide) | 250-300ms | ease |
| Drawer open/close | 300-350ms | cubic-bezier(0.4,0,0.2,1) |
| Toast/bounce | 350-400ms | cubic-bezier(0.34,1.56,0.64,1) |
| Loading spinners | 600-800ms | linear, infinite |

### Geen ambient animaties

Het design system gebruikt bewust geen `infinite` animation loops (geen breathe, geen glow, geen pulse). Diepte en aandacht komen uit tinted shadows en hover-states, niet uit beweging. De enige `infinite` animaties in de codebase zijn loading spinners — die zijn functioneel, niet decoratief.

---

## 6. Microcopy & toon

### Taalregels

| Wat | Zo | Niet zo |
|-----|-----|---------|
| CTA knop | "Bestellen" / "Bestelling plaatsen" | "Toevoegen aan winkelwagen" / "Submit" |
| Loading | "Even geduld..." | "Loading..." / "Bezig..." |
| Toegevoegd | "{naam} toegevoegd" | "Product is toegevoegd aan uw winkelwagen" |
| Gratis afhalen | "Gratis afhalen" | "Verzendkosten: €0,00" |
| Foutmelding | "Vul je naam in" | "Dit veld is verplicht" |
| Fulfilment | "Hoe wil je bestellen?" | "Selecteer fulfilment-type" |
| Veiligheid | "Veilig betalen via Mollie" | "SSL Secured Payment Gateway" |
| Optioneel veld | "(optioneel)" achter label | Asterisk bij verplichte velden |

### Principes

1. **Tutoyeer** — "je", niet "u"
2. **Nederlands** — geen Engels tenzij het een eigennaam is (Mollie, iDEAL)
3. **Kort** — als het in 3 woorden kan, niet in 7
4. **Specifiek** — "Kies een afhaaldatum" is beter dan "Verplicht veld"
5. **Positief framen** — "Gratis afhalen" i.p.v. "€0,00 verzendkosten"
6. **Geen technisch jargon** — "fulfilment-type" in de code, "Hoe wil je bestellen?" in de interface

---

## 7. Gedeelde componenten

Componenten die in zowel webshop als backoffice voorkomen.

### 7.1 Toast notificaties

Feedback na succesvolle acties. Twee varianten: webshop en backoffice.

**Webshop toast (bottom-center)**:

```
Positie:    fixed bottom center, boven sticky bars
Achtergrond: bg-dark (donkerste tint)
Tekst:      text-on-accent, UI font 13px
Animatie in: translateY(80px) → translateY(0), 400ms cubic-bezier(0.34,1.56,0.64,1) (bounce)
Animatie uit: opacity fade, 400ms
Duur:       2400ms zichtbaar
Vorm:       8px radius
Icoon:      groen vinkje links van tekst
```

**Wanneer**: product toegevoegd aan wagen. Tekst: "{naam} toegevoegd" of "{n}× {naam} toegevoegd".

**Backoffice toast (card, rechtsonder)**:

```
Positie:    fixed, bottom: 24px, right: 24px, z-index: 200
Achtergrond: bg-light, border, border-radius: 10px, shadow
Animatie in: translateY(20px) + opacity: 0 → translateY(0) + opacity: 1, 0.3s
Duur:       3500ms zichtbaar
Sluiten:    x-knop om direct te sluiten
```

**Mobiel (backoffice)**: toast spant volle breedte (`left: 16px, right: 16px`)

**Voorbeelden (backoffice)**:
- "Status bijgewerkt naar Completed" (success)
- "Pakbonnen gegenereerd voor 3 orders" (success)
- "2 orders bijgewerkt naar Completed" (success)

### 7.2 Bevestigingsdialogen

Bij destructieve of bulk-acties. Modal overlay met duidelijke beschrijving.

```
.dialog-overlay             (fixed, inset 0, rgba(0,0,0,.4), z-index: 300, flex center)
.dialog                     (bg-light, border-radius: 10px, shadow, max-width: 400px, padding: 28px)
  .dialog-icon              (36px emoji)
  .dialog-title             (font-heading, 20px)
  .dialog-desc              (13px, text-light, beschrijving van de actie)
  .dialog-actions           (flex center, gap: 10px)
    .btn-secondary          ("Annuleren")
    .btn-primary            ("Ja, [actie]")
```

**Wanneer verplicht**:
- Bulk status-wijziging (2+ orders)
- Order annuleren
- Order verwijderen
- Elke actie die niet ongedaan gemaakt kan worden

**Wanneer niet**: enkele status-wijziging (dat is een dropdown + knop, feedback via toast)

### 7.3 Lege states

Elke pagina die leeg kan zijn, heeft een lege state.

```
.empty-state                (text-align: center, padding: 48px)
  .empty-state-icon         (48px emoji, opacity: .3)
  .empty-state-title        (font-heading, 22px)
  .empty-state-desc         (13px, text-light, max-width: 360px)
  .btn-primary              (duidelijke actie-knop)
```

**Per pagina (backoffice)**:

| Pagina   | Icoon | Titel              | Beschrijving                                           | Actie               |
|----------|-------|--------------------|--------------------------------------------------------|---------------------|
| Orders   | 📦    | Nog geen orders    | Zodra klanten bestellen of je zelf een order aanmaakt...| + Eerste order      |
| Klanten  | 👥    | Nog geen klanten   | Klanten verschijnen hier na hun eerste bestelling...    | + Klant toevoegen   |
| Inbox    | ✅    | Alles bijgewerkt   | Er zijn geen orders die actie nodig hebben.             | Bekijk alle orders  |

### 7.4 Knoppen

#### Primaire knop (accent)

De "bestel"- en "betaal"-knop (webshop), primaire actie (backoffice). Altijd accent-kleur, altijd opvallend.

```
Default:  var(--color-button) achtergrond, var(--color-text-button) tekst, tinted shadow
Hover:    var(--color-button-hover) achtergrond, diepere schaduw, translateY(-1px)
Active:   scale(0.97-0.98), donkerder achtergrond
Loading:  opacity 0.8, pointer-events none, tekst → "Even geduld..."
Disabled: gedempt kleur, cursor not-allowed
```

**Tekst**: uppercase, font-weight 700, letter-spacing 1.2px. Altijd actie-gericht ("Bestellen", "Bestelling plaatsen").

#### Success-knop (green) — webshop

Tijdelijke state na toevoegen aan wagen.

```
Background: var(--color-success)
Tekst: normaal (geen uppercase), "✓ Toegevoegd" of "3× in wagen"
Transition: accent → green (0.2s ease)
```

#### Functionele knop (tile-stijl)

Sluit-knoppen, winkelwagen-knop, navigatie. Minder opvallend dan primair.

```
Default:  tile-patroon (flat, border, tinted shadow)
Hover:    lift + diepere schaduw
Active:   press (scale 0.96, donkerder achtergrond)
```

#### Quantity knoppen — webshop

Plus/min in counter-componenten. Minimalistisch.

```
Default:  transparent achtergrond, accent-kleur tekst
Hover:    subtiele accent-achtergrond (rgba)
Active:   iets donkerder achtergrond, scale(0.92)
Sizing:   minimaal 40-44px breed en hoog
```

#### Secondary knop — backoffice

```
Default:  bg-light achtergrond, border rand, text kleur
Hover:    border-color: accent, color: text-accent
```

#### Danger knop — backoffice

```
Default:  transparent achtergrond, border: error 30%, color: error
Hover:    background: rgba(error, .06), border-color: error
```

#### Small knop — backoffice

`height: 30px`, `font-size: 11px` — voor inline acties.

#### Knopregels

1. **Eén primaire knop per scherm** — de belangrijkste actie. Op checkout: "Bestelling plaatsen".
2. **44px minimale hoogte** op mobile, 40-48px op desktop. Backoffice standaard: 36px.
3. **Nooit twee primaire knoppen naast elkaar** — als er twee acties zijn, is er één primair en één functioneel/secondary.
4. **Loading state is verplicht** voor elke knop die een API-call triggert.
5. **Disabled state is visueel**, niet alleen functioneel — gebruiker moet zien dat de knop nog niet beschikbaar is.

### 7.5 Formuliervelden

#### Input velden

```
Default:   bg-card-light achtergrond, border-light rand, 44px hoogte (webshop) / 40px (backoffice), 8px radius
Focus:     accent rand, accent-light glow (0 0 0 3px)
Valid:     green-border rand
Invalid:   red-border rand, red-light achtergrond
Placeholder: deeg-kleur
```

#### Validatie-feedback

| Element | Wanneer | Waar |
|---------|---------|------|
| Groene check (✓) | Veld correct na blur | Rechts in het veld |
| Rode foutmelding | Veld incorrect na blur | Direct onder het veld, 11px UI font, red |
| Rode achtergrond | Veld incorrect | Subtiel (red-light), niet alarmerend |

**Regels**:
1. Valideer op `blur`, niet op elke toetsaanslag
2. Foutmelding verdwijnt zodra veld gecorrigeerd wordt
3. Bij submit: eerste fout-veld in beeld scrollen + focus
4. Foutmeldingen zijn menselijk: "Vul je naam in", niet "Dit veld is verplicht"

#### Checkbox (custom)

Geen native checkboxes. Custom component met tile-achtig gevoel:

```
Unchecked: bg-card-light achtergrond, deeg rand, 20x20px box, 6px radius
Checked:   accent achtergrond, accent rand, wit vinkje (SVG), scale-in animatie
Container: padding 14px 16px, 8px radius, border-light rand
Hover:     accent-border rand, accent-light achtergrond
```

#### Backoffice formulieren

```
.form-label                 (11px, uppercase, letter-spacing .5px, text-light)
.form-input / .form-select  (height: 40px, border-radius: 8px, border: border)
.form-row                   (grid: auto-fit minmax 160px)
```

### 7.6 Cards

Generieke container voor content-blokken.

```
.card                       (bg-light, border, border-radius: 10px, shadow, margin-bottom: 20px)
  .card-header              (padding: 16px 20px, border-bottom, font-weight: 700, flex between)
  .card-body                (padding: 20px)
```

### 7.7 Status badges

Inline badges voor order-status. Gebruikt in zowel backoffice tabellen als webshop order-status.

| Status      | Class                | Achtergrond                     | Tekst           |
|-------------|----------------------|---------------------------------|-----------------|
| Processing  | `.badge-processing`  | `rgba(234,179,8,.12)`          | `#92400e`       |
| Completed   | `.badge-completed`   | `rgba(90,138,74,.12)`          | `var(--success)` |
| Pending     | `.badge-pending`     | `var(--accent-light)`          | `var(--text-light)` |
| Cancelled   | `.badge-cancelled`   | `rgba(176,90,74,.1)`           | `var(--error)`  |

Alle badges: `border-radius: 4px`, `font-size: 10px`, `font-weight: 700`, `text-transform: capitalize`

---

## 8. Niet doen (bewuste keuzes)

| Wat | Waarom niet |
|-----|-------------|
| Gradients op achtergronden/knoppen | Werken alleen met warme paletten, niet schaalbaar naar alle bakkerij-kleuren |
| Ambient animation loops (breathe, glow, pulse) | Leidt af, voegt geen waarde toe. Diepte via shadows en hover-states |
| Neon/felle kleuren | Past niet bij bakkerij-warmte |
| Externe UI libraries (Bootstrap, Tailwind) | Overhead, verlies van controle over het tile-patroon |
| Native checkboxes/radio buttons | Passen niet in het visuele systeem |
| Dropdowns voor < 5 opties | Tiles/toggles zijn visueler en sneller |
| Modals/popups op mobile | Drawer is beter (native-app gevoel, geen viewport issues) |
| Parallax, fancy scroll effects | Vertraagt, leidt af, voegt niets toe |
| Meer dan één accent-kleur | Één kleur is genoeg als je hem consistent toepast |
| Emojis in UI tekst | Speels maar onprofessioneel voor een webshop |
| Triple/inset box-shadows | Te zwaar, flat met tinted shadow geeft voldoende diepte |
| Third-party widgets | Alleen Cloudflare Turnstile — geen chat, geen tracking popups |
| Donkere sidebar | Vereist extra tokens buiten K5 |
| Bottom tab bar op mobiel (backoffice) | Schaalt niet bij 12+ menu-items |
| Inline kolom-filters in tabellen | Te druk, zoekbalk + filterbalk volstaat |
| Hardcoded kleuren buiten de genoemde uitzonderingen | Alles via K5 tokens |
| Sidebar-specifieke CSS variabelen | Alles via K5 |

---

## 9. Regels voor nieuwe componenten

Als je een nieuw component bouwt, doorloop deze checklist:

### Visueel
- [ ] Gebruikt het tile-patroon als het interactief is?
- [ ] Heeft het alle relevante states (default, hover, active, selected, disabled)?
- [ ] Zijn touch targets minimaal 44×44px?
- [ ] Gebruikt het BrandKit rollen, geen hardcoded kleuren?
- [ ] Past de border-radius in de schaal 4/6/8/10 (of 50% voor radio)?
- [ ] Past de schaduw in de bestaande ladder?

### Typografie
- [ ] Gebruikt het de juiste font-rol (heading/body/ui)?
- [ ] Is uppercase alleen toegepast op labels/knoppen/nav?
- [ ] Is de font-size consistent met vergelijkbare elementen?

### Responsive
- [ ] Werkt het op 320px breed (kleinste gangbare mobiel)?
- [ ] Heeft het een mobile-specifiek alternatief als het complex is (drawer i.p.v. overlay)?
- [ ] Conflicteert het niet met sticky bars (header, tabs, pay bar)?

### Interactie
- [ ] Zijn transities 150-350ms (niet sneller, niet trager)?
- [ ] Heeft het loading feedback als het een API-call doet?
- [ ] Zijn foutmeldingen menselijk en in het Nederlands?

### Code
- [ ] CSS via custom properties (geen hardcoded kleuren)?
- [ ] Animaties via CSS, niet JavaScript (tenzij echt nodig)?
- [ ] Mobile-first: basis is mobile, media query voegt desktop toe?
- [ ] Alpine.js voor interactiviteit (zie SYSTEM.md — Frontend Architecture)?
- [ ] Geen timers of magic numbers als guard?

---

# DEEL 2: WEBSHOP

Alles in dit deel geldt specifiek voor de webshop (bestellen.{bakkerij}.nl).

---

## 10. Het Tile-patroon

Het meest kenmerkende visuele element van het systeem. Tiles zijn interactieve elementen die aanvoelen als fysieke objecten.

### Anatomie van een tile

```css
/* Het basisrecept - dit patroon komt overal terug */
background: var(--color-bg-light);
border: 1px solid var(--color-border-light);
border-radius: 8-10px;
box-shadow: 0 1px 3px var(--shadow-color), 0 1px 2px rgba(0,0,0,0.04);
```

Diepte komt uit de tinted shadow (`--shadow-color` is accent-gekleurd), niet uit gradients of inset lichtrand.

### Tile states (verplicht voor elk interactief tile-element)

| State | Visueel effect | Technisch |
|-------|---------------|-----------|
| **Default** | Flat achtergrond, tinted shadow, border | Zie anatomie hierboven |
| **Hover** | Diepere shadow, lift omhoog, hover-tint achtergrond | `translateY(-2px)`, grotere box-shadow |
| **Active/press** | Ingedrukt gevoel, minimale schaduw, donkerder achtergrond | `scale(0.95-0.97)`, `--color-bg-dark` als achtergrond |
| **Selected** | Accent-kleur dominant | Accent achtergrond, witte tekst |
| **Disabled** | Plat, geen schaduw, deeg-kleur tekst | `bg-page` achtergrond, `cursor: not-allowed` |

### Waar het tile-patroon wordt toegepast

- Kalender beschikbare dagen
- Kalender navigatiepijltjes
- Afhaallocatie tiles
- Fulfilment toggle blokken
- Winkelwagen-knop in header
- Quantity counter achtergrond
- Category tab "Alles" (subtiel)
- Sluiten-knop (info overlay, drawer)
- Tags/badges (passief, zonder hover states)

### Geen ambient animaties

Het design system gebruikt bewust geen `infinite` animation loops op tiles (geen breathe, geen glow). Diepte en aandacht komen uit tinted shadows en hover-states, niet uit beweging. De enige `infinite` animaties in de codebase zijn loading spinners — die zijn functioneel, niet decoratief.

---

## 11. Webshop componenten

### 11.1 Productkaart

```
Structuur:  image (top) → body (naam + omschrijving) → buy zone (prijs + knop)
Achtergrond: bg-card
Rand:       border-light, radius 10px
Schaduw:    subtiel (0 1px 2px + 0 2px 6px)
Hover:      diepere schaduw (geen lift — kaart is groot, lift voelt raar)
```

**Desktop**: card-top is 340px hoog, image 225px. Body bevat hint "Ingrediënten & info ›" die bij hover accent-kleur wordt.

**Mobile**: compact. Image met aspect-ratio 4/3. Body met -webkit-line-clamp: 2 op omschrijving. Geen hint-tekst — tik opent drawer.

### 11.2 Quantity selector

Plus/min in counter-componenten (zie sectie 7.4 voor knopstijlen). States:

- +/- knoppen, min 1, max 20
- Desktop counter: vervangt qty+knop na eerste add
- Mobile counter: vervangt knop na eerste add

### 11.3 Winkelwagen sidebar/drawer

**Sidebar (checkout, desktop)**:

```
Position:   sticky, top 80px
Structuur:  header → items → totalen → betaalknop
Clip-proof: kaart max-height calc(100vh - 100px) + overflow-y:auto; eerst
            krimpt de items-zone (flex:1 1 auto; min-height:0), de vaste secties
            (kop/betaalmethode/totalen/knop) staan op flex-shrink:0. Passen bij
            een extreem laag/breed venster zelfs die vaste secties niet meer,
            dan scrollt de kaart zelf (overflow-y:auto, geen hidden) i.p.v. de
            knop te clippen, zodat de Afrekenen-knop altijd bereikbaar blijft
            (les uit 473d83d6: sticky is niet de boosdoener, een vaste
            min-height op de scroll-zone wel)
Achtergrond: bg-card met gradient-secties
Schaduw:    iets dieper dan secties (0 2px 8px)
```

**Drawer (mobile)**:

```
Positie:    fixed bottom, schuift omhoog
Achtergrond: gradient (card-light → card → page)
Hoeken:     10px radius bovenaan
Max-hoogte: 80vh, scrollbaar
Handle:     36x4px balk bovenaan (visuele hint "trek omhoog/dicht")
Backdrop:   semi-transparante donkere overlay
Animatie:   translateY(100%) → translateY(0), 350ms cubic-bezier
```

### 11.4 Checkout componenten

| Component | States |
|-----------|--------|
| Fulfilment toggle | Pickup selected, delivery selected |
| Calendar datepicker | Navigatie, beschikbaar, niet-beschikbaar, selected, today |
| Location tiles | Default, hover, selected |
| Sectiekaart | Container (bg-card, border-light, radius 10px, padding 24px/18px), geen hover |
| Shipping progress bar | Progress, achieved |
| Pay button | Default, hover, active, loading, disabled |
| Payment icons | Statisch (iDEAL, Visa, MC, Bancontact) |

### 11.5 Homepage componenten

| Component | States |
|-----------|--------|
| Hero sectie | Statisch (hero image + CTA) |
| Featured products grid | Statisch |
| Google Reviews | 5 willekeurige reviews, horizontaal scrollbaar |
| Story/Over ons sectie | Conditioneel (verborgen als about_text leeg) |
| Showcase carousel (Uit de bakkerij) | Conditioneel. 1 kaart: statisch. 2+: auto-rotate + dots. Afwisselende kaartposities per slide. |
| Instagram knop | Conditioneel. Pill-vormig, accent border, hover: accent achtergrond. |
| Social feed | Conditioneel (verborgen als social_feed_url leeg) |
| Delivery banner | Conditioneel (verborgen als geen bezorging) |
| Locatie cards | Klikbaar, met type badge (winkel/markt/afhaalpunt) |

---

## 12. Webshop responsive strategie

### Breakpoints

| Naam | Breedte | Wat verandert |
|------|---------|---------------|
| Mobile | < 640px (assortiment) / < 1441px (checkout) | Één kolom, drawer i.p.v. overlay, sticky bar onderaan, compact cards |
| Tablet | 640-960px | Twee kolommen grid, verder als desktop (checkout houdt tot 1440px de mobiele drawer + pay bar) |
| Desktop | > 960px (assortiment) / > 1440px (checkout) | Volledige layout, sidebar, overlays |

### Mobile-specifieke patronen

| Patroon | Desktop | Mobile |
|---------|---------|--------|
| **Product info** | Click → overlay op kaart | Tap → bottom drawer (sheet) |
| **Checkout sidebar** | Sticky rechterkolom | Inline samenvatting + sticky bar onderaan |
| **Betaalknop** | In sidebar | Fixed bar onderaan (totaal + knop) |
| **Productgrid** | Auto-fill, min 300px | 2 kolommen vast |
| **Navigatie** | Horizontale links | Verborgen (alleen logo + winkelwagen) |
| **Quantity selector** | Zichtbaar op kaart | Verborgen op kaart, zichtbaar in drawer |
| **Category tabs** | Gecentreerd | Horizontaal scrollbaar, links uitgelijnd |

### Sticky bars

| Bar | Waar | Inhoud | Hoogte |
|-----|------|--------|--------|
| Header | Top, altijd | Logo + winkelwagen | 52px mobile, 60px desktop |
| Category tabs | Onder header, assortiment | Categorie-knoppen | ~44px |
| Pay bar | Bottom, checkout mobile | Totaal + betaalknop | ~68px (incl. padding) |

**Regels**:
1. Sticky bars hebben altijd een border of shadow als scheiding
2. z-index hiërarchie: header (100) > drawer (210) > backdrop (200) > toast (200) > sticky tabs (90)
3. Content padding-bottom moet ruimte laten voor de sticky bar

---

## 13. Webshop micro-interacties

### Cart count bump

```
Trigger:    item toegevoegd
Effect:     scale(1.4), 350ms cubic-bezier(0.34,1.56,0.64,1) — bouncy overshoot
```

### Totaal-update highlight

```
Trigger:    bedrag wijzigt (qty change, fulfilment switch)
Effect:     achtergrond flitst kort naar accent-kleur, 600ms ease terug
```

### Transitie bij fulfilment switch

```
Velden verschijnen: max-height 0→500px + opacity 0→1, 300ms ease
Velden verdwijnen:  max-height→0 + opacity→0, 300ms ease
```

---

## 14. Webshop component-inventaris

### Navigatie & feedback

| Component | Pagina's | States |
|-----------|----------|--------|
| Header (sticky) | Alle | Default (met nav op desktop, zonder op mobile) |
| Announcement banner | Alle | Visible, hidden (dismissed) |
| Category tabs (sticky) | Assortiment | Default, hover, active |
| Cart button + count | Assortiment | Default, hover, active, count bump |
| Toast | Assortiment | Hidden, visible (slide-up + fade) |
| Cookie banner | Alle | Visible, accepted |
| Mobile pay bar | Checkout | Vast onderaan (fixed) |

### Producten

| Component | Pagina's | States |
|-----------|----------|--------|
| Product card | Assortiment | Default, hover (schaduw), open (info overlay, desktop) |
| Product drawer | Assortiment (mobile) | Hidden, visible (slide-up) |
| Quantity selector | Assortiment, checkout sidebar | +/- knoppen, min 1, max 20 |
| Desktop counter | Assortiment (desktop) | Vervangt qty+knop na eerste add |
| Mobile counter | Assortiment (mobile) | Vervangt knop na eerste add |
| Product detail sections | Assortiment (drawer/overlay) | Conditioneel: beschrijving, tags (pills), ingrediënten, allergenen (amber pills), gewicht + prijs/kg. Alleen zichtbaar als data aanwezig. |

### Checkout

| Component | Pagina's | States |
|-----------|----------|--------|
| Fulfilment toggle | Checkout | Pickup selected, delivery selected |
| Calendar datepicker | Checkout | Navigatie, beschikbaar, niet-beschikbaar, selected, today |
| Location tiles | Checkout | Default, hover, selected |
| Form input | Checkout | Default, focus, valid, invalid |
| Custom checkbox | Checkout | Unchecked, checked, hover |
| Vaste-bestelling uitleg | Checkout, bevestiging, order wijzigen | Verborgen, akkoord met vier regels, herstel na mislukte aanmaak |
| Sidebar (desktop) | Checkout | Sticky, met cart items + totalen |
| Shipping progress bar | Checkout | Progress, achieved |
| Pay button | Checkout | Default, hover, active, loading, disabled |
| Payment icons | Checkout | Statisch (iDEAL, Visa, MC, Bancontact) |

### Homepage

| Component | Pagina's | States |
|-----------|----------|--------|
| Hero sectie | Homepage | Statisch (hero image + CTA) |
| Featured products grid | Homepage | Statisch |
| Google Reviews | Homepage | 5 willekeurige reviews, horizontaal scrollbaar |
| Story/Over ons sectie | Homepage | Conditioneel (verborgen als about_text leeg) |
| Showcase carousel (Uit de bakkerij) | Homepage | Conditioneel. 1 kaart: statisch. 2+: auto-rotate + dots. Afwisselende kaartposities per slide. |
| Instagram knop | Homepage | Conditioneel (verborgen als `social_instagram` leeg). Pill-vormig, accent border, hover: accent achtergrond. |
| Social feed | Homepage | Conditioneel (verborgen als social_feed_url leeg) |
| Delivery banner | Homepage | Conditioneel (verborgen als geen bezorging) |
| Locatie cards | Homepage | Klikbaar, met type badge (winkel/markt/afhaalpunt) |

### Gedeeld (webshop)

| Component | Pagina's | States |
|-----------|----------|--------|
| Section card | Checkout | Container, geen eigen states |
| Tags/badges | Assortiment (info), product detail | Statisch, 4px radius. Allergenen: amber variant (`--color-warning` bg). Tags: 4px radius. |
| Locatie type badges | Homepage, checkout | Kleur per type (winkel/markt/afhaalpunt) |
| Backdrop overlay | Assortiment (mobile) | Hidden, visible (fade) |
| WhatsApp FAB | Alle | Fixed rechtsonder, hover scale |
| Footer (3 kolommen) | Alle | Statisch, lichte achtergrond (`--color-bg-dark`), gewone tekst tokens |

### Backoffice (herbruikbaar via webshop inventaris)

| Component | Pagina's | States |
|-----------|----------|--------|
| KPI-tile | Dashboard | Default, hover (lift), klikbaar |
| Sub-inbox sectie | Dashboard | Collapsed (default), expanded, empty state |
| QuickView panel | Dashboard, Orders list | Hidden, visible (slide-in), loading |
| QuickView navigatie | QuickView | Vorige/volgende, eerste/laatste disabled |
| Mini-timeline | QuickView | Chronologische status entries |
| Sorteerbare kolom header | Orders list, sub-inbox | Default, asc, desc (met pijltje) |
| Bulk-actiebalk | Orders list | Hidden, visible (bij checkbox selectie) |
| Remark indicator | Orders list, Dashboard | Oranje border-left + 4px badge |
| Settings tab navigatie | Tenant Settings | Active tab, inactive tabs |
| Color picker | Tenant Settings | Hex input + visuele kiezer |
| Live preview | Tenant Settings | Real-time kleur/font update |

---

# DEEL 3: BACKOFFICE

Alles in dit deel geldt specifiek voor de backoffice.

---

## 15. Layout

### 15.1 Sidebar (desktop)

```
.sidebar                    (width: 240px, fixed left, bg-light, border-right)
  .sidebar-header           (logo + tagline, border-bottom)
    .sidebar-logo           (font-heading, 22px, accent)
    .sidebar-tagline        (11px, text-light, "Backoffice")
  .sidebar-actie            (knop "+ Nieuwe bestelling")
  .sidebar-nav-container    (flex: 1, overflow-y: auto)
    .sidebar-section-label  (9px, uppercase, letter-spacing 0.8px, text-light)
    .sidebar-link           (13px, text-light, padding 6px 16px, border-left: 3px transparent)
    .sidebar-link.active    (accent-light bg, accent tekst, accent border-left)
    .sidebar-badge          (warning bg, wit tekst, 4px radius)
  .sidebar-voet             (Webshop openen, Kassa openen, Instellingen; border-top)
  .sidebar-footer           (user naam + uitloggen, border-top)
```

**Sidebar secties** (stand 29 nov 2026, bron `core/navigatie.py`): Vandaag (Bestellingen, Productie, Winkelvoorraad), Assortiment (Producten, Recepten, Ingrediënten, Leveringen), Klanten & geld (Klanten, Facturen, Rapportage). Tabbalk, periodeknop, actiemenu en paginakop: zie `docs/reference/BACKOFFICE_UI_KIT.md` §15h.

**Actieve link**: `background: var(--accent-light)`, `color: var(--accent)`, `border-left: 3px solid var(--accent)`

**Inbox badge**: rode 4px badge op sidebar-link, toont aantal items dat actie nodig heeft

### 15.2 Sidebar (mobiel)

- Sidebar verborgen via `transform: translateX(-100%)`
- Hamburger button in vaste mobile header: `44px` target, `2.5px` stroke, `border: 2px solid var(--border)`
- Mobile header: `position: fixed`, `top: 0`, `height: 52px`, `z-index: 60`
- Mobile header bevat: hamburger links, bakkerijnaam (font-heading) midden, zoek-icoon rechts
- Sidebar slide-in bij klik, `top: 52px` (onder mobile header), `bottom: 0`
- Donkere overlay erachter: `rgba(0,0,0,.7)`, `z-index: 45`, `top: 52px` (niet inset:0, start onder mobile header)
- **Belangrijk**: sidebar-overlay moet in dezelfde DOM-parent als de sidebar zitten (beide binnen `.app`), anders wint de overlay door stacking context en zijn sidebar links niet klikbaar
- Overlay klik sluit sidebar, menu-item klik sluit sidebar
- `html, body { overflow-x: hidden }` voorkomt horizontale scroll

### 15.3 Main content

```
.main                       (margin-left: 240px, padding: 28px 32px, max-width: 1200px)
  .global-search            (zoekbalk bovenaan elke pagina)
  .breadcrumbs              (navigatiepad, niet op inbox/dashboard)
  .page-header              (titel + subtitel, border-bottom)
  [pagina-specifieke content]
```

**Mobiel**: `margin-left: 0`, `padding: 20px 16px`, `padding-top: 68px` (52px mobile header + 16px ruimte)

---

## 16. Backoffice componenten

### 16.1 Globale zoekbalk

Op elke pagina bovenaan. Doorzoekt orders (nummer, klantnaam), klanten, producten.

```
.global-search              (position: relative, margin-bottom: 24px)
  .global-search-icon       (absolute left, 18px, text-light)
  input                     (height: 44px, padding-left: 44px, border-radius: 10px)
  .global-search-shortcut   (absolute right, "Cmd+K", bg-dark 4px radius - verborgen op mobiel)
```

**Focus**: `border-color: var(--accent)`, `box-shadow: 0 0 0 3px var(--accent-light)`

### 16.2 Breadcrumbs

Navigatiepad boven de pagina-titel. Niet op Inbox en Dashboard (die zijn top-level).

```
.breadcrumbs                (font-size: 12px, text-light, margin-bottom: 12px)
  a                         (text-light, hover: accent)
  .sep                      (">" teken, opacity: .4)
  .current                  (text, font-weight: 600)
```

**Voorbeeld**: `Inbox > Orders > #1247`

### 16.3 Summary tiles

Grid van KPI-tegels op dashboard. Klikbaar (linkt naar relevant overzicht).

```
.summary-strip              (grid: 4 kolommen desktop, 2 tablet, 1 mobiel, gap: 12px)
.summary-tile               (bg-light, border, border-radius: 10px, padding: 20px, cursor: pointer)
  .tile-value               (font-heading, 24px, text-accent)
  .tile-value.warn          (color: error - voor openstaand bedragen)
  .tile-label               (11px, uppercase, text-light)
  .tile-trend               (12px, met .up/.down/.neutral kleur)
  .tile-sub                 (12px, text-light, productie-aantallen)
  .tile-sub-highlight       (font-weight: 600 - voor aantallen)
  .tile-link                (margin-top: auto, accent kleur, rechts uitgelijnd)
```

**Hover**: `translateY(-2px)`, `border-color: var(--accent)`, vergote shadow

### 16.4 Tabellen

Alle datatabellen volgen hetzelfde patroon.

```
.table-wrap                 (overflow-x: auto, border-radius bottom)
table                       (width: 100%, border-collapse)
thead                       (background: hover-tint)
th                          (10px, uppercase, letter-spacing: 1.2px, text-light)
td                          (13px, text, padding: 12px 16px, border-bottom: border-light)
tbody tr:hover              (background: hover-tint)
```

**Hulpklassen**:
- `.td-accent` — text-accent, font-weight 600 (datums, belangrijke waarden)
- `.td-muted` — text-light, font-size 12px (ordernummers, secundaire info)
- `.td-truncate` — max-width 180px, overflow ellipsis (opmerkingen, lange namen)
- `.hide-mobile` — `display: none` onder 900px (kolommen verbergen op mobiel)

**Mobiel**: `← Scroll voor meer kolommen →` hint boven tabel (`.scroll-hint`, verborgen op desktop)

### 16.4.1 Scroll-chevron (visuele cue voor horizontale overflow)

Bij **scrollable containers** zonder pijl-knoppen (tab-rijen, productstrips, image-carrousels) gebruik je `.scroll-chevron` om de klant te tonen dat er meer items rechts/links staan. Geen pijl-knoppen — alleen visuele hint, klant scrollt zelf met vinger of trackpad.

**Component:** shared CSS class in `static/webshop/css/style.css`.

```html
<div class="scroll-hint-wrap">
  <div class="my-tabs" x-ref="tabs" @scroll="recalc()">
    <!-- tab buttons -->
  </div>
  <div class="scroll-fade-right" x-show="canRight" x-cloak>
    <span class="scroll-chevron"
          @click="$refs.tabs.scrollBy({left: $refs.tabs.clientWidth * 0.7, behavior: 'smooth'})">›</span>
  </div>
  <div class="scroll-fade-left" x-show="canLeft" x-cloak>
    <span class="scroll-chevron scroll-chevron--left"
          @click="$refs.tabs.scrollBy({left: -$refs.tabs.clientWidth * 0.7, behavior: 'smooth'})">‹</span>
  </div>
</div>
```

**Stijl:**
- 32×32px tegeltje, accent-fill, radius 6px
- Lichte schaduw (`0 2px 4px rgba(0,0,0,.12)`)
- Subtiele bounce-animatie 1.4s in scroll-richting (`scroll-chevron-bounce-r` / `-l`)
- Tekst: Unicode `›` (rechts) of `‹` (links)

**Toon/verberg-logica** is per consumer (Alpine `$watch` op `scrollLeft` / `scrollWidth - clientWidth`). De fade-rand met chevron alleen tonen als er werkelijk overflow is, om verwarring te voorkomen bij weinig items.

**Klikbaar:** chevron is een interactieve knop, klik scrolt 70% van de zichtbare breedte in de pijl-richting (smooth). Pure visuele indicator zonder klik-actie is verwarrend voor klanten.

**Toepassing:** order-edit add-product modal tab-rij. Toekomstig: assortiment-categorie-tabs (kan `.tabs-fade` daar vervangen), product-strip overlays.

### 16.5 Sorteerbare kolommen

Tabelheaders met sorteer-functionaliteit.

```
th.sortable                 (cursor: pointer, padding-right: 22px)
th.sortable::after          (content: "up-down arrows", 10px, opacity: .3)
th.sortable.asc::after      (content: "up arrow", accent kleur, opacity: .7)
th.sortable.desc::after     (content: "down arrow", accent kleur, opacity: .7)
th.sortable:hover           (color: accent)
```

**Gedrag**: klik togglet geen sorteer > oplopend > aflopend. Slechts een kolom tegelijk actief.

**Sorteerbaar**: Order, Datum, Locatie, Klant, Status, Totaal. **Niet sorteerbaar**: checkbox, Opmerkingen.

### 16.6 Periode-selector

Segmented control voor datumselectie. Vervangt losse date inputs.

```
.period-group              (flex, border: 1px solid border, border-radius: 8px, overflow: hidden, width: fit-content)
  .period-btn              (padding: 7px 14px, font-ui 12px 600, bg-light, text-light)
  .period-btn:hover        (bg-dark, text)
  .period-btn.active       (accent bg, btn-text color)
```

Knoppen delen borders (border-right op elke knop behalve de laatste). Geen gap tussen knoppen.

"Aangepast" toggle toont/verbergt Van/Tot date pickers eronder.

**Mobiel**: `.period-group` wordt `width: 100%`, knoppen `flex: 1` (gelijke breedte).

### 16.7 Inbox items

De bakker opent het backoffice en ziet direct wat actie nodig heeft.

**Inbox-items**:

| Conditie                                    | Dot-kleur  | Badge          |
|---------------------------------------------|------------|----------------|
| Order net binnen, nog niet bekeken          | `accent`   | "Nieuw"        |
| Bezorgorder, `production_date` leeg         | `warning`  | "Inplannen"    |
| Betaling mislukt of verlopen                | `error`    | "Betaling open"|
| Op rekening, niet betaald gemarkeerd        | `error`    | "Factuur open" |

```
.inbox-item                 (flex, gap: 14px, padding: 14px 20px, border-bottom, cursor: pointer)
  .inbox-dot                (8x8px, 6px radius, kleur per type)
  .inbox-content            (flex: 1)
    .inbox-title            (13px, font-weight: 600)
    .inbox-meta             (11px, text-light)
  .inbox-badge              (4px radius, 10px, uppercase)
```

**Hover**: `background: var(--hover-tint)`

**Klik**: navigeert naar order detail

**Lege inbox**: specifieke empty state — "Alles bijgewerkt" met vinkje.

### 16.8 Prijsopbouw (order detail)

Volledige kostenspecificatie in order detail, onder de productregels.

```
.price-breakdown            (border-top, padding-top: 12px)
  .price-line               (flex between, 13px, padding: 5px 0)
    .price-line-label       (text-light)
    .price-line-value       (font-weight: 500, min-width: 80px, text-align: right)
  .price-line-sub           (12px, label ingesprongen 12px - voor BTW-specificatie)
  hr.price-divider          (1px solid border-light)
  hr.price-divider-bold     (2px solid accent)
  .price-total              (15px, font-weight: 700, text-accent)
```

**Regels**:

```
Subtotaal producten                    €26,00
  Waarvan BTW 9%                        €2,15
────────────────────────────────────────────
Verzendkosten                           €5,95
  Waarvan BTW 21%                       €1,03
────────────────────────────────────────────
Transactiekosten (Mollie)               €0,29
════════════════════════════════════════════
Totaal (incl. BTW)                     €32,24
  Totaal excl. BTW                     €29,06
  Totaal BTW                            €3,18
```

**Belangrijk**: transactiekosten zijn alleen zichtbaar in het backoffice (bakker-facing). Op de order-statuspagina en in de bevestigingsmail toont de klant-facing weergave alleen: subtotaal + verzendkosten + BTW = totaal.

### 16.9 Betaalblok (order detail)

Apart card onder de prijsopbouw met betaalinformatie.

**Velden**: Methode (iDEAL, op rekening, contant), Status (betaald/open + datum), Mollie ID (muted), Bedrag.

---

## 17. Backoffice pagina-overzicht

### 17.1 Dashboard

Startscherm. Vier KPI-tiles bovenaan. Drie sub-inboxen (alle dicht bij landing): "Nieuwe orders", "Actie vereist", "Berichten". Page header met snelkoppelingen: "+ Nieuwe order", "Pakbonnen printen", "Productielijst morgen".

QuickView: klik op orderrij opent slide-in panel met ordersamenvatting, mini-timeline, vorige/volgende navigatie binnen de sectie, en quick actions (status wijzigen, pakbon printen, naar detail).

### 17.2 Orders

**Page header**: titel "Orders" links, "+ Nieuwe order" knop rechts. Op mobiel wrappen ze onder elkaar.

**Breadcrumbs**: Dashboard > Orders

**Filter card** (3 rijen):

1. **Periode**: toggle-knoppen in segmented control stijl (border-radius groep).
   Opties: Vandaag | **Morgen** (default) | Deze week | Aangepast.
   "Aangepast" toont Van/Tot date pickers eronder.
   Default "Morgen" omdat bakkers 's avonds plannen voor de volgende dag.

2. **Status + Locatie**: twee dropdowns naast elkaar. Status default "Productie-relevant". Locatie default "Alle locaties".

3. **Acties**: "Filters toepassen" + "Wissen" naast elkaar, natuurlijke breedte (niet stretched).

**Bulk-actiebalk** (alleen zichtbaar bij selectie, highlight achtergrond `--hover-tint`):
- Desktop: "Pakbonnen printen (N)" links, "Kies status" dropdown + "Update status (N)" rechts, alles op een rij.
- Mobiel: wrappen via `flex-wrap`, natuurlijke breedte behouden.

**Tabel**: sorteerbare kolommen (6: order, datum, locatie, klant, status, totaal), checkbox per rij. Klik op rij opent QuickView (niet directe navigatie). "Naar detail" via QuickView.

**"+ Nieuwe order" hoort NIET in de filter card** — het is een primaire actie, geen filter.

### 17.3 Order detail

Twee-kolom grid: klantgegevens links, afhaalgegevens rechts. Productregels met prijsopbouw. Betaalblok. Status-wijziging onderaan.

**Breadcrumbs**: Dashboard > Orders > #1247

### 17.4 Klanten, Producten, Productie, Recepturen

Volgen dezelfde patronen: zoekbalk, pagina-header, card-gebaseerde content, tabellen waar nodig.

---

## 18. Backoffice responsive strategie

### Breakpoints

| Breakpoint  | Wat verandert                                           |
|-------------|--------------------------------------------------------|
| > 900px     | Desktop: sidebar zichtbaar, main margin-left 240px      |
| <= 900px    | Sidebar verborgen, mobile header zichtbaar, hamburger menu |
| <= 500px    | Summary cards 1 kolom                                   |

### Mobile tabel strategie

Tabellen passen zich aan op mobiel via `.hide-mobile` class (verborgen onder 900px). Geen horizontaal scrollen — kolommen verbergen in plaats van tabel laten overflowed.

**Orders tabel — mobiel toont alleen**: checkbox, datum, klant, status.
**Orders tabel — verborgen op mobiel**: order ID, locatie, totaal, opmerkingen.

Rationale: de bakker scant op mobiel snel "wanneer, wie, wat is de status". Detail (locatie, totaal, opmerkingen) zit in de detail view.

De scroll-hint ("Scroll voor meer kolommen") is verborgen op mobiel wanneer alle zichtbare kolommen passen.

### Mobile filter- en actiebalk

- Periode-selector knoppen worden gelijke breedte (`flex: 1`) en vullen de volle breedte
- Status + Locatie dropdowns stacken verticaal via `.form-row { grid-template-columns: 1fr }`
- "Filters toepassen" + "Wissen" blijven naast elkaar (natuurlijke breedte, niet stretched)
- Bulk-actiebalk wraps via `flex-wrap` — items behouden hun natuurlijke breedte
- Order detail status knoppen wrappen via `.detail-actions { flex-wrap: wrap }`
- "+ Nieuwe order" staat in de page header, niet in de filter card

### Cards op mobiel

- `max-width: calc(100vw - 32px)` voorkomt dat cards rechts uit de viewport steken
- `overflow: hidden` op `.card` zorgt dat table-wrap binnen de card scrollt (niet de pagina)

---

## 19. Backoffice CSS structuur

De backoffice CSS wordt opgebouwd in deze volgorde:

```
/* 1. Reset & Base */
/* 2. Layout (sidebar + main) */
/* 3. Sidebar */
/* 4. Mobile header + hamburger */
/* 5. Global search */
/* 6. Breadcrumbs */
/* 7. Page header */
/* 8. Summary cards */
/* 9. Cards */
/* 10. Tables + sortable headers */
/* 11. Status badges */
/* 12. Buttons */
/* 13. Forms */
/* 14. Inbox items */
/* 15. Order detail (grid, items, price breakdown, payment) */
/* 16. Empty states */
/* 17. Toast notifications */
/* 18. Confirm dialog */
/* 19. Responsive (mobile sidebar, grid aanpassingen) */
```

Elke sectie gebruikt uitsluitend K5 tokens (`--accent`, `--bg-light`, `--text`, etc.).

---

## 20. Werkwijze voor nieuwe features

Bij elke UI-rakende feature - nieuw of tweak - doorloop je twee onderdelen voor bouw begint: het kit als werkbestand (20.1) en het UI-anker format (20.2).

### 20.1 Het kit als werkbestand

`mf-ui-kit.html` is de plek waar nieuwe componenten eerst landen voordat ze in een feature verschijnen. Bouw-volgorde nieuwe component: prototype in `mf-ui-kit.html`, akkoord op visueel, dan pas in feature-template. Voorkomt dat componenten in features verstopt blijven en niet hergebruikt worden.

### 20.2 UI-anker format

Definitieve bron voor de negen anker-rijen die elke UI-rakende plan invult. Verplicht voor:

- `/newplan` UI-anker sectie
- `/checkplan` UI-gate (blokker bij missende of vage rij)
- `/commitplan` visueel anker stap per UI-rakende commit
- `/spec` mockup-voorstel bij UI-rakende commit zonder anker

Per rij hieronder: doel, goede invulling, vage invulling (= blokker). Voorbeelden uit `docs/plans/MOCKUP_DEMO_PROCES.html`.

**1. UX-vraag**

- *Doel*: dwingt de feature-discussie te beginnen bij wie het gebruikt en in welke staat van mind, niet bij welke modellen er nodig zijn.
- *Goede invulling*: "Wie: bakker tijdens productie. Wat: ziet vandaag te bakken items, vinkt af. Waar: bakkerij, op telefoon. Staat van mind: handen vies, gehaast, een blik per moment."
- *Vage invulling*: "Wie: gebruikers." (te generiek)

**2. Mobile-keuze**

- *Doel*: vooraf vastleggen of dit mobile-first / mobile-also / desktop-only is volgens de Backoffice flow-classificatie subsectie van sectie 1 (of equivalent voor shop, default mobile-first).
- *Goede invulling*: "Mobile-first. Bakker gebruikt dit op telefoon in bakkerij. Klik-targets 48px (boven 44px minimum) want vingers zijn vies."
- *Vage invulling*: "Werkt op alle apparaten." (geen ontwerpkeuze)

**3. Hergebruik check**

- *Doel*: dwingt om bestaande componenten te benoemen voordat nieuwe verzonnen worden.
- *Goede invulling*: "Card uit sectie 7.6, badge uit 7.7, drawer-modal uit sectie 11. Voortgangstile = nieuwe variant op stat tile (BACKOFFICE_UI_KIT 15e) met progress-bar."
- *Vage invulling*: "We gebruiken bestaande componenten." (welke?)

**4. States**

- *Doel*: welke staten van de pagina relevant zijn, met copy per stuk. Welke staten niet, en waarom.
- *Goede invulling*: "Empty (copy: 'Niets te bakken vandaag'), normaal (lijst met items, voortgangs-tile op 0/X), tussentijds (items gedimd zodra klaar), success (full-bleed groen tile). Loading N.v.t. want lokale cache."
- *Vage invulling*: "Empty, loading, error, success." (geen copy, geen motivatie)

**5. Edge cases**

- *Doel*: feature-specifieke randscenario's met gedrag per stuk.
- *Goede invulling*: "320px-scherm: behoud klik-targets via verkleind font. 50+ items: paginate. Slow network: skeleton bij >200ms. Geen-JS: form werkt server-side."
- *Vage invulling*: "Wat als er heel veel zijn?" (geen gedrag)

**6. Hitbox plus a11y**

- *Doel*: tap-targets benoemd en drie verplichte a11y-checks ingevuld.
- *Goede invulling*: "Hele card-tap (72px). Focus-ring via DESIGN_SYSTEM accent-glow. Tekst-contrast 4.5:1 (DevTools check). Form-label via `for=id`-koppeling."
- *Vage invulling*: "Tap-targets oke." (geen waarde, geen a11y)

**7. Performance-budget**

- *Doel*: drie concrete pre-bouw beslissingen: query-count, paginate-strategie, slow-network gedrag.
- *Goede invulling*: "1 query met `prefetch_related('orders')`. Paginate 25 per pagina op desktop, infinite scroll mobile. Skeleton bij >200ms response."
- *Vage invulling*: "Moet snel zijn." (geen specifieke beslissing)

**8. Print/Export**

- *Doel*: print/export-zijde benoemd, of expliciete N.v.t.
- *Goede invulling*: "Pakbon-PDF via aparte renderer (`templates/print/pakbon.html`), niet 'print deze pagina'. CSV-export: alleen klant-naam, totaal, datum. Geen email uit deze view."
- *Vage invulling*: "Print werkt." (welke renderer? wat erin?)

**9. Definition of Beautiful**

- *Doel*: feature-specifiek toetsbaar criterium dat smaak-akkoord operationaliseert.
- *Goede invulling*: "Klant ziet binnen 2 seconden zijn lopende afspraken. Status onmiddellijk leesbaar op armlengte. Geen verwarring tussen 'gepauzeerd' en 'gestopt'."
- *Vage invulling*: "Ziet er goed uit." (niet toetsbaar)

Alle negen altijd verplicht bij UI-rakend werk, ook kleine tweaks (geen subset-modus). Per rij of concrete inhoud of expliciete N.v.t.-motivatie. Vage invulling telt als ontbrekend.

---

## 21. Frontend-architectuur

Frontend-code in MadeFlow gebruikt drie bewezen patterns om "god-files" te voorkomen: één pattern voor component-JS (Alpine mixin-bundel via esbuild), één voor templates (include-router) en één voor styling (per-page CSS-files). Elk pattern komt uit bestaande productie-code en wordt hieronder met de bronfile als referentie vastgelegd. Het opdeel-traject zelf staat in `docs/plans/PLAN_FRONTEND_GODFILES.md`; deze sectie is de naslag waar nieuwe features tegenaan getoetst worden.

Vuistregel: pak een pattern erbij zodra een file door de max-regels-grens uit 21.4 dreigt te gaan, niet pas als hij er ruim overheen is. Refactoren onder druk levert god-folders op.

### 21.1 Pattern 1 - Component-JS via Alpine mixin + esbuild bundle

Folder-conventie: `static/js/sheets/<feature>/<module>.js`. Elk module-bestand exporteert één mixin (of een set verwante helpers). Het `index.js` van de feature mount het Alpine-component en composeert de mixins via `Object.assign`. Esbuild bundelt het geheel tot één IIFE-bestand dat in de template via `<script src="...bundle.js">` geladen wordt.

Letterlijk uit `static/js/sheets/recipe-detail/index.js` (mount + mixin-compositie):

```js
document.addEventListener('alpine:init', function () {
    Alpine.data('recipeDetail', function () {
        var configEl = document.getElementById('detail-config');
        var config = configEl ? JSON.parse(configEl.textContent) : {};

        var state = initialState({
            recipeId: config.recipe_id || null,
            // ...
        });

        return Object.assign(
            state,
            calcMixin,
            loadMixin,
            searchMixin,
            editingMixin,
            childrenMixin,
            pickerMixin,
            saveMixin,
            actionsMixin,
            basisdeegActionsMixin,
            { /* init + helpers */ }
        );
    });
});
```

Bundling-regel uit `package.json`:

```json
"build:recipe-detail": "esbuild static/js/sheets/recipe-detail/index.js --bundle --outfile=static/js/sheets/recipe-detail.bundle.js --format=iife --target=safari14"
```

Wanneer toepassen: Alpine-component groeit voorbij 500r of vijf duidelijk gescheiden verantwoordelijkheden (navigatie, state, save, load, formatters). Eén feature, één bundel, geen ad-hoc `<script>` voor losse modules.

### 21.2 Pattern 2 - Templates via include-router

Folder-conventie: `templates/<app>/<page>/_<naam>.html` voor de partials, `<page>.html` als router. De router bevat layout-frame en een `{% if/elif %}`-keten die op basis van een view-context-variabele één partial includet. Partials kennen alleen hun eigen scope en mogen niet onderling includen.

Letterlijk uit `templates/settings/settings.html` (router-keten, ingekort):

```django
{% if active_tab == 'uitstraling' %}
    {% include "settings/_tab_uitstraling.html" %}
{% elif active_tab == 'teksten' %}
    {% include "settings/_tab_teksten.html" %}
{% elif active_tab == 'bestelproces' %}
    {% include "settings/_tab_bestelproces.html" %}
{% elif active_tab == 'locaties' %}
    {% include "settings/_tab_locaties.html" %}
{# ... 15 verdere takken weggelaten ... #}
{% endif %}
```

Wanneer toepassen: template groeit voorbij 500r of de logische sectie-grenzen zijn al zichtbaar (tabs, stappen, drawer-secties). Eén router per page, geen geneste routers in partials.

### 21.3 Pattern 3 - Per-page CSS via `<link>`-tag

Folder-conventie: `static/css/<context>/<page>.css` voor page-specifieke CSS (`backoffice/`, `webshop/css/pages/`) en `static/css/components/<naam>.css` voor cross-page herbruikbare componenten. Page-CSS wordt geladen via een `<link>`-tag in de page-template, niet bijgevoegd aan `main.css`.

In MadeFlow zijn op dit moment twee laad-mechanismes in gebruik, afhankelijk van de base-template:

Backoffice (`templates/base.html` heeft GEEN `extra_css`-block): inline `<link>` aan het begin van `{% block content %}`. Letterlijk uit `templates/production/matrix_v2.html`:

```django
{% block content %}
    <link rel="stylesheet" href="{% static 'css/backoffice/matrix.css' %}">
    <div class="pm" x-data="productionMatrix" ...>
```

Webshop (`templates/webshop/base.html` heeft `{% block extra_css %}{% endblock %}` in `<head>`): standaard Django-blocktoekenning. Letterlijk uit `templates/webshop/checkout.html`:

```django
{% block extra_css %}
    <style>
        .checkout-success { /* ... */ }
    </style>
{% endblock %}
```

Wanneer toepassen: CSS-cluster hoort bij precies één page (matrix, checkout, productlijst) of een cluster overschrijdt 600r in `main.css`. Eén page-CSS-file per page, geen page-CSS gemixt in `components/`.

Open punt voor later: de backoffice-`base.html` mist nog een `{% block extra_css %}`-block. Tot dat eenmalig wordt toegevoegd blijven beide laad-mechanismes naast elkaar bestaan. Deze sectie documenteert ze allebei zodat nieuwe features niet hoeven gokken.

### 21.4 Max-regels per filetype

Hieronder de harde limiet per filetype. De waardes worden afgedwongen via `scripts/check_architecture_size.sh` en gepind in `tests/architecture_baseline.json` (zie ook COMMIT_2 in `docs/plans/PLAN_FRONTEND_GODFILES.md` voor uitbreiding naar frontend-extensies).

| Filetype | Max regels | Reden |
|----------|------------|-------|
| `.py` (model/view/service) | 400 | Bestaande baseline, sectie 9 |
| `.html` (template) | 500 | Boven 500r wordt include-router nodig (21.2) |
| `.css` | 600 | Boven 600r wordt per-page-extractie nodig (21.3) |
| `.js` (Alpine-component of helper) | 500 | Boven 500r wordt mixin-bundel nodig (21.1) |

`tests/architecture_baseline.json` is de bron van waarheid. Een file boven de limiet die nog in de baseline staat is een gepinde uitzondering en moet via een actief plan worden afgebouwd, niet stilzwijgend geaccepteerd.

### 21.5 Wat hoort NIET in `components/`

`static/css/components/` (en `static/webshop/css/components/`) is gereserveerd voor herbruikbare UI-elementen die op minimaal twee verschillende pages voorkomen. Page-specifieke CSS hoort daar niet. Zonder die regel wordt `components/` binnen zes maanden de volgende godfile-folder.

Concreet:

- Een file in `components/` MOET een UI-element zijn dat op minstens twee pages hergebruikt wordt (badge, tab-bar, form-control, table). Eénmalig gebruik = page-CSS, niet component-CSS.
- Naming-prefix verplicht om cross-page selector-conflicten uit te sluiten: `.bo-badge` (backoffice), `.ws-cart` (webshop), niet `.badge` of `.cart`.
- Page-specifieke CSS hoort in `backoffice/<page>.css` of `webshop/css/pages/<page>.css`, nooit in `components/`.
- Een nieuwe file in `components/` vraagt om een korte regel in de commit-message die de twee bestaande gebruiks-pages benoemt. Geen vermelding = page-CSS, niet component-CSS.

### 21.6 Type-checking met JSDoc (geen TypeScript build-step)

Nieuwe mixin-files krijgen `// @ts-check` op regel 1 zodat VSCode en `tsc --noEmit -p jsconfig.json` ze type-checken zonder build-step. Pre-existing JS waar nog geen type-coverage voor bestaat krijgt `// @ts-nocheck` of wordt uitgesloten via `jsconfig.json` exclude. Een `.ts` compiler is niet vereist - JSDoc-annotaties in plain JS volstaan.

Configuratie staat in `jsconfig.json` (repo-root) met `"strict": true`, `checkJs: true`, en een `include`-lijst voor de gechecked directories. Bestand mag groeien als meer mixins worden ge-typed.

Blueprint: zie `static/js/products-form/state.js` (COMMIT_19 van PLAN_FRONTEND_GODFILES). Een `@typedef` voor de domein-shape (bijv. `Product`) en een `@returns`-annotatie op de factory-function geven full type-coverage voor het state-object zonder runtime-cost.

Voor cross-mixin methods (`this.x` calls naar methods in een ander mixin-bestand): TypeScript ziet elke mixin als losse module en kan de merged shape uit `Object.assign(state, ...mixins)` niet inferren. Twee opties:

1. **Volledige typing**: definieer een gedeelde `@typedef` voor het samengevoegde object en annoteer elke mixin met `@this {SharedShape}`. Voorbeeldcommit volgt indien praktijk-druk daarom vraagt.
2. **Selectieve typing**: alleen state-files krijgen `// @ts-check` (geen cross-refs), method-mixins krijgen `// @ts-nocheck`. Dat is de huidige conventie, met state als single source of truth voor de shape.

Verifier: `npx -p typescript@5 tsc --noEmit -p jsconfig.json` moet exit 0 geven. Bij nieuwe `// @ts-check` files: voer dit commando uit voor commit.

### 21.7 Design tokens als JSON

K5 tokens worden runtime gegenereerd door `branding/views.py` (zie `brandkit_css` view) als CSS custom properties op basis van het BrandKit-model per tenant. Voor consumers buiten Django (email-templates die statisch worden gerendered, toekomstige mobile-app build-steps, marketing-site CI) is een platform-onafhankelijk JSON-formaat beschikbaar:

- `static/tokens/k5.schema.json` - JSON Schema dat de token-structuur definieert (color/font/radius/space/layout categorieën).
- `static/tokens/k5.example.json` - een voorbeeld-tenant-configuratie als referentie.
- `scripts/generate_tokens.py` - leest een JSON-bestand en print `:root {}` CSS naar stdout.

Gebruik:

```bash
python scripts/generate_tokens.py static/tokens/k5.example.json > /tmp/k5.css
```

De Django runtime (`brandkit_css` view) blijft de bron-van-waarheid voor backoffice + webshop. De JSON is een afgeleide met dezelfde structuur. Toekomstige uitbreiding: een management-command kan per tenant een JSON-snapshot wegschrijven die door externe consumers wordt opgehaald.

### 21.8 Shell-file convention

Drie bestanden zijn aangeduid als **shell-files**: ze mogen bewust groter zijn dan de default `.css` / `.html` budgets uit 21.4, omdat ze platform-brede primitives bevatten die elke page nodig heeft (reset, layout, sidebar, top-bar, body-typo, utilities, root-template loaders).

| Bestand | Huidige pin | Doelband | Rol |
|---------|-------------|----------|-----|
| `static/css/main.css` | 1754 | <2000 | Backoffice app-shell |
| `static/webshop/css/style.css` | 1286 | <1300 | Webshop shell |
| `templates/base.html` | 736 | <800 | Root-template + `<link>`-loaders |

Het verschil met "gewone" CSS-files: shell-files krijgen géén nieuwe page-specifieke clusters of cross-page restyling. Wel toegestaan:

- Platform-brede primitives die op letterlijk elke (of bijna elke) page nodig zijn (reset, sidebar, layout).
- Cross-cutting utility-classes met een duidelijk afgebakende prefix.
- In `base.html`: `<link>`-tags voor `components/`-bestanden en site-brede meta/head-content.

NIET toegestaan in een shell-file:

- Page-specifieke clusters (bijv. dashboard, products-list, POS, een single-page widget). Die horen in `static/css/backoffice/<page>.css` of `static/webshop/css/pages/<page>.css`.
- Cross-page restyling-blokken die alleen een handvol page-templates raken. Die horen in een `components/`-file als hergebruik aantoonbaar is, of in een page-file als het maar één plek is.
- Mobile-overrides die bij een specifieke component horen. De `@media`-block moet onderaan dat componentbestand, niet in een centraal "responsive" blok in de shell.

**Bij twijfel of een nieuwe regel shell-werk is**: nee. Maak een page- of component-file aan. De pre-commit gate (`scripts/check_architecture_size.sh`) blokkeert groei voorbij de pin in `tests/architecture_baseline.json`. Een verhoging van de pin vereist een expliciete rationale in de commit-message én een check dat de toegevoegde inhoud werkelijk shell-werk is (zie hierboven). Bij twijfel: een plan-doc dat de groei motiveert, niet stilzwijgend ophogen.

Krimp via een split-commit (een cluster eruit knippen naar een page/component-file) is wél bedoeld: de pin gaat in dezelfde commit naar beneden, met de nieuwe `wc -l`-waarde.

Achtergrond: `docs/plans/PLAN_FRONTEND_GODFILES.md` (Fase 1-5) en `docs/plans/PLAN_CSS_SHELL_OPRUIMEN.md` (Fase 1-6) hebben main.css van 5975r en webshop/style.css van 3280r teruggebracht tot deze shell-doelband.

---

## Changelog

| Datum | Wat |
|-------|-----|
| 2026-09-01 | Het vaste-bestelling uitlegblok vastgelegd: vier regels over inhoud, ritme, live prijs en stoppen, gedeeld door checkout, bevestiging en order wijzigen. |
| 2026-05-26 | Order-detail cohesie + verrijking (PLAN_ORDER_DETAIL_COHESIE). Nieuwe patronen: kop-toolbar op de tabs-rij (acties rechts naast de tabs), info-chips (opt-chip/text-chip) bij bestelregels, `tag-yes`/`tag-todo`-statusindicatoren (groen "ja" / amber "actie nodig"), statuslog-tijdlijn in de Logs-tab. Conventie: nieuwe order-detail-CSS landt in `static/css/backoffice/_order_detail_cohesie.css` (geladen NA `_order_detail_layout.css`, dat op zijn architecture-baseline staat). Radius-correctie: status-track-card 12px -> 10px (terug in de 4/6/8/10-ladder). Detail: `docs/features/order-detail-ui.md`. |
| 2026-05-21 | QuickView content opgedeeld per type. `_quickview-content.css` (2203r god-file) gesplitst in shell (`_quickview-content.css` 336r) + 3 content-type files: `_quickview-recipe.css` (416r), `_quickview-customer.css` (231r), `_quickview-product.css` (1273r, incl. availability-editing, baseline-pin met rationale). PLAN_QUICKVIEW_CONTENT_OPDELEN afgerond. |
| 2026-05-21 | Subsectie 21.8 "Shell-file convention" toegevoegd. Definieert main.css / webshop/style.css / base.html als bewuste shell-files met doelbanden en regels wat wel/niet toegestaan is. Sluitstuk PLAN_CSS_SHELL_OPRUIMEN. |
| 2026-02-26 | Token prefix gemigreerd van --brand-* naar --color-* (sync met v1.11.0 codebase migratie) |
| 2026-02-21 | Samenvoeging DESIGN_SYSTEM.md + BACKOFFICE_DESIGN_SPEC.md tot één platformbreed document. Bouwplan-secties (implementatieplan, acceptance criteria) verwijderd — die horen in planningsdocs. |
| 2026-02-21 | K5 tokens N/O/P (button) als afgeleide waarden (nullable in DB, berekend on-the-fly), adaptieve knoptekstkleur documentatie, ShowcaseCard carousel + Instagram knop in component-inventaris |
| 2026-02-19 | derive_palette() documentatie, font preset systeem geupdate naar 4 presets, backoffice componenten toegevoegd (KPI-tile, sub-inbox, QuickView, settings componenten), scope uitgebreid naar backoffice waar relevant |
| 2026-02-16 | Sync met werkelijke code: flat kleuren (geen gradients), geen breathe/glow, single tinted shadows, CSS variabelen naar --color-* namen, derived tokens aangevuld, font theme presets, component-inventaris uitgebreid met homepage/v1.1.0 features |
| 2026-02-09 | BACKOFFICE_DESIGN_SPEC.md vastgesteld |
| 2026-02-08 | Afgeleide kleuren (Python-berekend), font-rollen hernoemd (Display naar Heading), BrandKit velden toegevoegd aan font-tabel |
| 2026-02-08 | Initiele versie op basis van productlijst en checkout prototypes |

---

**Dit document is de bron van waarheid voor alle visuele ontwerpkeuzes in het platform. Elke nieuwe pagina, component of styling-keuze wordt hieraan getoetst.**
