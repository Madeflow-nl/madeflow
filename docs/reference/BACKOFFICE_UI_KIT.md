# Backoffice UI Kit - Bouwspecificatie

**Status**: LEVEND DOCUMENT
**Branch**: `platform`
**Scope**: Alle UI elementen in de backoffice
**Eigenaar**: de productowner
**Laatste update**: 22 februari 2026
**Prototype**: `mf-ui-kit.html`

---

## 0. Doel

Dit document definieert elk interface-element in de backoffice. Elke knop, elk invoerveld, elke badge ziet er overal hetzelfde uit. Geen uitzonderingen. Bouw elk scherm uit deze onderdelen.

---

## 1. Kleuren

Alle kleuren komen uit het BrandKit model en verschillen per tenant. Onderstaande hex-waarden zijn de **platformdefaults** uit `branding/models.py`. Een specifieke bakkerij kan andere waarden hebben.

| Naam | Default hex | CSS variabele | Gebruik |
|---|---|---|---|
| Accent | #c9a961 | `--color-accent` | Primaire acties, actieve states, links |
| Text Accent | #a6893f | `--color-text-accent` | Paginatitels, nadruk |
| Text | #3d3526 | `--color-text` | Standaard tekst, labels |
| Text Light | #7a6f5f | `--color-text-light` | Hulptekst, bijschriften, kolom headers |
| Border | #d4c5b0 | `--color-border` | Zwaardere randen, placeholder tekst |
| Border Light | #e8ddd0 | `--color-border-light` | Standaard randen (inputs, cards, tabel) |
| BG Page | #faf8f4 | `--color-background` | Pagina achtergrond |
| BG Light | #ffffff | `--color-background-light` | Cards, inputs, witte vlakken |
| BG Dark | #f5f1eb | `--color-background-dark` | Hover states, disabled, secties |
| Success | #6b8e5a | `--color-success` | Klaar/afgehandeld |
| Warning | #d4a574 | `--color-warning` | Inplannen, aandacht nodig |
| Danger | #c17a6b | `--color-danger` | Fouten, betaling mislukt, verwijderen |
| Opmerking | #d07030 | `--opm-color` | Klantopmerkingen (koper) |
| Button | afgeleid | `--color-button` | Primaire knop achtergrond (afgeleid van accent via derive_palette) |
| Button Text | afgeleid | `--color-text-button` | Tekst op primaire knoppen (wit of donker op basis van WCAG contrast) |

---

## 2. Typografie

| Rol | Font | Grootte | Gewicht | Kleur |
|---|---|---|---|---|
| Paginatitel | `--font-heading` (Georgia) | 22px | 700 | `--color-text-accent` |
| Subtitel | `--font-body` (system) | 16px | 600 | `--color-text-accent` |
| Body tekst | `--font-body` | 14px | 400 | `--color-text` |
| Hulptekst | `--font-ui` (system) | 12px | 400 | `--color-text-light` |
| Kolom header | `--font-ui` | 11px | 600 | `--color-text-light`, uppercase, 0.8px spacing |
| Numeriek/bedragen | `--font-ui` | 14px | 500 | `--color-text`, `font-variant-numeric: tabular-nums` |
| Label | `--font-ui` | 13px | 500 | `--color-text` |
| Foutmelding | `--font-ui` | 12px | 500 | `--color-error` |

Geen monospace font in de backoffice. Bedragen gebruiken `tabular-nums` voor uitlijning.

---

## 3. Spacing

4px grid. Gebruik alleen deze waarden:

| Token | Waarde | Gebruik |
|---|---|---|
| xs | 4px | Icon-tekst gap, checkbox-label gap |
| sm | 8px | Kleine gaps, padding compact |
| md | 12-16px | Standaard padding, veld-gap, sectie-gap |
| lg | 20-24px | Card padding, pagina-padding, grote gaps |
| xl | 32px | Ruimte tussen secties |
| 2xl | 48px | Ruimte tussen grote blokken |

---

## 4. Border radius

Vier niveaus plus radio-uitzondering. Geen pill-shapes (50px) of cirkel-elementen behalve radio button.

| Waarde | CSS | Elementen |
|---|---|---|
| 4px | `--radius-xs` | Badges, tags, status-pills, allergeen-tags |
| 6px | `--radius-sm` | Cart-count, avatars, icon buttons, chips, checkbox |
| 8px | `--radius-md` | Inputs, knoppen, toasts, toggle |
| 10px | `--radius-lg` | Cards, dialogen, drawer-corners, containers |

Uitzondering: radio button behoudt 50% (cirkel) als functioneel onderscheid t.o.v. checkbox.

Deze ladder geldt platformbreed. Single source of truth: `docs/reference/DESIGN_SYSTEM.md` sectie 4.

---

## 5. Knoppen

### 5.1 Primary

Max 1 per scherm. De belangrijkste actie.

| Property | Waarde |
|---|---|
| Achtergrond | `--color-button` |
| Tekst | `--color-text-button`, 600, 14px |
| Padding | 10px 20px |
| Min-height | 44px |
| Border-radius | 8px |
| Hover | opacity 0.9 |
| Active | scale(0.97) |
| Disabled | opacity 0.5, cursor not-allowed |
| Loading | tekst "Even geduld...", opacity 0.7, pointer-events none |

Class: `.bo-btn-primary`

### 5.2 Secondary

Ondersteunende acties. Meerdere per scherm toegestaan.

| Property | Waarde |
|---|---|
| Achtergrond | `--color-background-light` |
| Tekst | `--color-text`, 500, 14px |
| Border | 1px `--color-border-light` |
| Padding | 10px 20px |
| Min-height | 44px |
| Border-radius | 8px |
| Hover | bg `--color-background-dark`, border `--color-border` |

Class: `.bo-btn-secondary`

### 5.3 Ghost

Tekst-link stijl. Voor tertiaire acties (wissen, meer laden, alles selecteren).

| Property | Waarde |
|---|---|
| Achtergrond | geen |
| Tekst | `--color-accent`, 600, 13px |
| Padding | 8px 12px |
| Border-radius | 8px |
| Hover | bg accent 8% opacity |

Class: `.bo-btn-ghost`

### 5.3b Accent outline

Transparante knop met gouden border + tekst. Voor secundaire acties die wel prominentie verdienen (los van een gevulde primary) of die visueel naast een gekleurde badge moeten "lichten". Voorbeeld: "Adres weer geldig markeren" naast de rode "Ongeldig"-badge in de klant-hero (mail-communicatiesysteem Laag 2).

| Property | Waarde |
|---|---|
| Achtergrond | transparant |
| Tekst | `--color-accent`, 600, 14px |
| Border | 1px `--color-accent` |
| Padding | 10px 20px |
| Min-height | 44px |
| Border-radius | 8px |
| Hover | bg `--color-hover-tint`, border `--color-accent` |

Class: `.bo-btn-accent-outline`

Typisch gecombineerd met `.bo-btn-sm` (modifier 5.5) voor inline gebruik in row-context.

### 5.4 Danger

Destructieve acties (verwijderen, annuleren).

| Property | Waarde |
|---|---|
| Achtergrond | `--color-background-light` |
| Tekst | `--color-error`, 500, 14px |
| Border | 1px `--color-border-light` |
| Padding | 10px 20px |
| Min-height | 44px |
| Border-radius | 8px |
| Hover | bg danger 6%, border `--color-error` |

Class: `.bo-btn-danger`

### 5.5 Small variant

Compactere versie van elke knop. Voor gebruik in tab bars, tabelrijen.

| Property | Waarde |
|---|---|
| Padding | 6px 14px |
| Font-size | 12px |
| Min-height | 32px |

Modifier class: `.bo-btn-sm`

### 5.6 Icon button

Standalone icoon-knop (zoeken, filteren, verwijderen).

| Property | Waarde |
|---|---|
| Afmeting | 40x40px |
| Border | 1px `--color-border-light` |
| Achtergrond | `--color-background-light` |
| Border-radius | 8px |
| Icoon | 18px, `--color-text-light` |
| Hover | bg `--color-background-dark`, icon `--color-text` |

Class: `.bo-icon-btn`

### 5.7 Knopregels

- Max 1 primary per scherm
- Nooit twee primary naast elkaar
- Loading state verplicht bij API-calls
- Disabled = visueel gedempt (opacity 0.5)
- Touch targets minimaal 44px hoog

---

## 6. Invoervelden

> **Let op**: De `.bo-input`, `.bo-select`, `.bo-textarea`, `.bo-label`, `.bo-hint`, `.bo-error`, `.bo-checkbox`, `.bo-radio`, `.bo-toggle` klassen zijn nog **niet geimplementeerd** in main.css. Onderstaande specificaties zijn het ontwerp - de daadwerkelijke CSS moet nog gebouwd worden.

### 6.1 Text input

| Property | Waarde |
|---|---|
| Border | 1px `--color-border-light` |
| Border-radius | 8px |
| Padding | 10px 12px |
| Min-height | 44px |
| Font | 400, 14px, `--font-body` |
| Achtergrond | `--color-background-light` |
| Focus | border `--color-accent`, box-shadow 0 0 0 3px accent 10% |
| Placeholder | `--color-border` |
| Disabled | bg `--color-background-dark`, tekst `--color-text-light` |
| Error | border `--color-error`, bg danger 4% |
| Valid | border `--color-success` |

Class: `.bo-input`

### 6.2 Select

Zelfde styling als text input plus custom chevron SVG rechts. `appearance: none`.

Class: `.bo-select`

### 6.3 Date input

Zelfde styling als text input. Native date picker.

Class: `.bo-input` (type="date")

### 6.4 Textarea

Zelfde als text input plus:

| Property | Waarde |
|---|---|
| Min-height | 88px |
| Resize | vertical |

Class: `.bo-textarea`

---

## 7. Labels, hints & errors

| Element | Font | Kleur | Class |
|---|---|---|---|
| Label | 500, 13px, `--font-ui` | `--color-text` | `.bo-label` |
| Optioneel suffix | 400, 12px | `--color-text-light` | `.bo-label-optional` |
| Hint | 400, 12px, `--font-ui` | `--color-text-light` | `.form-hint` (`static/css/main.css`; `.bo-hint` bestaat niet) |
| Foutmelding | 500, 12px, `--font-ui` | `--color-error` | `.bo-error` |

Hints en errors staan direct onder het veld met `margin-top: 4px`.

Een hint is nooit groter dan de tekst eromheen. Geen eigen lettermaat per scherm voor `.form-hint`: de maat staat op één plek, en een token die niet bestaat valt stil terug op 16px (zo was het tot 17 dec 2026).

Foutmeldingen zijn menselijk: "Vul je naam in", niet "Dit veld is verplicht".

---

## 8. Checkbox

| Property | Waarde |
|---|---|
| Afmeting | 18x18px |
| Border | 2px `--color-border` |
| Border-radius | 4px |
| Checked | bg `--color-accent`, border accent, wit vinkje |
| Hover | border `--color-accent` |
| Min-height wrapper | 44px (touch target) |

Class: `.bo-checkbox` in wrapper `.bo-checkbox-wrap`

---

## 9. Radio

| Property | Waarde |
|---|---|
| Afmeting | 18x18px |
| Border | 2px `--color-border` |
| Border-radius | 50% |
| Checked | border accent, 8px accent dot binnenin |
| Hover | border `--color-accent` |

Class: `.bo-radio` in wrapper `.bo-radio-wrap`

---

## 10. Toggle

| Property | Waarde |
|---|---|
| Track | 40x22px, border-radius 11px |
| Track off | `--color-border` |
| Track on | `--color-accent` |
| Knob | 18px wit, border-radius 50%, shadow 0 1px 3px |
| Transitie | 200ms |

Class: `.bo-toggle` in wrapper `.bo-toggle-wrap`

---

## 11. Badges & tags

Identieke vorm, alleen kleur verschilt.

| Property | Waarde |
|---|---|
| Padding | 2px 8px |
| Border-radius | 4px |
| Font | 700, 9px, `--font-ui`, uppercase, 0.5px spacing |
| Tekst | altijd wit |

| Badge | Class | Achtergrond | Gebruik |
|---|---|---|---|
| Nieuw | `.badge--accent` | `--color-accent` #5a8a4a | Ongelezen, nieuwe items |
| Inplannen | `.badge--warning` | `--color-warning` #c49a3c | Actie vereist |
| Betaling | `.badge--danger` | `--color-error` #b33d35 | Fout, mislukt |
| Klaar | `.badge--success` | `--color-success` #4e7a96 | Afgehandeld |
| Open | `.badge--neutral` | #9a8d7e (warm taupe) | Wacht |
| Label klaar | `.badge--paars` | `--role-finish-color` | Verzendstap: label is er (verzendkoppeling) |
| Label wordt gemaakt | `.badge--paars-licht` | `--role-finish-bg`, rand `--role-finish-border`, tekst paars | Verzendstap: bezig |
| Probleem verzending | `.badge--oranje` | `--color-temp` (zelfde oranje als het "!") | Adres incompleet, label mislukt |
| Opmerking | `.opm-tag` | `--opm-color` #d07030 | Klantopmerking |
| Herhaling | `.badge--recurring` | `--color-accent` | Markeert orders die uit een herhal-schedule voortkomen. Icon-only (24x24 vierkant, radius 6px), glyph `&#x21BB;`. Vrijwel altijd gecombineerd met `data-tooltip="..."` (zie sectie 17) voor frequentie + volgende-pickup-datum. |
| Vlag-icoon | `.c-flag` + modifier | varieert | Statusvlag in een smalle lijst-kolom (klantenlijst). Zelfde icon-only-familie als `.badge--recurring` (24x24, radius 6px). Modifiers: `--account-active` (groen), `--account-inactive` (grijs), `--override` (accent, glyph "≠"), `--head` (neutraal, voor de sorteerbare kop-icoontjes). Betekenis via `data-tooltip`. |

Geen outline-badges. Altijd volle kleur + witte tekst.

De `.badge--recurring` en `.c-flag` zijn een uitzondering op de "padding 2px 8px" regel: 24x24 vierkant met radius 6px, conform de "kleine vierkante indicatoren"-regel uit `DESIGN_SYSTEM.md` (radius-ladder). Pattern hergebruikt van `.opm-dot`.

**Actief-filter balk** (`.list-context-bar`, klantenlijst): bij een deep-link met een actief filter toont een balk boven de lijst een pill ("Afwijkers in &lt;groep&gt; (N)", `--radius-md`) met een ✕-knop (`.list-context-x`, `--radius-sm`) om te wissen. Definitie in `static/css/backoffice/customers-list.css`.

---

## 12. Toast meldingen

> **Let op**: De `.bo-toast` klassen zijn nog **niet geimplementeerd** in main.css.

| Property | Waarde |
|---|---|
| Padding | 12px 20px |
| Border-radius | 8px |
| Font | 500, 13px, `--font-ui` |
| Shadow | 0 4px 16px rgba(0,0,0,0.15) |
| Positie | Fixed bottom center |
| Auto-dismiss | 4 seconden |

| Variant | Class | Achtergrond |
|---|---|---|
| Success | `.bo-toast--success` | `--color-success` |
| Error | `.bo-toast--error` | `--color-error` |
| Info | `.bo-toast--info` | `--color-text-accent` |

---

## 13. Page header

Elke backoffice-pagina heeft dezelfde header:

```
[Paginatitel]                    [Primary actie]
[xx totaal/items]
```

| Element | Waarde |
|---|---|
| Titel | `--font-heading`, 22px, 700, `--color-text-accent` |
| Count | `--font-ui`, 12px, `--color-text-light` |
| Layout | flex, space-between, align-items center |
| Margin-bottom | 16px |

---

## 14. Card

> **Let op**: `.bo-card` en `.bo-divider` zijn nog **niet geimplementeerd** in main.css.

Container voor secties en content-blokken.

| Property | Waarde |
|---|---|
| Achtergrond | `--color-background-light` |
| Border | 1px `--color-border-light` |
| Border-radius | 12px |
| Padding | 20px |
| Shadow | 0 1px 3px rgba(58,50,38,0.04) |

Class: `.bo-card`

---

## 15. Divider

Horizontale scheidingslijn.

| Property | Waarde |
|---|---|
| Border-top | 1px `--color-border-light` |
| Margin | 16px 0 |

Class: `.bo-divider`

---

## 15b. Tabel sorteerindicator

Driehoekje achter kolomnaam in tabelheader. Geeft sorteervolgorde aan.

| Property | Waarde |
|---|---|
| Vorm | CSS driehoek (border-hack) |
| Grootte | 8px breed, 5px hoog |
| Kleur standaard | `currentColor` op 25% opacity |
| Kleur hover | 50% opacity |
| Kleur actief | `--color-accent` op 100% opacity |
| Richting omlaag (desc) | `border-top: 5px solid; border-left/right: 4px transparent` |
| Richting omhoog (asc) | `border-bottom: 5px solid; border-left/right: 4px transparent` |
| Margin-left | 4px |
| Vertical-align | middle |

```css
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
```

Elke sorteerbare kolom krijgt een `.sort-tri` span. Eerste klik = desc (driehoek omlaag), tweede klik = asc (driehoek omhoog). Actieve kolom is groen.

---

## 15c. Actiemenu (kebab)

Drie-puntjes menu voor rij-acties. Desktop: dropdown, mobile: action sheet.

**Trigger**: kebab knop (3 verticale puntjes), 28x28px, border-radius `--radius-md`

**Desktop dropdown** (`.action-menu`):

| Property | Waarde |
|---|---|
| Background | `--color-background-light` |
| Border | 1px `--color-border-light` |
| Border-radius | `--radius-lg` (12px) |
| Shadow | `0 8px 28px rgba(58,50,38,0.12)` |
| Padding | 6px (container), items staan los met 4px gap |
| Positie | `absolute`, `right: 8px`, `top: calc(100% + 4px)` |

**Menu-items** zijn knoppen met kader:

| Variant | Background | Border | Tekst | Hover |
|---|---|---|---|---|
| Primary (`.action-menu-primary`) | `--color-background-dark` | 1px `--color-accent` | `--color-accent`, 600 weight | Volle `--color-accent` bg, witte tekst |
| Standaard (`.action-menu-item`) | `--color-background-dark` | 1px `--color-border-light` | `--color-text`, 400 weight | Volle `--color-accent` bg, witte tekst |
| Danger (`.action-menu-item--danger`) | `--color-background-dark` | 1px `rgba(179,61,53,0.3)` | `--color-error` | Volle `--color-error` bg, witte tekst |

Alle items: border-radius `--radius-md`, padding 9px 14px, font 13px `--font-ui`.

**Mobile action sheet** (`.action-sheet`): zelfde stijl als dropdown maar dan als bottom-sheet. Titel in Georgia heading. Items zelfde bordered-button stijl. Sluiten-knop onderaan.

**Volgorde items**:
1. Primaire actie (contextafhankelijk per status)
2. Pakbon printen
3. Status wijzigen
4. Detail openen
5. Annuleren (danger, altijd laatste)

---

## 15d. Datepicker

Native `<input type="date">` met consistente styling. Geen custom kalender-widget in de backoffice (die is alleen voor de webshop checkout).

| Property | Waarde |
|---|---|
| Basis | Zelfde als `.bo-input` (sectie 6.1) |
| Type | `date` |
| Min-width | 160px |
| Font-variant-numeric | tabular-nums |
| Color scheme | `color-scheme: light` (voorkomt dark mode browser-overrides) |
| Placeholder | Niet mogelijk bij type="date", gebruik label |

```css
.bo-input[type="date"] {
  min-width: 160px;
  font-variant-numeric: tabular-nums;
  color-scheme: light;
}
```

**Datum-range** (bijv. productie-overzicht): twee `.bo-input[type="date"]` naast elkaar met "t/m" label ertussen.

```html
<div class="bo-date-range">
  <input type="date" class="bo-input" name="from">
  <span class="bo-date-sep">t/m</span>
  <input type="date" class="bo-input" name="to">
</div>
```

```css
.bo-date-range {
  display: flex;
  align-items: center;
  gap: 8px;
}
.bo-date-sep {
  font: 400 13px var(--font-ui);
  color: var(--color-text-light);
}
```

Class: `.bo-input[type="date"]`, `.bo-date-range`

---

## 15d-b. Datumfilter (toggle + slide-open range)

Connected button group met snelkeuzes en uitschuifbare datum-range. Eén blok dat groeit wanneer "Aangepast" actief is. Herbruikbaar op elke pagina die datumfiltering nodig heeft.

### Anatomie

```
Dicht:
+----------+---------+------------+------------+
| Vandaag  | Morgen  | Deze week  | Aangepast  |
+----------+---------+------------+------------+

Open (Aangepast actief):
+----------+---------+------------+============+========================+
| Vandaag  | Morgen  | Deze week  | Aangepast  | 22/02/2026 t/m 28/02.. |
+----------+---------+------------+============+========================+
```

### Container

| Property | Waarde |
|---|---|
| Display | inline-flex |
| Hoogte | 38px |
| Border | 1px `--color-border-light` |
| Border-radius | `--radius-md` (8px) |
| Background | `--color-background-light` |
| Overflow | hidden |

### Knoppen

| Property | Waarde |
|---|---|
| Padding | 0 18px |
| Border | geen, alleen border-right 1px `--color-border-light` |
| Font | 500 13px var(--font-ui) |
| Hover | bg `--color-background-dark` |
| Active state | bg `--color-accent`, color #fff, font-weight 600 |

### Range (uitschuifbaar)

| Property | Waarde |
|---|---|
| Display | flex, gap 6px, align-items center |
| Gesloten | max-width 0, opacity 0, padding 0 |
| Open | max-width 340px, opacity 1, padding 0 12px 0 8px |
| Transitie | 280ms cubic-bezier(0.25, 0.46, 0.45, 0.94) |
| Input hoogte | 26px (compact, past in de 38px balk) |
| Input font | 500 12px var(--font-ui) |
| Input bg | `--color-background` (licht ingebed effect) |
| Input border-radius | 4px |
| Input focus | border-color `--color-accent` |
| Separator | "t/m", 11px, `--color-text-light` |

```css
.date-filter {
  display: inline-flex;
  align-items: stretch;
  height: 38px;
  border-radius: var(--radius-md);
  border: 1px solid var(--color-border-light);
  background: var(--color-background-light);
  overflow: hidden;
}
.date-filter-btn {
  padding: 0 18px;
  border: none;
  border-right: 1px solid var(--color-border-light);
  background: transparent;
  font: 500 13px var(--font-ui);
  color: var(--color-text);
  cursor: pointer;
  transition: background 80ms, color 80ms;
  white-space: nowrap;
}
.date-filter-btn:hover { background: var(--color-background-dark) }
.date-filter-btn.is-active {
  background: var(--color-accent);
  color: #fff;
  font-weight: 600;
  border-right-color: var(--color-accent);
}
.date-filter-btn.is-active + .date-filter-btn { border-left: none }
.date-filter-range {
  display: flex;
  align-items: center;
  gap: 6px;
  max-width: 0;
  padding: 0;
  opacity: 0;
  overflow: hidden;
  transition: max-width 280ms cubic-bezier(0.25, 0.46, 0.45, 0.94),
              padding 280ms cubic-bezier(0.25, 0.46, 0.45, 0.94),
              opacity 200ms ease;
}
.date-filter-range.is-open {
  max-width: 340px;
  padding: 0 12px 0 8px;
  opacity: 1;
}
.date-filter-range input[type="date"] {
  height: 26px;
  padding: 0 4px;
  border: 1px solid var(--color-border-light);
  border-radius: 4px;
  background: var(--color-background);
  font: 500 12px var(--font-ui);
  color: var(--color-text);
  min-width: 120px;
  color-scheme: light;
  outline: none;
}
.date-filter-range input[type="date"]:focus {
  border-color: var(--color-accent);
}
.date-filter-sep {
  font: 400 11px var(--font-ui);
  color: var(--color-text-light);
}
```

### HTML voorbeeld

```html
<div class="date-filter">
  <button class="date-filter-btn is-active">Vandaag</button>
  <button class="date-filter-btn">Morgen</button>
  <button class="date-filter-btn">Deze week</button>
  <button class="date-filter-btn" data-custom>Aangepast</button>
  <div class="date-filter-range">
    <input type="date" value="2026-02-22">
    <span class="date-filter-sep">t/m</span>
    <input type="date" value="2026-02-28">
  </div>
</div>
```

### JS gedrag

```javascript
function setDateFilter(btn) {
  const group = btn.closest('.date-filter');
  group.querySelectorAll('.date-filter-btn').forEach(b => b.classList.remove('is-active'));
  btn.classList.add('is-active');
  const range = group.querySelector('.date-filter-range');
  if (btn.hasAttribute('data-custom')) {
    range.classList.add('is-open');
    range.querySelector('input').focus();
  } else {
    range.classList.remove('is-open');
  }
}
```

Class: `.date-filter`, `.date-filter-btn`, `.date-filter-range`, `.date-filter-sep`

---

## 15e. Stat tiles (dashboard)

KPI-blokken op het inbox/dashboard scherm. Color Block stijl: volle kleur achtergrond, wit getal, ghost-emoji.

### Anatomie

```
+-------------------------------+
|  LABEL                        |    <- 11px uppercase, wit 75% opacity
|  48                           |    <- 44px var(--font-heading), wit
|                         [emoji]    <- 80px, 13% opacity, rechtsonder
|  +3 vandaag        vs vorige  |    <- 11px trend + subtekst
+-------------------------------+
```

### Container

| Property | Waarde |
|---|---|
| Layout | Grid, 2 kolommen mobile, 4 kolommen desktop (breakpoint 640px) |
| Gap | 12px |

```css
.stat-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 12px;
}
@media (min-width: 640px) {
  .stat-grid { grid-template-columns: repeat(4, 1fr) }
}
```

### Tile

| Property | Waarde |
|---|---|
| Background | Gradient 135deg, lichtere variant -> donkerdere variant van tile-kleur |
| Border-radius | `--radius-lg` (12px) |
| Padding | 18px 20px 16px |
| Min-height | 118px |
| Color | #fff |
| Overflow | hidden |
| Position | relative |
| Cursor | pointer |
| Hover | translateY(-2px), shadow `0 8px 24px rgba(0,0,0,0.15)` |
| Active | translateY(0) scale(0.98), geen shadow |

```css
.cb-tile {
  background: var(--tile-color);
  border-radius: var(--radius-lg);
  padding: 18px 20px 16px;
  color: #fff;
  position: relative;
  overflow: hidden;
  min-height: 118px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  cursor: pointer;
  transition: transform 150ms, box-shadow 150ms;
}
.cb-tile:hover {
  transform: translateY(-2px);
  box-shadow: 0 8px 24px rgba(0,0,0,0.15);
}
.cb-tile:active {
  transform: translateY(0) scale(0.98);
  box-shadow: none;
}
```

### Ghost-emoji

Grote emoji rechtsonder als sfeerbeeld. Beweegt mee bij hover.

| Property | Waarde |
|---|---|
| Methode | `::after` met `content: attr(data-emoji)` |
| Positie | right -4px, bottom -10px |
| Font-size | 80px |
| Opacity | 0.13 |
| Hover | scale(1.08) rotate(-4deg), opacity 0.18 |

```css
.cb-tile::after {
  content: attr(data-emoji);
  position: absolute;
  right: -4px; bottom: -10px;
  font-size: 80px;
  opacity: 0.13;
  line-height: 1;
  pointer-events: none;
  transition: transform 300ms, opacity 300ms;
}
.cb-tile:hover::after {
  transform: scale(1.08) rotate(-4deg);
  opacity: 0.18;
}
```

### Onderdelen

| Onderdeel | Stijl |
|---|---|
| Label | font: 600 11px var(--font-ui), uppercase, letter-spacing 0.8px, wit 75% opacity |
| Waarde | font: 900 44px var(--font-heading), wit, line-height 1, z-index 1 |
| Trend | font: 600 11px var(--font-ui), wit 70% opacity, flex met gap 3px |
| Subtekst | font: 400 11px var(--font-ui), wit 50% opacity |
| Bottom | flex, space-between, margin-top 10px |

### Kleurvarianten

| Variant | Class | Gradient | Gebruik |
|---|---|---|---|
| Groen | `.cb-green` | #6a9a58 -> #4a7a3c | Nieuw, Omzet positief |
| Goud | `.cb-gold` | #d4aa50 -> #b08a2c | Inplannen |
| Rood | `.cb-red` | #c44d45 -> #a03028 | Mislukt |
| Blauw | `.cb-blue` | #5e8aa6 -> #406a86 | Omzet (standaard) |
| Oranje | `.cb-orange` | #e08040 -> #c06020 | Opmerkingen |
| Donker | `.cb-dark` | #4a4236 -> #2a2218 | Reserve |

```css
.cb-green  { background: linear-gradient(135deg, #6a9a58 0%, #4a7a3c 100%) }
.cb-gold   { background: linear-gradient(135deg, #d4aa50 0%, #b08a2c 100%) }
.cb-red    { background: linear-gradient(135deg, #c44d45 0%, #a03028 100%) }
.cb-blue   { background: linear-gradient(135deg, #5e8aa6 0%, #406a86 100%) }
.cb-orange { background: linear-gradient(135deg, #e08040 0%, #c06020 100%) }
.cb-dark   { background: linear-gradient(135deg, #4a4236 0%, #2a2218 100%) }
```

### Zero-state

Wanneer de waarde 0 is, valt de tile terug naar een neutrale cream-stijl. Geen urgentie, geen kleur.

| Property | Waarde |
|---|---|
| Background | `--color-background-dark` |
| Color | `--color-text` |
| Value color | `--color-text-light` |
| Ghost-emoji opacity | 0.06 |

```css
.cb-tile--zero {
  background: var(--color-background-dark);
  color: var(--color-text);
}
.cb-tile--zero .cb-value { color: var(--color-text-light) }
.cb-tile--zero .cb-label { color: var(--color-text-light); opacity: 1 }
.cb-tile--zero .cb-trend { color: var(--color-text-light); opacity: 0.6 }
.cb-tile--zero::after { opacity: 0.06 }
```

### Alert-dot

Pulserend wit bolletje voor tiles die directe actie vereisen (bijv. Nieuw > 5, of Mislukt > 0).

```css
.cb-alert-dot {
  width: 8px; height: 8px;
  border-radius: 50%;
  background: #fff;
  opacity: 0.8;
  animation: pulse 2s ease-in-out infinite;
}
@keyframes pulse {
  0%, 100% { opacity: 0.5; transform: scale(1) }
  50% { opacity: 1; transform: scale(1.3) }
}
```

### Standaard dashboard set

| Tile | Label | Emoji | Kleur | Alert-dot |
|---|---|---|---|---|
| Nieuw | Nieuw | &#128230; (pakket) | `.cb-green` | Ja, bij > 0 |
| Inplannen | Inplannen | &#128197; (kalender) | `.cb-gold` | Nee |
| Mislukt | Mislukt | &#128680; (alarm) | `.cb-red` | Ja, bij > 0 |
| Omzet | Omzet | &#129297; (geldgezicht) | `.cb-blue` | Nee |

### HTML voorbeeld

```html
<div class="stat-grid">
  <div class="cb-tile cb-green" data-emoji="&#128230;">
    <div>
      <div class="cb-label">Nieuw</div>
      <div class="cb-value">7</div>
    </div>
    <div class="cb-bottom">
      <div class="cb-trend">+3 vandaag</div>
      <div class="cb-alert-dot"></div>
    </div>
  </div>
</div>
```

### Font-thema

De `.cb-value` gebruikt `var(--font-heading)`. Per tenant-thema verandert het getal automatisch mee:
- Ambachtelijk: Caveat (52px, cursief)
- Klassiek: Fraunces (44px, serif)
- Modern: DM Sans (44px, bold)
- Speels: Poppins (44px, extra bold)

Class: `.stat-grid`, `.cb-tile`, `.cb-green/.cb-gold/.cb-red/.cb-blue/.cb-orange/.cb-dark`, `.cb-tile--zero`, `.cb-label`, `.cb-value`, `.cb-bottom`, `.cb-trend`, `.cb-sub`, `.cb-alert-dot`

---

## 15f. Modal / Bevestigingsdialoog

Voor destructieve acties (annuleren, verwijderen) en statuswijzigingen die bevestiging nodig hebben.

| Property | Waarde |
|---|---|
| Overlay | rgba(58,50,38,0.3) |
| Achtergrond | `--color-background-light` |
| Border-radius | `--radius-lg` (12px) |
| Shadow | `0 8px 28px rgba(58,50,38,0.15)` |
| Max-width | 420px |
| Padding | 24px |
| Z-index | 500 |

### Anatomie

```
+----------------------------------+
|  Bestelling annuleren?      [X]  |    <- 18px Georgia bold
|                                  |
|  Weet je zeker dat je #1048      |    <- 14px body tekst
|  wilt annuleren? Dit kan niet    |
|  ongedaan gemaakt worden.        |
|                                  |
|         [Behouden]  [Annuleren]  |    <- secondary + danger button
+----------------------------------+
```

| Onderdeel | Stijl |
|---|---|
| Titel | font: 700 18px var(--font-heading), `--color-text-accent` |
| Body | font: 400 14px var(--font-body), `--color-text`, margin-top 8px |
| Knoppen | rechts uitgelijnd, gap 8px, margin-top 20px |
| Primaire actie | `.bo-btn-danger` of `.bo-btn-primary` (afhankelijk van context) |
| Secundaire actie | `.bo-btn-secondary` |

Focus trap: tab houdt focus binnen de dialoog. Escape sluit. Eerste focus op secundaire (veilige) knop.

Class: `.bo-modal-overlay`, `.bo-modal`, `.bo-modal-title`, `.bo-modal-body`, `.bo-modal-actions`

Herbruikbaar voorbeeld: de limieten-modal
(`templates/backoffice/includes/_limits_modal.html` +
`static/js/backoffice/limits-modal.js`, Alpine.store `limitsModal`) - een
gedeeld modal-component dat elke pagina kan includen en elk ander component kan
openen via `$store.limitsModal.show(...)`. De partial laadt zijn eigen CSS
(bo-modal.css + limits-modal.css); include 'm BUITEN containers met een
transform (position: fixed breekt daarbinnen).

---

## 15g. Sidebar navigatie

Stand 29 nov 2026 (PLAN_BACKOFFICE_OPRUIMEN); de code is de bron, deze sectie beschrijft hem.

- **Inhoud** komt uit één lijst: `core/navigatie.py` (`KNOP`, `ZIJBALK`, `VOET`), gerenderd door
  `templates/components/sidebar_nav.html`. Nooit links met de hand in `base.html` zetten.
- **Indeling**: knop "+ Nieuwe bestelling" bovenaan; groepen Vandaag, Assortiment, Klanten & geld;
  voet met Webshop openen, Kassa openen (nieuw tabblad), Instellingen; dan Support en je naam.
  Moet zonder scrollen passen op 768px schermhoogte.
- **Breedte** `--layout-sidebar-width` (240px), achtergrond `--color-background-light`.
- **Item** `.sidebar-link`: 13px `--font-ui`, `--color-text-light`, padding 6px 16px, border-left 3px
  transparant. Actief `.sidebar-link.active` + `aria-current="page"`: achtergrond
  `--color-accent-light`, kleur `--color-accent`, 600, border-left `--color-accent`. Hooguit één
  actief item per pagina.
- **Groeplabel** `.sidebar-section-label` (uppercase, klein); de `aria-label` van de `<nav>` is
  gelijk aan het label. Badge: `.sidebar-badge`.

## 15h. Tabbalk, periodeknop, actiemenu, paginakop

- **Tabbalk** (wisselen tussen lijsten of subpagina's): `.tab-bar` > `.tab-bar-tabs` > `.tab`, actief
  `.tab.is-active` (nooit `.active`), aantal in `.tab-count`. Enige bron:
  `static/css/components/_tabs.css`. Subpagina's van een onderdeel: `{% subnav "<onderdeel>" %}`
  (`core/navigatie.py` `SUBNAV`) direct onder de paginakop; acties blijven knoppen in de kop.
- **Periodeknop**: `.date-filter` > `.date-filter-btn` (`.is-active`), 38px hoog, 500 13px
  `--font-ui`, actief `--color-button`. Enige bron: `static/css/components/_segment.css`.
- **Actiemenu** ("..."): `.kebab-btn` + `.action-menu` (`main.css`); andere menu's krijgen hetzelfde
  uiterlijk via `static/css/components/_action_menu.css`. Gevaarlijke actie onderaan, rood.
- **Paginakop**: `.page-header` met `.page-title` links en acties (`bo-btn`) rechts in
  `.page-header-actions`. Kruimelpad (`.breadcrumbs`, scheiding `›`) alleen op dieper liggende
  pagina's, nooit op een hoofdpagina.
- **Zoekbalk** bovenin: `templates/components/zoekbalk.html` in `.top-bar`.

---

## 15h. Lege state

Getoond wanneer een lijst geen resultaten heeft. Twee varianten: weetjes-rotatie (primair) en fallback.

### Weetjes-rotatie (primair)

Laadt een willekeurig weetje uit `weetjes.json`. Sequentieel doorlopen (niet random), pas herhalen na alle items.

```
        [emoji uit weetje]

        Wist je dat...

  De oudste bekende koekjesrecept komt uit
  Perzie, 7e eeuw. Suiker was net ontdekt en
  bakkers experimenteerden er als eersten mee.

          Lees meer >
```

**Bron**: `weetjes.json` - array van `{emoji, tekst, bron_url}`
**Tracking**: `localStorage` met `last_weetje_index` per tenant
**Sequentieel**: alle items doorlopen voordat je opnieuw begint

### Fallback (als weetjes niet laden)

```
          [koffie-emoji]

    Ben je wakker, Bakker?

  Alle bestellingen zijn verwerkt.
      Tijd voor een kop koffie!
```

### Styling

| Property | Waarde |
|---|---|
| Text-align | center |
| Padding | 48px 24px |
| Background | `--color-background-light` |
| Border | 1px `--color-border-light` |
| Border-radius | `--radius-lg` (12px) |
| Emoji | 48px, line-height 1, margin-bottom 16px |
| Titel | font: 600 16px var(--font-ui), `--color-text` |
| Beschrijving | font: 400 14px var(--font-ui), `--color-text-light`, max-width 320px, margin auto |
| Link | font: 500 13px var(--font-ui), `--color-accent`, geen underline, hover underline |

```css
.empty-state {
  text-align: center;
  padding: 48px 24px;
  background: var(--color-background-light);
  border: 1px solid var(--color-border-light);
  border-radius: var(--radius-lg);
}
.empty-state-emoji {
  font-size: 48px;
  line-height: 1;
  margin-bottom: 16px;
}
.empty-state-title {
  font: 600 16px var(--font-ui);
  color: var(--color-text);
  margin-bottom: 8px;
}
.empty-state-desc {
  font: 400 14px var(--font-ui);
  color: var(--color-text-light);
  max-width: 320px;
  margin: 0 auto 20px;
}
.empty-state-link {
  font: 500 13px var(--font-ui);
  color: var(--color-accent);
  text-decoration: none;
}
.empty-state-link:hover { text-decoration: underline }
```

Class: `.empty-state`, `.empty-state-emoji`, `.empty-state-title`, `.empty-state-desc`, `.empty-state-link`

---

## 15i. Thumbnail in tabel

Klein productbeeld in tabelrij (productenlijst).

| Property | Waarde |
|---|---|
| Grootte | 32x32px |
| Border-radius | `--radius-sm` (4px) |
| Border | 1px `--color-border-light` |
| Object-fit | cover |
| Fallback (geen foto) | `--color-background-dark` achtergrond, eerste letter productnaam in `--color-text-light` |

```css
.bo-thumb {
  width: 32px;
  height: 32px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--color-border-light);
  object-fit: cover;
  flex-shrink: 0;
}
.bo-thumb-fallback {
  width: 32px;
  height: 32px;
  border-radius: var(--radius-sm);
  background: var(--color-background-dark);
  display: flex;
  align-items: center;
  justify-content: center;
  font: 600 13px var(--font-ui);
  color: var(--color-text-light);
  flex-shrink: 0;
}
```

Class: `.bo-thumb`, `.bo-thumb-fallback`

---

## 15j. Opmerking-kaart

Visueel opvallende kaart voor klant-opmerkingen. Gebruikt in QuickView en order-detail.

| Property | Waarde |
|---|---|
| Achtergrond | rgba(208,112,48,0.06) |
| Border | 1px solid rgba(208,112,48,0.25) |
| Border-left | 3px solid `--opm-color` (#d07030) |
| Border-radius | `--radius-md` (8px) |
| Header bg | rgba(208,112,48,0.10) |
| Header font | 600 11px var(--font-ui), uppercase |
| Body font | 500 13px var(--font-body) |
| Padding | header 8px 12px, body 10px 12px |

Class: `.bo-remark-card`, `.bo-remark-header`, `.bo-remark-body`

---

## 15k. Productregel

Herbruikbare rij voor productlijsten in QuickView, pakbon-preview, en order-detail.

| Property | Waarde |
|---|---|
| Layout | flex, space-between |
| Padding | 8px 12px |
| Border-bottom | 1px `--color-border-light` (niet op laatste) |
| Quantity | font: 600 13px var(--font-ui), `--color-text-light`, min-width 32px |
| Naam | font: 400 13px var(--font-ui), `--color-text`, flex 1 |
| Prijs | font: 500 13px var(--font-ui), `--color-text`, text-align right, tabular-nums |
| Totaalrij | font-weight 700, `--color-text-accent`, achtergrond `--color-background-dark`, border-top 1px solid `--color-border` |

```css
.bo-product-row {
  display: flex;
  align-items: center;
  padding: 8px 12px;
  border-bottom: 1px solid var(--color-border-light);
}
.bo-product-row:last-child { border-bottom: none }
.bo-product-qty {
  font: 600 13px var(--font-ui);
  color: var(--color-text-light);
  min-width: 32px;
}
.bo-product-name {
  flex: 1;
  font: 400 13px var(--font-ui);
  color: var(--color-text);
}
.bo-product-price {
  font: 500 13px var(--font-ui);
  color: var(--color-text);
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.bo-product-total {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 12px;
  background: var(--color-background-dark);
  font: 700 14px var(--font-ui);
  color: var(--color-text-accent);
  border-top: 1px solid var(--color-border);
}
```

Class: `.bo-product-row`, `.bo-product-qty`, `.bo-product-name`, `.bo-product-price`, `.bo-product-total`

---

## 15l. Expandable Row Detail

Uitklapbare detail-rij onder een tabelrij. Gebruikt voor extra informatie (bijv. receptingredienten) zonder de tabel te verlaten.

### Trigger

Klikbaar element in de tabelrij (bijv. recipe-dot), `cursor: pointer`.

### Anatomie

```
| Product      | ... kolommen ... | [●] |    <- klik op dot
|-------------------------------------------|
|   Detail content (colspan hele tabel)     |    <- x-show="isExpanded(id)"
|   - Geneste div met padding              |
|   - Achtergrond --color-background-dark          |
|-------------------------------------------|
```

### Alpine state

Object als set, geen array. Toggle en check methodes:

```javascript
expandedItems: {},
toggleExpand(id) { this.expandedItems[id] = !this.expandedItems[id]; },
isExpanded(id) { return !!this.expandedItems[id]; },
```

### HTML voorbeeld (productie recept-detail)

```html
<!-- Trigger in tabelrij -->
<span class="recipe-dot"
      :class="{ 'recipe-dot-active': isExpanded(productId) }"
      @click.stop="toggleExpand(productId)"
      style="cursor: pointer"
      title="Klik voor ingredienten"></span>

<!-- Detail-rij direct na product-rij -->
<tr class="expandable-detail" x-show="isExpanded(productId)" x-cloak>
    <td colspan="26" style="padding: 0; border-top: none;">
        <div class="expandable-detail-content">
            <div>Recept: Desembrood (10x)</div>
            <div>Tarwebloem — 3,0 kg</div>
            <div>Water — 1,9 kg</div>
        </div>
    </td>
</tr>
```

### CSS

```css
.expandable-detail td {
    padding: 0;
    border-top: none;
}
.expandable-detail-content {
    padding: 12px 16px;
    background: var(--color-background-dark);
}
```

### Actieve trigger styling

```css
.recipe-dot-active {
    background: var(--color-accent);
    box-shadow: 0 0 0 2px rgba(90,138,74,0.3);
}
```

Class: `.expandable-detail`, `.expandable-detail-content`, `.recipe-dot-active`

---

## 15m. Sleep-paneel + drag-herorden

Slide-over (desktop) / bottom-drawer (mobiel) om items op volgorde te slepen. Eerste gebruik: producten sorteren per categorie (feature #18). De drag werkt op muis EN touch via één gedeelde helper.

### Paneel

| Property | Waarde |
|---|---|
| Overlay | `.sort-overlay`, fixed inset 0, `rgba(0,0,0,0.3)`, `.is-open` -> opacity 1 |
| Paneel mobiel | `.sort-panel`, bottom-drawer, `translateY(100%)` -> `.is-open` 0, height 80vh |
| Paneel desktop | `@media (min-width:768px)`: rechter slide-over, 380px breed, `translateX(102%)` -> 0 |
| Patroon | hergebruik van `_quickview-panel.css` (zie QuickView) |
| Kop | `.sort-head`: titel (`--font-heading`, 18px) + categorie-sublabel (`--color-accent`) + sluit-X |
| Rij | `.sort-row`: grip + thumbnail + naam (flex 1) + prijs (tabular-nums) |
| Trigger | compacte accent-knop "Sorteer" op de rij (`.cat-sort-btn`) |

### Drag-mechaniek (gedeeld, herbruikbaar)

`static/js/products-list/pointer-drag.js` -> `createPointerDrag({ list, handleSelector, rowSelector, keyAttr, onStart, onMove, onEnd })`:

- **Pointer-events** (`pointerdown/move/up`), één code-pad voor muis + touch. NOOIT native HTML5-drag (werkt niet op iOS-touch).
- **"Rijen maken ruimte"**: de opgepakte rij dimt als gestippeld gat (`.is-dragging`, via reactieve class zodat het re-renders overleeft) en schuift mee; een floating clone (`.sort-clone`) volgt de cursor. Hooguit één herordening per `requestAnimationFrame` (rustig, geen geflikker).
- De helper verplaatst zelf GEEN DOM-rijen: hij meldt `onMove(from, to)`, de caller muteert zijn reactieve lijst (Alpine x-for rendert). Zo ontstaat er geen reconciliatie-conflict.
- **`touch-action: none`** op het sleephandvat is verplicht (anders scrollt de pagina i.p.v. slepen).
- Strip framework-directives van de kloon (anders maakt Alpine's MutationObserver de gekopieerde inhoud leeg).

Classes: `.sort-overlay`, `.sort-panel`, `.sort-head`, `.sort-list`, `.sort-row`, `.sort-grip`, `.sort-thumb`, `.sort-clone`, `.is-dragging`. Sleephandvat altijd `touch-action: none`.

---

## 16. Foto-uploader met draaiknoppen

Een uniform patroon voor foto-uploads in de backoffice (productfotos, branding-uitstraling, locatie-fotos, pakbon-logo): preview, primary upload-knop, verwijder-knop, en twee draaiknoppen (linksom/rechtsom) waarmee de bakker een scheve foto rechtzet voor opslaan.

### Twee families

- **Familie A** - product-formulier. Alpine-mixin (`static/js/products-form/image.js`), de gedraaide blob gaat bij opslaan via DRF PATCH mee. Template: `templates/backoffice/products/form/_image_card.html`. Draaiknoppen in `.pf-preview-actions` rechts van de preview.
- **Familie B** - settings-tabs (uitstraling, teksten, locaties, pakbon). Classic Alpine-component `imageUploadField` (`static/js/image-upload-field.js`); de gedraaide bytes worden via DataTransfer terug in de klassieke file-input gezet, zodat het bestaande form de gedraaide bytes post zonder view-wijziging. Gedeelde partial: `templates/components/_image_upload_field.html`. Draaiknoppen in een `.rotate-bar` onder de preview.

### Knop-tokens

Draaiknop: `.bo-btn-icon` (44x44, radius 8px, accent-hover), gegroepeerd in `.rotate-group` (familie A) of `.rotate-bar` (familie B). Tap-target conform sectie 5. CSS: `static/css/components/_buttons.css`, `static/css/components/_forms.css`.

### Preview-conventie (CSP-veilig)

De preview-URL is altijd een `data:`-URL via de gedeelde helper `blobToDataUrl` uit `static/js/image-rotate.js` (FileReader.readAsDataURL onder de motorkap). Het CSP `img-src` op deploy staat geen `blob:` toe en weigert dus `URL.createObjectURL`-URLs, ook voor een offscreen `new Image()` die alleen voor canvas wordt gebruikt. Gebruik in nieuwe foto-uploaders nooit `URL.createObjectURL` voor weergave; altijd `data:`. Zie `docs/features/foto-rotatie.md` en de Security conventies in `CLAUDE.md`.

### Wanneer wel/niet

**Wel:** elke foto-upload waar de bakker een scheve foto wil kunnen rechtzetten. Standaard "aan" tenzij er een reden is om uit te zetten.

**Niet:** het hoofdlogo (genereert automatisch favicon en apple-touch-icon, daar laten we de orientatie met rust; niveau 0 zet de logo-pixels wel server-side recht). Geen vrij croppen of vrije-hoek rotatie - bewust buiten scope (precies waar Cropper.js eerder stukliep).

---

## 17. Tooltip

Snelle, leesbare card-tooltip via een data-attribuut. Vervangt browser-native `title="..."` (die ~600ms hover-delay heeft) door een CSS-tooltip die in ~80ms verschijnt en tenant-aware gestyld is.

### Gebruik

```html
<span data-tooltip="Wekelijks - volgende 22-05-2026">&#x21BB;</span>
```

Werkt op elk element. Het host-element krijgt automatisch `position: relative`; de tooltip-bubble + pijltje verschijnen boven het element bij hover of focus.

### Geleverd

| Bron | Wat |
|---|---|
| `static/css/components/tooltip.css` | De helper-CSS, los bestand zodat `main.css` niet groeit |
| `templates/base.html` | `<link>` direct na `main.css`, dus globaal beschikbaar in alle backoffice-pagina's |

### Anatomie

| Element | Property | Waarde |
|---|---|---|
| Tooltip bubble | Background | `--color-surface` (#ffffff fallback) |
| Tooltip bubble | Tekst | `--color-text`, 500, 12px |
| Tooltip bubble | Border | 1px solid `--color-border` |
| Tooltip bubble | Radius | 6px |
| Tooltip bubble | Padding | 6px 10px |
| Tooltip bubble | Shadow | 0 4px 12px rgba(0,0,0,0.08) |
| Pijltje | Grootte | 8x8, geroteerd 45deg |
| Pijltje | Border | rechts + onder 1px `--color-border` |
| Transitie | Delay | 80ms |
| Transitie | Duur | 120ms ease |
| Host cursor | | `default` (geen browser-vraagteken) |

### Wanneer wel/niet

**Wel:** korte info-strings (1-2 zinnen), bv. badge-tooltip, icon-tooltip, helper-tip naast een label. Inhoud is tekst, geen HTML.

**Niet:** voor lange uitleg → gebruik een aparte hint-tekst onder het veld (sectie 7). Voor klikbare popovers met buttons → custom Alpine-component, geen `data-tooltip`.

**Veiligheid:** tekst gaat via `attr(data-tooltip)`, browser escaped automatisch. Geen XSS-risico, maar plaats geen HTML-tags in de waarde (worden letterlijk gerenderd).

---

## 18. Niet doen

| Wat | Waarom niet |
|---|---|
| Pill-shapes (50px radius) | Niet in de backoffice, max 12px |
| Monospace font voor bedragen | Gewoon body font met tabular-nums |
| Twee primary knoppen op een scherm | Verwarrend, altijd 1 hoofdactie |
| Outline badges | Altijd volle kleur + wit |
| Gradient knoppen | Flat kleuren |
| Uppercase op knoppen | Normaal geschreven |
| Native checkboxes/radios | Custom styled |
| Meer dan 3 kleuren op een scherm | Accent + 1-2 statuskleuren max |

---

## 19. Checklist nieuw scherm

Bij het bouwen van een nieuw backoffice-scherm:

- [ ] Page header met titel + optioneel primary button
- [ ] Alle knoppen conform sectie 5
- [ ] Alle inputs conform sectie 6 (44px, 8px radius, accent focus)
- [ ] Labels conform sectie 7 (13px, 500)
- [ ] Foutmeldingen menselijk en in het Nederlands
- [ ] Touch targets >= 44px
- [ ] Spacing op 4px grid
- [ ] Border-radius conform sectie 4 (alleen 4/8/12)
- [ ] Geen monospace font
- [ ] Kleuren alleen uit sectie 1
