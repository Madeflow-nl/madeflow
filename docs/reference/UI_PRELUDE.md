# UI-PRELUDE

Het destillaat dat je bij ELK UI-klusje laadt. Geen gekopieerde CSS (dat is juist
het drift-probleem) - alleen regels, paden en de levende styleguide per gezicht.

**De kernregel boven alle kernregels: werk wordt langs de kaart van zijn gezicht
gelegd.** Backoffice, webshop en kassa zijn drie aparte gezichten met een eigen
look; pak het gezicht waar je werk landt en leg het naast die styleguide.

| Gezicht | Levende styleguide (superuser) |
|---|---|
| Backoffice | `/styleguide/backoffice/` |
| Webshop | `/styleguide/webshop/` |
| Kassa | `/styleguide/kassa/` |

## Gedeelde discipline (alle drie)

- **Alleen tokens, nooit losse hexcodes.** Elke kleur/radius/afstand komt uit de
  tenant-tokens (`--color-*`, `--radius-*`). Hardcoded hex = fout (behalve de
  bewust-vaste status-/gesloten-kleuren die DESIGN_SYSTEM benoemt).
- **Radius-ladder: 4 / 6 / 8 / 10 / pill-20.** Geen tussenwaarden.
- **Grep-first.** Voor je een class in een template zet: grep dat hij in de
  geladen CSS van dat gezicht bestaat. Verzin geen class; hergebruik bestaat.
- **Geen globale CSS overschrijven om een lokaal probleem te fixen.** Eigen
  pagina-prefix (zoals `.pf-*`), niet `main.css` aanraken.
- **Inline `style="..."` vermijden;** een herhaald patroon wordt een class.

## Backoffice (het kantoor: rustig, compact, desktop + telefoon)

- CSS: component-CSS uit `base.html` (`_buttons`, `_badges`, `_forms`,
  `_toggle`, `_quickview-product` voor `.qvp-toggle`/`.pf-allergen-pill`) +
  `static/css/backoffice/products-form.css` (`.pf-*`).
- Kaart per onderwerp (eigen template-partial), geen alles-in-een-formulieren.
- Eigen pagina-CSS met prefix; nooit globale styling overschrijven.
- Eén toggle-soort (`.qvp-toggle`); meerkeuze = pills met één geselecteerde staat.
- Sticky actiebalk onderaan, foutoverzicht bovenaan dat naar het veld wijst.
- Uitklappen in plaats van popups (bewerken op de plek zelf).

## Webshop (de winkel: mobiel-eerst, klant op de telefoon)

- CSS: `static/webshop/css/style.css` + `components/_detail-panel.css` +
  `pages/_checkout.css`. Draait op klanttelefoons: **target Safari 14 / iOS 14**,
  nieuwe Web-API's alleen met feature-detection + fallback.
- Mobiel eerst: 2 kolommen producten op een telefoonscherm.
- Grote foto's en grote namen; de producten zijn de helden, niet de interface.
- Sticky balken: header boven, betalen onder, mandje schuift als lade omhoog.
- Knoppen in hoofdletters met letter-spacing; ze liften bij aanraken.
- Kleuren/letters uit de huisstijl, nooit hardcoded (alleen "gesloten" = vast rood).

## Kassa (de toonbank: snelheid en dikke vingers op een tablet)

- CSS: `static/css/backoffice/pos.css` + `static/css/kassa/cluster_b.css` +
  `kassa/templates/kassa/_shell_styles.html` (gedeeld met de live kassa-shell;
  één bron, niet kopieren).
- Alles minstens 44px aanraakbaar; betalen krijgt extra ruimte (56px).
- Veel producten op één scherm: kleine tegels, grote raakvlakken.
- Status lees je aan de kleur van de linkerrand (groen/goud/rood), niet aan tekst.
- Bedragen altijd dik en uitgelijnd; de toonbank klopt in één oogopslag.
- Twee niveaus navigatie: tabs boven, subtabs eronder, zelfde blokjes-patroon.

## Niet doen

- Geen nieuwe component-CSS verzinnen als er een bestaande class is (grep-first).
- Geen webshop/kassa-stylesheet in een backoffice-pagina laden (globale reset
  sloopt de chrome) - de styleguide-faces staan daarom standalone.
- Geen UI "klaar" melden zonder render-check + smaak-akkoord van de eigenaar.

## Dikke naslag (blijft naslag, hier niet dupliceren)

- `docs/reference/DESIGN_SYSTEM.md` - tokens, principes, sectie 20.2 UI-anker.
- `docs/reference/BACKOFFICE_UI_KIT.md` - componenten.
- `docs/reference/mf-ui-kit.html` - browser-runnable kit.
- `docs/reference/BACKOFFICE_TABLE_SPEC.md` - tabellen/lijsten.
