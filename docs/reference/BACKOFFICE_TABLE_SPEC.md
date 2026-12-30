# Backoffice Table Component - Bouwspecificatie

**Status**: LEVEND DOCUMENT
**Branch**: `platform`
**Scope**: Alle lijstweergaven in de backoffice (bestellingen, klanten, productie, recepturen, producten)
**Eigenaar**: de productowner
**Laatste update**: 16 maart 2026
**Prototypes**: `mf-table-v6-mobile.html`, `mf-table-v6-desktop.html`

---

## 0. Ontwerpprincipe

De bakker opent de backoffice en ziet in twee seconden wat aandacht nodig heeft. Geen overbodige kolommen, geen visuele ruis. Elke tabel heeft drie lagen: scannen (rij-indicatoren), filteren (tabs), en details (QuickView). De bakker hoeft de lijstpagina niet te verlaten om 80% van de dagelijkse taken af te handelen.

---

## 1. Architectuur

Eén herbruikbaar component, twee weergaven:

| Breakpoint | Weergave | QuickView |
|---|---|---|
| < 768px | Kaartweergave (flex rows) | Bottom drawer (sheet) |
| >= 768px | Echte `<table>` met kolommen (class `.desktop-table`) | Slide-in panel rechts (420px) |

Elke backoffice-pagina configureert: kolommen, tabs, badge-kleuren, sort-opties, QuickView-inhoud en acties.

---

## 2. Page header

```
[Paginatitel]                    [xx totaal]
```

| Element | Mobile | Desktop |
|---|---|---|
| Titel | `--font-heading`, 20px, 700, `--color-text-accent` | 24px |
| Count | `--font-ui`, 12px, `--color-text-light` | 13px |
| Padding | 16px horizontal, 16px top, 12px bottom | 24px horizontal, 24px vertical |

---

## 3. Table wrap

| Property | Mobile | Desktop |
|---|---|---|
| Container | `border-top` + `border-bottom` 1px `--color-border-light` | `border` 1px `--color-border-light`, `border-radius: 12px` (`--radius-lg`), `box-shadow: 0 1px 3px rgba(58,50,38,0.04)` |
| Background | `--color-background-light` | `--color-background-light` |

---

## 4. Tab bar

Horizontale tabs met accent-onderlijn. Identiek op mobile en desktop.

### 4.1 Layout

```
[Tab 1] [Tab 2] [Tab 3]   |  [zoekbalk?] [Q] [=]
 tabs (flex:1)             |  actions (flex-shrink:0)
```

De verticale border-left op `.tab-bar-actions` scheidt tabs van acties en schuift mee als het zoekveld opent.

### 4.2 Tabs

Elke tabel heeft minimaal deze tabs:

| Tab | Filter | Altijd aanwezig |
|---|---|---|
| Alles | Geen filter | Ja |
| Nieuw | `is_seen = false` | Alleen als count > 0 |
| Opmerking | `customer_note != ''` | Alleen als count > 0 |

Extra tabs per pagina mogelijk (zie sectie 11).

| Property | Waarde |
|---|---|
| Font | `--font-body`, 14px, 400 |
| Kleur default | `--color-text-light` |
| Kleur hover | `--color-text` |
| Kleur actief | `--color-accent`, font-weight 600 |
| Onderlijn actief | 2px solid `--color-accent` |
| Padding | 12px 16px 10px (mobile), 14px 20px 12px (desktop) |

### 4.3 Tab counts

Teller achter de tab-tekst. `border-radius: 12px` (`--radius-lg`).

| State | Achtergrond | Tekst |
|---|---|---|
| Default | `--color-background-dark` | `--color-text-light` |
| Actieve tab | `--color-accent` | `#fff` |
| Opmerking (altijd) | `#d07030` | `#fff` |

Font: 10px, 700.

### 4.4 Zoeken

Het zoekveld zit in `.tab-bar-actions`, links van het zoekicoon. Bij klik op het icoon schuift het veld naar links uit.

| Property | Mobile | Desktop |
|---|---|---|
| Max-width open | 180px | 240px |
| Transitie | `max-width 250ms ease, opacity 150ms ease` | idem |
| Input stijl | `border: 1px solid --color-border-light`, `border-radius: 8px`, `padding: 6px 12px`, `font-size: 13px` | idem |
| Achtergrond | `--color-background-light` (dekkend, geen doorschijnen) | `--color-background` |
| Focus | `border-color: --color-accent` | idem |
| Sluiten | Blur bij leeg veld = veld klapt dicht | idem |

### 4.5 Sorteren

| Platform | Mechanisme |
|---|---|
| Mobile | Sort-icoon (filterlijntjes) naast zoekicoon, opent popover |
| Desktop | Klikbare kolomheaders met sort-pijltjes |

**Sort popover (mobile)**:
- Absolute positioned, 220px breed, `border-radius: 8px`
- Opties: datum (nieuwst/oudst), bedrag (hoog/laag), klant A-Z, status
- Actieve optie: `--color-accent`, 600 weight, accent-tint achtergrond

**Kolomheaders (desktop)**:
- `data-sortable` attribute op sorteerbare `<th>`
- Hover: pijltje verschijnt (opacity 0.3)
- Actief: `aria-sort="ascending|descending"`, kleur `--color-accent`, vol pijltje

**Icoon-only kolommen (geen kop-tekst)**: smalle kolommen voor een statusvlag kunnen een neutraal icoon-vierkantje (`.c-flag--head`, 24x24) als kop hebben in plaats van een woord, met de betekenis via `[data-tooltip]`. Voorbeeld klantenlijst: persoon (account), "≠" (afwijking), "#" (aantal bestellingen). Zulke koppen blijven sorteerbaar (`sortColumn(...)` + sort-tri); de cel toont per rij het gekleurde icoon.

---

## 5. Rij-layout

### 5.1 Mobile (kaartweergave)

```
☐ | ZA   | naam...  [OPM?] [BADGE] | € bedrag
36  46px   flex:1                      68px
```

| Onderdeel | CSS | Details |
|---|---|---|
| Checkbox | 36px breed, gecentreerd | 16x16px, `border-radius: 4px`, 2px border |
| Datum | 46px vast, `--font-ui` 11px, 500 | Dagnaam bovenaan (10px, 600, uppercase), datum eronder |
| Body | flex:1, min-width:0, gap:6px | Naam + optioneel OPM tag + badge |
| Naam | 13px, 500, ellipsis | `.is-new`: 600, `--color-text-accent` |
| Bedrag | 68px vast, `--font-ui` 13px, 500, rechts, tabular-nums | Tabular-nums |

Min-height per rij: **44px** (touch target).

### 5.2 Desktop (tabel)

Kolomvolgorde: checkbox, datum, bestelling, klant, locatie, opm, status, totaal.

| Kolom | Breedte | Sorteerbaar | Details |
|---|---|---|---|
| Checkbox | 44px | Nee | Check-all in header |
| Datum | 100px | Ja | `--color-text-light`, 13px |
| Bestelling | 80px | Ja | 600 weight, `--color-text-accent` |
| Klant | flex | Ja | 500, `.is-new`: 600 + accent |
| Locatie | flex | Ja | `--color-text-light`, 13px |
| Opm | 50px | Nee | Gecentreerd, OPM tag of leeg |
| Status | 90px | Nee | Badge |
| Totaal | 100px | Ja | `--font-ui` tabular-nums, rechts, tabular-nums |

Klant en Locatie delen de beschikbare flex-ruimte.

Cel-padding: `12px 16px`. Header font: 11px, 600, uppercase, 0.8px spacing.

---

## 6. Rij-states

| State | Visueel | CSS class |
|---|---|---|
| Default | Geen achtergrond | `.row` / `<tr>` |
| Nieuw | Groene inset border links 3px (`--color-accent`) + naam bold | `.is-new` |
| Opmerking | Koper-tint achtergrond `rgba(208,112,48,0.06)` | `.has-remark` |
| Nieuw + opmerking | Groene border + koper-tint | `.is-new.has-remark` |
| Afwijkend (override) | Inset border links 3px (`--color-accent`), klantenlijst | `.row-deviating` |
| Geselecteerd | Accent-tint achtergrond `rgba(90,138,74,0.08)` | `.is-selected` |
| Geannuleerd | `opacity: 0.5`, bedrag doorgestreept | `.is-cancelled` |
| Hover (desktop) | `rgba(90,138,74,0.04)` | `:hover` |
| Active/press | `rgba(90,138,74,0.08)` | `:active` |

Prioriteit bij overlap: geselecteerd > opmerking > nieuw > default.

**NB - marker is context-afhankelijk:** de inset-border-marker (3px `--color-accent` links) betekent op de orderlijst "Nieuw" (`.is-new`) en op de klantenlijst "Afwijkend" (`.row-deviating`). Per pagina is er maar één betekenis (de klantenlijst kent geen "Nieuw"-state), maar dezelfde vormtaal staat dus voor twee dingen. Bewuste keuze; heroverweeg bij een pagina die beide states zou tonen.

---

## 7. Badges & OPM tag

### 7.1 Gedeelde vormtaal

Badges en OPM tag hebben identieke vorm. Verschil is alleen kleur.

| Property | Waarde |
|---|---|
| Padding | 1px 6px |
| Border-radius | 4px (conform DS: 4-6px kleine elementen) |
| Font | `--font-ui`, 9px, 700, uppercase, letter-spacing 0.5px |
| Breedte in mobile body | 72px vast, gecentreerd |

### 7.2 Kleurenschema

| Badge | Class | Achtergrond | Gebruik |
|---|---|---|---|
| Nieuw | `badge--accent` | `--color-accent` #5a8a4a | Ongelezen bestelling |
| Inplannen | `badge--warning` | `--color-warning` #c49a3c | Bezorgorder zonder productiedatum |
| Betaling | `badge--danger` | `--color-error` #b33d35 | Mislukte/open betaling |
| Klaar | `badge--success` | `--color-success` #4e7a96 | Afgehandeld |
| Open | `badge--neutral` | #9a8d7e (warm taupe) | Wacht op actie |
| Annulering | `badge--danger` | `--color-error` #b33d35 | Geannuleerde order |
| **OPM** | `opm-tag` | `#d07030` (koper) | Klantopmerking aanwezig |

Alle badges: witte tekst op volle kleur. Geen outline-variants.

### 7.3 OPM vs. Inplannen

OPM (`#d07030` koper) en Inplannen (`#c49a3c` goud) zijn bewust verschillende kleuren. OPM is informatief (er is een opmerking), Inplannen is een actie (er moet iets gebeuren).

---

## 8. Bulk acties

### 8.1 Floating bulk bar

Verschijnt als >= 1 checkbox aangevinkt. Verdwijnt bij 0.

| Property | Mobile | Desktop |
|---|---|---|
| Positie | Fixed bottom center | Fixed bottom center |
| Achtergrond | `--color-text-accent` | idem |
| Border-radius | 14px | 16px |
| Shadow | `0 -4px 24px rgba(0,0,0,0.15)` | idem |
| Animatie | `bottom: -80px` naar `20px`, 350ms spring curve | naar `24px` |
| Tekst | `--font-ui`, 12px, wit | 13px |

### 8.2 Standaard acties

| Actie | Beschikbaar op |
|---|---|
| Pakbonnen (batch PDF) | Bestellingen |
| Status wijzigen | Bestellingen |
| Exporteren (CSV) | Alle tabellen |
| Alles selecteren | Alle tabellen |

Knoppen in bar: `background: rgba(255,255,255,0.15)`, `border: 1px solid rgba(255,255,255,0.2)`, `border-radius: 8px`.

---

## 9. QuickView

Snel detailoverzicht zonder de pagina te verlaten. Navigeerbaar met j/k of pijltjes.

### 9.1 Shell (universeel)

| Property | Mobile (drawer) | Desktop (panel) |
|---|---|---|
| Type | Bottom sheet, schuift omhoog | Slide-in rechts |
| Breedte | 100% | 460px |
| Max-hoogte | 85vh | 100vh |
| Border-radius | 20px 20px 0 0 | Geen (flat rechts) |
| Shadow | - | `-8px 0 24px rgba(0,0,0,0.08)` |
| Overlay | `rgba(0,0,0,0.3)` | `rgba(0,0,0,0.2)` |
| Animatie | `translateY(100%)` naar `translateY(0)`, 300ms | `translateX(100%)` naar `translateX(0)`, 300ms |
| Handle | 36x4px balk, `--color-border`, `border-radius: 2px` | Geen |

### 9.2 Header

```
[#nummer] [BADGE]          [<] [2 van 10] [>] [x]
```

| Element | Mobile | Desktop |
|---|---|---|
| Titel | `--font-heading`, 18px, 700 | 20px |
| Nav buttons | 32x32px, `border-radius: 8px` | 34x34px |
| Counter | `--font-ui`, 11px, `--color-text-light` | 12px |
| Sluiten | X icoon, `--color-text-light` | idem |
| Sticky | Nee | Ja (`position: sticky; top: 0`) |

### 9.3 Body componenten (herbruikbaar)

| Component | Class | Beschrijving |
|---|---|---|
| Key-value rij | `.qv-row` | Label links, waarde rechts, dashed border-bottom |
| Opmerking blok | `.qv-remark` | Koper border-left 3px, tint achtergrond, titel uppercase |
| Sectie header | `.qv-section` | 11px, uppercase, `--color-text-light`, 600 |
| Mono waarde | `.qv-mono` | `--font-ui` tabular-nums |
| Totaal waarde | `.qv-total` | `--font-ui` tabular-nums, 600 |
| Actie buttons | `.qv-actions` | Flex row, 1 primary + 1-2 secondary |

### 9.4 Keyboard shortcuts

| Key | Actie |
|---|---|
| `j` of `ArrowRight` | Volgende item |
| `k` of `ArrowLeft` | Vorige item |
| `Escape` | Sluiten |

---

## 10. Table footer

```
[10 van 24 {items}]          [Meer laden]
```

| Element | Waarde |
|---|---|
| Font | `--font-ui`, 12px, `--color-text-light` |
| Meer laden | `--color-accent`, 13px, 600 |
| Padding | 12px 16px |
| Border-top | 1px `--color-border-light` |

Pagination: cursor-based (geen page numbers). Default 25 items, meer laden haalt volgende 25 op.

---

## 11. Empty states

Wanneer een tab of zoekresultaat 0 items heeft:

### 11.1 Layout

Gecentreerd in de tabel-area, minimaal 200px hoog.

```
        [icoon]
    [korte tekst]
  [optionele actie]
```

| Element | Waarde |
|---|---|
| Icoon | 48px, `--color-text-light`, opacity 0.4 |
| Tekst | `--font-body`, 14px, `--color-text-light`, max 40 tekens |
| Actie | Tekst-link in `--color-accent`, 13px, 600 |

### 11.2 Teksten per situatie

| Situatie | Tekst | Actie |
|---|---|---|
| Lege tab "Alles" | "Nog geen {items}" | - |
| Lege tab "Nieuw" | "Geen nieuwe {items}" | - |
| Lege tab "Opmerking" | "Geen opmerkingen" | - |
| Zoek zonder resultaat | "Niets gevonden voor '{query}'" | "Wis zoekopdracht" |
| Filter zonder resultaat | "Geen {items} met deze status" | "Toon alles" |

---

## 12. Pagina-configuraties

Elke backoffice-pagina configureert het tabelcomponent met:

### 12.1 Bestellingen

| Eigenschap | Waarde |
|---|---|
| Paginatitel | "Bestellingen" |
| Mobile kolommen | datum, naam, [opm], [badge], bedrag |
| Desktop kolommen | checkbox, datum, bestelling#, klant, locatie, opm, status, totaal, acties |
| Tabs | Alles, Nieuw, Opmerking |
| Sort default | Datum (nieuwst eerst) |
| Badge mapping | `nieuw` = accent, `inplannen` = warning, `betaling` = danger, `klaar` = success, `open` = neutral, `annulering` = danger |
| QuickView | Klant, datum, type, betaling, totaal, [opmerking], producten, acties |
| QV acties | Primary: contextafhankelijk (Inplannen/Pakbon), Secondary: Pakbon, Detail |
| Bulk acties | Pakbonnen, Status wijzigen, Exporteren |

### 12.2 Klanten

| Eigenschap | Waarde |
|---|---|
| Paginatitel | "Klanten" |
| Mobile kolommen | naam, [bedrijf], ordercount |
| Desktop kolommen | checkbox, naam, bedrijf, e-mail, telefoon, orders, laatst besteld, totaal besteed |
| Tabs | Alles, Nieuw, B2B |
| Sort default | Naam A-Z |
| Badge mapping | `b2b` = accent, `gast` = neutral |
| QuickView | Naam, bedrijf, e-mail, telefoon, adres, laatste 5 orders, totaal besteed |
| QV acties | Primary: Bestelling aanmaken, Secondary: Bewerken |
| Bulk acties | Exporteren |

### 12.3 Productie

| Eigenschap | Waarde |
|---|---|
| Paginatitel | "Productie" |
| Mobile kolommen | datum, productienaam, [badge], stuks |
| Desktop kolommen | checkbox, productiedatum, orders, producten (samengevat), stuks, status |
| Tabs | Alles, Vandaag, Morgen |
| Sort default | Datum (eerst komende) |
| Badge mapping | `gepland` = accent, `in productie` = warning, `klaar` = success |
| QuickView | Productiedatum, orders (lijst), producten (lijst met aantallen), totaal stuks |
| QV acties | Primary: Print baklijst, Secondary: Status wijzigen |
| Bulk acties | Baklijsten, Exporteren |

### 12.4 Recepturen

| Eigenschap | Waarde |
|---|---|
| Paginatitel | "Recepturen" |
| Mobile kolommen | naam, [categorie-badge], ingredienten-count |
| Desktop kolommen | checkbox, naam, categorie, blokken, ingredienten, laatst bewerkt |
| Tabs | Alles, [per categorie dynamisch] |
| Sort default | Naam A-Z |
| Badge mapping | categorie-kleuren dynamisch |
| QuickView | Naam, categorie, blokken (lijst), ingredienten (lijst), marge, totaalgewicht |
| QV acties | Primary: Bewerken, Secondary: Dupliceren |
| Bulk acties | Exporteren |

### 12.5 Producten

| Eigenschap | Waarde |
|---|---|
| Paginatitel | "Producten" |
| Mobile kolommen | [thumbnail], naam, [badge], prijs |
| Desktop kolommen | checkbox, thumbnail, naam, categorie, prijs, voorraad, status |
| Tabs | Alles, Actief, Inactief |
| Sort default | Naam A-Z |
| Badge mapping | `actief` = success, `inactief` = neutral, `uitverkocht` = danger |
| QuickView | Afbeelding, naam, omschrijving (preview), categorie, prijs, voorraad, recept-link |
| QV acties | Primary: Bewerken, Secondary: Webshop bekijken |
| Bulk acties | Status wijzigen, Exporteren |

### 12.6 Herhalingen

Gebouwd sep 2026 (`docs/plans/archive/PLAN_HERHALINGEN_IN_LIJSTSTIJL.md`). Volgt de kaart-rij van de bestellingenlijst (`static/css/backoffice/orders-cards.css`, sectie 12.1) in plaats van de `.desktop-table`-variant, zodat de twee lijsten onder "Mijn dag" niet van elkaar te onderscheiden zijn. Omslagpunt 768px zoals deze spec; het paneel is de generieke `.qv-panel`.

| Eigenschap | Waarde |
|---|---|
| Paginatitel | "Herhaal-bestellingen" |
| Mobile kolommen | status als kopbalk, naam, ritme + datum, [!-chip bij wachten], kebab |
| Desktop kolommen | checkbox (geen bulk-actie), datum (alleen muis-desktop), klant, ritme, opm-slot (! bij wachten), status, betaling + extra-chip + herkomst-chip, kebab |
| Tabs | Alleen actief, Inclusief gestopt (server-side, zonder tellers) |
| Sort default | Volgende afhaal (eerst) |
| Badge mapping | `actief` = success, `wacht op bevestiging` = warning (in de kolom Betaling; Status toont dan "vervalt <datum>" als tekst), `gestopt` = neutral plus gedimde rij |
| QuickView | Klant, "Naar de klantkaart", frequentie, volgende pickup, afhaalpunt, betaling, aangemaakt door, startdatum, loopt tot, producten, eenmalige extra's |
| QV acties | Eén bron (`schedule_actions()`): Betaalwijze wijzigen, Pauzeren, Stoppen; wachtend: Betaalwijze wijzigen, Aanvraag intrekken; plus Mail opnieuw sturen bij een open machtiging; gestopt: geen |
| Bulk acties | Geen |

---

## 13. CSS class-inventaris

### 13.1 Structuur

| Class | Functie |
|---|---|
| `.mobile-rows` | Container (mobile kaartjes) |
| `.table-card` | Container met border-radius (desktop) |
| `.tab-bar` | Tab + actions container |
| `.tab-bar-tabs` | Flex container voor tabs |
| `.tab` | Individuele tab button |
| `.tab-count` | Teller met aantal |
| `.tab-count--opm` | Opmerking-variant (koper) |
| `.tab-bar-actions` | Rechter actie-area met border-left |
| `.tab-bar-search` | Expandable zoekcontainer |
| `.tab-icon-btn` | Icoon-button (36x36) |
| `.search-input` | Zoekveld |
| `.sort-popover` | Sort dropdown (mobile) |

### 13.2 Rijen (mobile)

| Class | Functie |
|---|---|
| `.row` | Flex rij-container |
| `.r-check` | Checkbox kolom (36px) |
| `.r-date` | Datumkolom (46px) |
| `.r-body` | Flex naam + badges |
| `.r-name` | Klantnaam (ellipsis) |
| `.r-amount` | Bedrag rechts (68px) |

### 13.3 Tabel (desktop)

| Class | Functie |
|---|---|
| `.desktop-table` | `<table>` element |
| `.dt-check` | Checkbox kolom |
| `.dt-date` | Datumkolom |
| `.dt-customer` | Klantnaam |
| `.dt-location` | Locatie |
| `.dt-opm` | Opmerking (50px, centered) |
| `.dt-status` | Status badge |
| `.dt-amount` | Bedrag rechts |
| `.dt-actions` | Kebab menu |

### 13.4 States

| Class | Functie |
|---|---|
| `.is-new` | Groene border links + bold naam |
| `.has-remark` | Koper-tint achtergrond |
| `.is-cancelled` | Opacity 0.5, doorgestreept bedrag |
| `.is-selected` | Accent-tint achtergrond |
| `.is-active` | Actieve tab |
| `.is-open` | Open state (overlay, panel, popover) |
| `.is-visible` | Zichtbare bulk bar |
| `.is-searching` | Zoekbalk open |

### 13.5 QuickView

| Class | Functie |
|---|---|
| `.qv-overlay` | Donkere backdrop |
| `.qv-panel` | Container (drawer/panel) |
| `.qv-handle` | Drag handle (mobile) |
| `.qv-head` | Header met titel + nav |
| `.qv-body` | Scrollbare content |
| `.qv-row` | Key-value rij |
| `.qv-label` | Label (links) |
| `.qv-remark` | Opmerkingblok |
| `.qv-remark-title` | Titel opmerkingblok |
| `.qv-section` | Sectie-header |
| `.qv-mono` | Numerieke waarde (tabular-nums) |
| `.qv-total` | Vetgedrukte numerieke waarde |
| `.qv-actions` | Actie-buttons container |
| `.qv-btn-primary` | Primaire actie |
| `.qv-btn-secondary` | Secundaire actie |
| `.qv-nav-btn` | Prev/next navigatie |
| `.qv-counter` | "2 van 10" tekst |
| `.qv-close` | Sluit-knop |

### 13.6 Badges

| Class | Kleur |
|---|---|
| `.badge--accent` | `--color-accent` (groen) |
| `.badge--warning` | `--color-warning` (goud) |
| `.badge--danger` | `--color-error` (rood) |
| `.badge--success` | `--color-success` (staalblauw) |
| `.badge--neutral` | #9a8d7e (warm taupe) |
| `.opm-tag` | `#d07030` (koper) |

---

## 14. Border-radius overzicht (conform design system)

| Waarde | Elementen |
|---|---|
| 4px | Badges, OPM tag, checkboxes |
| 8px (`--radius-md`) | Inputs, knoppen, icon buttons, sort popover, QV nav buttons, QV actions, bulk buttons |
| 12px (`--radius-lg`) | Table card (desktop) |
| 14-16px | Bulk bar (floating) |
| 20px | QuickView drawer top corners (mobile) |

---

## 15. Transitie-tijden

| Element | Duur | Curve |
|---|---|---|
| Rij hover/active | 120ms | ease |
| Tab switch | 150ms | ease |
| Zoekbalk expand | 250ms | ease |
| Sort popover | instant (display toggle) | - |
| Bulk bar | 350ms | `cubic-bezier(0.34,1.56,0.64,1)` (spring) |
| QuickView open/close | 300ms | `cubic-bezier(0.4,0,0.2,1)` |
| Overlay fade | 200ms | ease |

---

## 16. Checklist nieuw tabelscherm

Bij het bouwen van een nieuw backoffice-lijstscherm:

- [ ] Kolomvolgorde en breedtes gedefinieerd (mobile + desktop)
- [ ] Tabs geconfigureerd met filter-queries en counts
- [ ] Badge-mapping vastgelegd (welke status = welke kleur)
- [ ] Sort-opties en default sort bepaald
- [ ] QuickView content gedefinieerd (welke velden, welke secties)
- [ ] QuickView acties gedefinieerd (1 primary + max 2 secondary)
- [ ] Bulk acties gedefinieerd
- [ ] Empty states teksten geschreven
- [ ] Rij-states geimplementeerd (is-new, has-remark, is-cancelled waar van toepassing)
- [ ] Touch targets >= 44px gecontroleerd
- [ ] `font-variant-numeric: tabular-nums` voor alle numerieke waarden
- [ ] Keyboard shortcuts werkend (j/k/Escape in QuickView)
- [ ] Border-radius conform sectie 14
- [ ] Transitie-tijden conform sectie 15

---

## 17. Niet doen

| Wat | Waarom niet |
|---|---|
| Horizontaal scrollen op mobile | Kaartweergave werkt beter |
| Zebra striping | Geen bewezen voordeel, voegt visuele ruis toe |
| Verticale lijnen tussen kolommen | Maakt tabel drukker, niet duidelijker |
| Inline editing in tabel | Te foutgevoelig, gebruik QuickView of detail-pagina |
| Resizable kolommen | Overkill voor doelgroep |
| Pagination met page numbers | Cursor-based "meer laden" is eenvoudiger |
| Meer dan 3 hoofdtabs | Gebruik sort/filter voor verdere verfijning |
| Outline-badges | Altijd volle kleur + witte tekst voor contrast |
