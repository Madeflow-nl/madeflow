# Backoffice Implementatie Gids

**Status**: LEVEND DOCUMENT
**Doel**: Alle backoffice pagina's ombouwen naar het UI Kit systeem
**Bronnen**: `BACKOFFICE_UI_KIT.md`, `BACKOFFICE_TABLE_SPEC.md`, `mf-bestellingen.html` (referentie-prototype)
**Laatste update**: 22 februari 2026

---

## 1. CSS Extract - Referentie uit prototype

> **Let op**: Onderstaande CSS is de oorspronkelijke kern uit het prototype. De daadwerkelijke implementatie in `main.css` wijkt op punten af (class-namen, waarden). Bij twijfel: `main.css` is leidend, niet dit document.

Onderstaande CSS is de uitgeteste kern uit het prototype als referentie.

### 1.1 Tab bar + search + sort

```css
/* Tab bar */
.tab-bar {
  display: flex;
  align-items: stretch;
  background: var(--color-background-light);
  border: 1px solid var(--color-border-light);
  border-radius: var(--radius-lg);
  overflow: hidden;
  margin-bottom: 16px;
}
.tab-bar.is-searching .tab-scroll { display: none }
.tab-bar.is-searching .search-box { display: flex }

.tab-scroll {
  display: flex;
  align-items: center;
  gap: 0;
  overflow-x: auto;
  flex: 1;
  padding: 0 4px;
  -webkit-overflow-scrolling: touch;
}
.tab-scroll::-webkit-scrollbar { display: none }

.tab {
  padding: 10px 14px;
  font: 400 13px var(--font-ui);
  color: var(--color-text-light);
  white-space: nowrap;
  cursor: pointer;
  border: none;
  background: none;
  border-bottom: 2px solid transparent;
  transition: all 120ms;
}
.tab:hover { color: var(--color-text) }
.tab.is-active {
  color: var(--color-accent);
  border-bottom-color: var(--color-accent);
  font-weight: 600;
}
.tab-count {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  border-radius: 9px;
  font: 700 10px var(--font-ui);
  color: var(--color-background-light);
  margin-left: 6px;
}
.tab.is-active .tab-count { background: var(--color-accent) }
.tab:not(.is-active) .tab-count {
  background: var(--color-text-light);
  opacity: 0.6;
}

.tab-bar-actions {
  display: flex;
  align-items: center;
  gap: 2px;
  padding: 0 8px;
  flex-shrink: 0;
  border-left: 1px solid var(--color-border-light);
  align-self: stretch;
  position: relative;
}
.tab-icon-btn {
  width: 32px;
  height: 32px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: none;
  background: none;
  color: var(--color-text-light);
  cursor: pointer;
  border-radius: var(--radius-md);
  transition: all 100ms;
}
.tab-icon-btn:hover {
  background: var(--color-background-dark);
  color: var(--color-text);
}
.tab-icon-btn svg { width: 18px; height: 18px }

/* Search box (hidden by default) */
.search-box {
  display: none;
  flex: 1;
  align-items: center;
  padding: 0 12px;
  gap: 8px;
}
.search-input {
  flex: 1;
  border: none;
  background: none;
  font: 400 13px var(--font-ui);
  color: var(--color-text);
  outline: none;
}

/* Sort popover */
.sort-popover {
  display: none;
  position: absolute;
  right: 8px;
  top: 100%;
  min-width: 180px;
  background: var(--color-background-light);
  border: 1px solid var(--color-border-light);
  border-radius: var(--radius-lg);
  box-shadow: 0 8px 28px rgba(58,50,38,0.12), 0 2px 6px rgba(58,50,38,0.06);
  z-index: 100;
  padding: 4px;
  flex-direction: column;
  gap: 2px;
}
.sort-popover.is-open { display: flex }
.sort-option {
  display: block;
  width: 100%;
  padding: 9px 14px;
  border: none;
  background: none;
  font: 400 13px var(--font-ui);
  color: var(--color-text);
  cursor: pointer;
  text-align: left;
  border-radius: var(--radius-md);
}
.sort-option:hover { background: var(--color-background-dark) }
.sort-option.is-active {
  background: var(--color-background-dark);
  font-weight: 600;
  color: var(--color-accent);
}
.sort-dir {
  font-size: 11px;
  color: var(--color-text-light);
  margin-left: 2px;
}
.sort-option.is-active .sort-dir { color: var(--color-accent) }
```

### 1.2 Desktop tabel

```css
.bo-table { display: table; width: 100%; border-collapse: collapse }
.bo-table thead th {
  font: 600 11px var(--font-ui);
  text-transform: uppercase;
  letter-spacing: 0.8px;
  color: var(--color-text-light);
  text-align: left;
  padding: 10px 14px;
  border-bottom: 1px solid var(--color-border-light);
  white-space: nowrap;
  cursor: pointer;
  user-select: none;
}
.bo-table thead th:hover { color: var(--color-text) }

/* Sort driehoekje */
.sort-tri {
  display: inline-block;
  width: 0; height: 0;
  vertical-align: middle;
  margin-left: 4px;
  border-left: 4px solid transparent;
  border-right: 4px solid transparent;
  border-top: 5px solid currentColor;
  opacity: 0.25;
  transition: opacity 100ms;
}
th:hover .sort-tri { opacity: 0.5 }
th.is-sorted { color: var(--color-accent) }
th.is-sorted .sort-tri { opacity: 1 }
th.is-sorted.sort-asc .sort-tri {
  border-top: none;
  border-bottom: 5px solid currentColor;
}

.bo-table tbody tr {
  border-bottom: 1px solid var(--color-border-light);
  cursor: pointer;
  transition: background 120ms;
  position: relative;
}
.bo-table tbody tr:last-child { border-bottom: none }
.bo-table tbody tr:hover { background: rgba(90,138,74,0.04) }
.bo-table tbody tr.is-new { box-shadow: inset 3px 0 0 var(--color-accent) }
.bo-table tbody tr.has-remark { background: rgba(208,112,48,0.06) }
.bo-table tbody tr.is-cancelled { opacity: 0.5 }
.bo-table tbody td {
  padding: 11px 14px;
  font-size: 13px;
  vertical-align: middle;
}
```

### 1.3 Mobile cards

```css
.bo-card-row {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 14px 16px;
  border-bottom: 1px solid var(--color-border-light);
  cursor: pointer;
  transition: background 120ms;
}
.bo-card-row:active { background: var(--color-background-dark) }
.bo-card-row.is-new { box-shadow: inset 3px 0 0 var(--color-accent) }
.bo-card-row.has-remark { background: rgba(208,112,48,0.06) }
.bo-card-main { flex: 1; min-width: 0 }
.bo-card-right { text-align: right; flex-shrink: 0 }
```

### 1.4 Kebab menu (desktop dropdown)

```css
.action-menu {
  display: none;
  position: absolute;
  right: 8px;
  top: calc(100% + 4px);
  min-width: 190px;
  background: var(--color-background-light);
  border: 1px solid var(--color-border-light);
  border-radius: var(--radius-lg);
  box-shadow: 0 8px 28px rgba(58,50,38,0.12), 0 2px 6px rgba(58,50,38,0.06);
  z-index: 100;
  padding: 6px;
  flex-direction: column;
  gap: 4px;
}
.action-menu.is-open { display: flex }

.action-menu-primary {
  display: block;
  width: 100%;
  padding: 9px 14px;
  border: 1px solid var(--color-accent);
  background: var(--color-background-dark);
  color: var(--color-accent);
  font: 600 13px var(--font-ui);
  cursor: pointer;
  text-align: left;
  transition: all 100ms;
  border-radius: var(--radius-md);
}
.action-menu-primary:hover {
  background: var(--color-accent);
  color: var(--color-text-button);
}

.action-menu-item {
  display: block;
  width: 100%;
  padding: 9px 14px;
  border: 1px solid var(--color-border-light);
  background: var(--color-background-dark);
  color: var(--color-text);
  font: 400 13px var(--font-ui);
  cursor: pointer;
  text-align: left;
  transition: all 100ms;
  border-radius: var(--radius-md);
}
.action-menu-item:hover {
  background: var(--color-accent);
  color: var(--color-text-button);
  border-color: var(--color-accent);
}
.action-menu-item--danger {
  color: var(--color-error);
  border-color: rgba(179,61,53,0.3);
}
.action-menu-item--danger:hover {
  background: var(--color-error);
  color: #fff;
  border-color: var(--color-error);
}
```

### 1.5 Mobile action sheet

```css
.action-sheet-overlay {
  position: fixed; inset: 0;
  background: rgba(58,50,38,0.3);
  z-index: 400;
  opacity: 0; pointer-events: none;
  transition: opacity 200ms;
}
.action-sheet-overlay.is-open { opacity: 1; pointer-events: auto }

.action-sheet {
  position: fixed; bottom: 0; left: 0; right: 0;
  background: var(--color-background-light);
  border-radius: var(--radius-lg) var(--radius-lg) 0 0;
  z-index: 401;
  transform: translateY(100%);
  transition: transform 300ms cubic-bezier(0.4,0,0.2,1);
  padding: 4px 6px env(safe-area-inset-bottom, 20px);
  display: flex; flex-direction: column; gap: 4px;
}
.action-sheet.is-open { transform: translateY(0) }

/* Primary, item, danger: zelfde stijl als desktop maar 14px font, 12px 16px padding */
.action-sheet-primary {
  /* ... border: 1px solid var(--color-accent), bg-dark, accent text, 600 weight */
}
.action-sheet-item {
  /* ... border: 1px solid var(--color-border-light), bg-dark, text color, 400 weight */
}
/* :active states ipv :hover op mobile */
```

### 1.6 QuickView panel

```css
/* Mobile: bottom drawer */
.qv-panel {
  position: fixed; bottom: 0; left: 0; right: 0;
  background: var(--color-background-light);
  border-radius: 20px 20px 0 0;
  z-index: 301;
  transform: translateY(100%);
  transition: transform 300ms cubic-bezier(0.4,0,0.2,1);
  height: 85vh;
  display: flex; flex-direction: column;
}
.qv-panel.is-open { transform: translateY(0) }

/* Desktop override */
@media (min-width: 768px) {
  .qv-overlay { display: none }
  .qv-panel {
    position: fixed; top: 0; right: 0; bottom: 0; left: auto;
    width: 420px;
    border-radius: 0;
    border-left: 1px solid var(--color-border-light);
    height: 100vh;
    transform: translateX(100%);
  }
  .qv-panel.is-open { transform: translateX(0) }
}
```

---

## 2. Pagina-inventaris

Alle backoffice lijstpagina's die omgebouwd moeten worden naar het UI Kit systeem.

| # | Pagina | Huidige URL | Data | Status |
|---|--------|-------------|------|--------|
| 1 | **Bestellingen** | `/orders/` | Order lijst | PROTOTYPE KLAAR |
| 2 | **Inbox** | `/inbox/` | Gefilterde orders (actie nodig) | Te bouwen |
| 3 | **Klanten** | `/customers/` | Customer lijst | KLAAR |
| 4 | **Producten** | `/products/` | Product lijst | KLAAR |
| 5 | **Recepturen** | `/recipes/` | Recipe lijst | KLAAR |
| 6 | **Productie** | `/production/` | Productieoverzicht per dag | Te bouwen |

---

## 3. Per pagina: kolommen, tabs, kebab-acties, QuickView

### 3.1 Bestellingen (referentie - KLAAR)

**Tabs**: Alles | Nieuw (count) | Opmerking (count)

**Kolommen desktop**:

| Kolom | Class | Sorteerbaar | Inhoud |
|-------|-------|-------------|--------|
| Checkbox | `.dt-check` | Nee | Bulk select |
| Datum | `.dt-date` | Ja (default) | `do 20 feb` |
| Order | `.dt-order` | Ja | `#1048` |
| Klant | - | Ja | Naam |
| Locatie | `.dt-location` | Ja | Afhaallocatie |
| Opm | `.dt-opm` | Ja | Badge indien aanwezig |
| Status | `.dt-status` | Ja | Status badge |
| Totaal | `.dt-amount` | Ja | `EUR 148,50` |
| Acties | `.dt-actions` | Nee | Kebab |

**Kebab-acties**:

| Actie | Type | Contextafhankelijk |
|-------|------|--------------------|
| [Primaire actie] | `action-menu-primary` | Ja: Markeer gelezen / Inplannen / Pakbon printen |
| Pakbon printen | `action-menu-item` | Nee |
| Status wijzigen | `action-menu-item` | Nee |
| Detail openen | `action-menu-item` | Nee |
| Annuleren | `action-menu-item--danger` | Nee |

**QuickView blokken**: Hero (klant + bedrag) - Opmerking (indien aanwezig) - Info grid 2x2 - Producten + totaal

---

### 3.2 Klanten

**Tabs**: Alles | Particulier | Zakelijk (B2B)

**Kolommen desktop**:

| Kolom | Sorteerbaar | Inhoud |
|-------|-------------|--------|
| Naam | Ja (default) | Klantnaam |
| Bedrijf | Ja | Bedrijfsnaam (indien B2B) |
| Email | Ja | Email adres |
| Telefoon | Nee | Telefoonnummer |
| Orders | Ja | Aantal bestellingen |
| Laatst besteld | Ja | Datum laatste order |
| Totaal besteed | Ja | Cumulatief bedrag |
| Acties | Nee | Kebab |

**Kebab-acties**:

| Actie | Type |
|-------|------|
| Nieuwe bestelling | `action-menu-primary` |
| Bestellingen bekijken | `action-menu-item` |
| Gegevens bewerken | `action-menu-item` |
| Verwijderen | `action-menu-item--danger` |

**QuickView**: Klantgegevens - Adres - Laatste 5 orders - Totaal besteed

---

### 3.3 Producten - GEBOUWD

**Tabs**: Actief (count) | Inactief (count) | Archief (count)

**Kolommen desktop**:

| Kolom | Sorteerbaar | Inhoud |
|-------|-------------|--------|
| Checkbox | Nee | Bulk select |
| Product | Ja (default) | Thumbnail 40x40 + naam + SKU |
| Categorie | Ja | Eerste categorie |
| Prijs | Ja | Retailprijs |
| Status | Ja | Actief/Inactief badge |
| Acties | Nee | Kebab |

Parent-rij met expand chevron voor varianten.

**Kebab-acties**:

| Actie | Type |
|-------|------|
| Bewerken | `action-menu-primary` |
| Dupliceren | `action-menu-item` |
| Deactiveren/Activeren | `action-menu-item` |
| Archiveren | `action-menu-item--danger` |

**QuickView**: Hero (foto+naam+SKU+pills) - Toggles (master cascade) - Prijzen (sub-toggles per klantgroep) - Info grid - Tags - Varianten - Recept link - Ingredienten - Allergenen (amber) - Changelog (lazy) - Acties

**Afwijkingen van originele spec**:
- Prijs (B2B) kolom verwijderd (staat in QuickView)
- Voorraad kolom verwijderd (niet relevant voor artisanale bakkerij)
- "Prijzen aanpassen" kebab verwijderd (zit in Bewerken formulier)
- Tabs "Alles / Actief / Inactief" vervangen door "Actief / Inactief / Archief"

---

### 3.4 Recepturen

**Tabs**: Alles | Met product | Zonder product

**Kolommen desktop**:

| Kolom | Sorteerbaar | Inhoud |
|-------|-------------|--------|
| Recept | Ja (default) | Naam |
| Product | Ja | Gekoppeld product |
| Opbrengst | Ja | Stuks per batch |
| Ingredienten | Nee | Aantal ingredienten |
| Laatst aangepast | Ja | Datum |
| Acties | Nee | Kebab |

**Kebab-acties**:

| Actie | Type |
|-------|------|
| Bewerken | `action-menu-primary` |
| Schalen | `action-menu-item` |
| Dupliceren | `action-menu-item` |
| Verwijderen | `action-menu-item--danger` |

**QuickView**: Recept naam + opbrengst - Ingredienten lijst (met gewichten) - Bereidingsstappen (samenvatting) - Gekoppeld product

---

### 3.5 Productie

**Tabs**: Vandaag | Morgen | Deze week | Alles

**Kolommen desktop**:

| Kolom | Sorteerbaar | Inhoud |
|-------|-------------|--------|
| Product | Ja (default) | Productnaam |
| Aantal | Ja | Totaal te produceren |
| Orders | Nee | Aantal orders |
| Productiedatum | Ja | Datum |
| Status | Ja | Te doen / Bezig / Klaar |
| Acties | Nee | Kebab |

**Kebab-acties**:

| Actie | Type |
|-------|------|
| Markeer klaar | `action-menu-primary` |
| Recept openen | `action-menu-item` |
| Orders bekijken | `action-menu-item` |

**QuickView**: Product + totaal aantal - Orders breakdown (welke orders, hoeveel per order) - Recept ingredienten geschaald naar totaal

---

### 3.6 Inbox

Inbox is geen aparte tabel maar een gefilterde view van Bestellingen. Gebruikt exact hetzelfde table-patroon maar met aangepaste tabs:

**Tabs**: Alles (count) | Nieuw (count) | Inplannen (count) | Betaling (count)

Rest identiek aan Bestellingen.

---

## 4. Bouwvolgorde

Prioriteit op basis van gebruiksfrequentie en prototype-status.

| Stap | Pagina | Wat te doen | Geschatte effort |
|------|--------|-------------|-----------------|
| 1 | Bestellingen | CSS extract naar main.css, template ombouwen | 2-3 uur |
| 2 | Inbox | Zelfde template als bestellingen, andere tabs/filters | 1 uur |
| 3 | Klanten | Nieuwe kolommen, QuickView definieren | 2 uur |
| 4 | Producten | Thumbnail in tabel, dual pricing kolom | 2 uur |
| 5 | Recepturen | Ingredienten count, gekoppeld product | 2 uur |
| 6 | Productie | Datum-tabs, geschaalde recepten in QV | 3 uur |

---

## 5. Implementatie checklist per pagina

Gebruik deze checklist voor elke pagina-ombouw:

```
[ ] CSS classes gebruiken uit sectie 1 (geen custom styling)
[ ] Tab bar met juiste tabs + counts
[ ] Search + sort in tab-bar-actions
[ ] Desktop tabel met sort-tri op alle kolommen
[ ] Mobile cards met kebab
[ ] Kebab menu met juiste acties (primary + standaard + danger)
[ ] QuickView met hero + info grid + detail blok
[ ] QuickView fixed height (85vh mobile, 100vh desktop)
[ ] QuickView desktop: right panel (420px, translateX)
[ ] QuickView mobile: bottom drawer (translateY)
[ ] Keyboard nav: j/k of pijltjes, Escape sluit QV
[ ] Rij-states: is-new, has-remark, is-cancelled
[ ] Bulk select checkbox in header + per rij
[ ] "X van Y" telling onderaan
[ ] "Meer laden" link (of pagination)
[ ] Lege state wanneer geen resultaten
[ ] Pre-commit check: Black, ruff, djLint, mypy groen
```

---

## 6. Django template structuur

```
templates/
  backoffice/
    _components/
      _tab_bar.html          {# Herbruikbaar: tabs, search, sort #}
      _table_header.html     {# Herbruikbaar: kolom headers met sort-tri #}
      _kebab_desktop.html    {# Herbruikbaar: dropdown menu #}
      _action_sheet.html     {# Herbruikbaar: mobile action sheet #}
      _quickview.html        {# Herbruikbaar: panel shell (head + body + actions) #}
      _empty_state.html      {# Herbruikbaar: lege state per pagina #}
    orders/
      list.html              {# Bestellingen lijstpagina #}
      _qv_order.html         {# QuickView content voor orders #}
    customers/
      list.html
      _qv_customer.html
    products/
      list.html
      _qv_product.html
    recipes/
      list.html
      _qv_recipe.html
    production/
      list.html
      _qv_production.html
```

**Principe**: de shell (tab bar, tabel, kebab, QV panel) is identiek per pagina. Alleen de kolommen, data, en QV-inhoud verschilt. Dat wordt opgelost met Django template `{% block %}` en `{% include %}`.

---

## 7. JS controller structuur

Elke lijstpagina krijgt een eigen controller (conform AJAX List Pattern uit FEATURES.md):

```
static/js/
  list-controller.js       {# Gedeelde basis: sort, filter, search, QV, keyboard #}
  orders-list.js           {# Extends: order-specifieke tabs, kebab acties, QV data #}
  customers-list.js
  products-list.js
  recipes-list.js
  production-list.js
```

`list-controller.js` bevat:
- Tab switching + filtering
- Search toggle + input handling
- Sort popover + column header sort
- QuickView open/close/navigate (j/k, Escape)
- Kebab menu open/close
- Action sheet open/close (mobile)
- Bulk select
- Outside-click handlers

Per-pagina controllers registreren alleen hun specifieke: tabs, kolommen, kebab-acties, QV render functie.
