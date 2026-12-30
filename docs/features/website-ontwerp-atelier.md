# Websiteontwerp Atelier

## Wat het doet

Een homepage die de zaak vertelt in plaats van een webshop met een kop erboven. Van boven naar
beneden: een grote foto met één woord eroverheen ("Desem") die bij scrollen krimpt, een stelling
die woord voor woord oplicht, de kaart met een vaste vierkante foto per regel, een citaat, een
donkere tijdlijn die horizontaal schuift ("Zo gaat een week"), en een bestelvak met een echte
aftelklok tot de bestelling sluit. Kop en voet blijven die van het website-thema.

Eerste gebruiker: een demo op de klantenlaag (PLAN_DEMO_MAKERS, stap 1). Mockup:
`docs/mockups/demo_makers/DEMO_BAKKERIJ.html`.

## Aanzetten

Twee voorwaarden, allebei nodig:

- `Tenant.website_theme_enabled = True` (het website-thema).
- `BrandKit.website_ontwerp = "atelier"` (standaard `klassiek`; dan verandert er niets).

Er is nog geen scherm in de backoffice: het veld wordt gezet door een vulscript of in de shell.
De keuze voor alle klanten hoort bij `docs/plans/PLAN_WEBSITE_ONTWERPEN.md`.

## Teksten (`BrandKit.ontwerp_teksten`)

Een JSON-object; elke sleutel is optioneel. Een woord tussen sterretjes krijgt de accentkleur
(`"We bakken *langzaam*"`). Er gaat geen HTML door: alles wordt ge-escaped.

| Sleutel | Waar | Zonder waarde |
|---|---|---|
| `woord` | het grote woord over de foto | de bakkerijnaam |
| `hoeken` | twee korte regels linksboven en rechtsboven | weg |
| `intro` | zin linksonder op de foto | de slogan |
| `lamp` | regel met het pulserende lampje rechtsonder | weg |
| `stelling` | de stelling die oplicht | de over-ons-tekst; leeg = blok weg |
| `kaart_titel` | kop boven de kaart | `De *kaart*` |
| `citaat`, `citaat_naam` | groot citaat | blok weg |
| `nacht_titel`, `nacht_noot` | kop van de tijdlijn | leeg |
| `momenten` | lijst van `{tijd, kop, tekst, data: [..], foto: "<productnaam>"}` | blok weg |
| `bestel_titel` | kop van het bestelvak | `Bestel *vooruit*` |

Een lijst-sleutel met een ander type telt als leeg. Een moment zonder `kop` valt weg; hooguit zes momenten en drie data-labels per moment. `foto` is
de naam van een product op de kaart; de foto van dat product komt erbij.

## Waar de inhoud vandaan komt

Alleen uit de website-stekkerdoos: `site_gegevens(tenant, taal)` in `shop/services/site.py`
(docs/features/website-stekkerdoos.md). De view zet die als `site` in de context; het sjabloon
leest niets anders. Accenten en sterren komen uit de filters in `shop/templatetags/site_tags.py`.
De bouwstenen hieronder staan in `shop/services/atelier.py`. De teksten `nacht_titel` en
`nacht_noot` heten in de stekkerdoos `tijdlijn_titel` en `tijdlijn_noot`; de oude namen werken.

- **Kaart** (`kaartregels`): dezelfde zichtbaarheidsregel als de rest van de homepage
  (`winkel_producten`), alleen producten met een foto, hooguit twaalf. Wat de bakker uitlicht
  (`is_featured`) gaat voor: dat is de selectie van deze week. Zonder uitgelichte producten het
  assortiment op naam. Een naam als "Frans grijs – Pain de campagne" wordt kop plus onderregel.
  De soortknoppen filteren op de eerste categorie van elk product. In de taal van de bezoeker
  krijgen de beschrijvingen dezelfde vertaling als de uitgelichte producten (`toon_vertaald`);
  categorienamen blijven zoals ze zijn.
- **Aftelklok** (`volgende_bakdag`): eerstvolgende afhaaldag uit precies de datums die een gast
  in de webshop ziet. Dezelfde helper als de checkout bij "alle locaties"
  (`api/views/webshop_dates.py::_pickup_dates_and_blocked`: unie van open dagen,
  beschikbaarheidsperiodes, extra open dagen, sluit- en volle dagen), met de besteltijd van de
  standaard-prijscategorie zoals voor een gast. De klok loopt tot de besteltijd op de laatste dag
  dat die afhaaldag nog kan; zonder besteltijd tot middernacht. Geen afhaaldag binnen twee weken:
  klok weg.
- **Recensies**: "Wat klanten zeggen" met de Google-score op één regel en drie recensies naast
  elkaar, zonder datum. Atelier vraagt Google de meest relevante recensies (`atelier_recensies`,
  `docs/features/google-reviews.md` "Sortering"): de nieuwste zijn vaak alleen sterren, en zonder
  datum telt de tekst. Met tekst eerst.
  Zijn er meer dan drie, dan schuift het script er elke acht seconden één door, in de volgorde van
  Google; zonder script of met reduced motion staan ze allemaal. Op de kaart staan per brood de
  sterren uit de eigen reviewmail (`ProductRating`, `sterren_per_product`, één query, vanaf drie
  stemmen zoals de productpagina). De feedbacktekst uit de reviewmail komt nooit op de pagina: die
  schreef de klant aan de bakker. Geen Google-recensies: blok weg.
- **Bestelvak**: de afhaallocaties met hun openingstijden (of adres).

## Beweging

`static/js/webshop/atelier.js`, zonder bibliotheek of CDN: krimpende held, stelling die oplicht,
tijdlijn die bij verticaal scrollen horizontaal schuift, aftelklok, soortknoppen. Zonder script
staat alles leesbaar onder elkaar; bij `prefers-reduced-motion` beweegt niets en werken alleen
de klok en de knoppen. Opmaak in `static/css/webshop/atelier.css`, alleen binnen `body.atelier`,
met de themakleuren van de bakkerij (`/branding/thema.css`). Letters: Instrument Serif, Inter en
JetBrains Mono via Google Fonts, net als de lettertypes van de huisstijl.

## Tests

`shop/tests_atelier.py`: accentdelen en woordgroepen, aftelklok op een vaste woensdag
(`FrozenTimeMixin`), kaart alleen met foto en alleen van deze bakkerij, template alleen met
thema en atelier, en escaping van de teksten.

Render-check 26 nov 2026 met demo-inhoud op een lokale devserver (Playwright Chromium,
1440 en 390 px).
