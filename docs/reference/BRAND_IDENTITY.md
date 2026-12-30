# MadeFlow merkidentiteit

De eigen merkidentiteit van het MadeFlow-platform (de marketing-site, het MadeFlow-logo, favicon en de platform-mails). **Dit is los van het per-tenant K5-kleursysteem** in `DESIGN_SYSTEM.md`: dat gaat over de huisstijl die elke bakkerij voor haar eigen webshop/backoffice instelt. Dit document gaat over het merk MadeFlow zelf.

**Laatst bijgewerkt**: 8 september 2026. Volledige huisstijl van Jeroen van Eerden doorgevoerd (nieuw logo, nieuw palet), plus de letterrichtlijn die er niet bij zat. De vorige identiteit (serif-woordmerk met flourish, amber/bruin palet) is daarmee vervallen.

## Bron van waarheid

| Wat | Waar |
|---|---|
| Kleurtokens voor het web | `static/landing/css/brand.css` (`--mf-*`) |
| Kleuren voor mail (geen CSS-variabelen mogelijk) | `MADEFLOW_TOKENS` in `notifications/context/_brand.py` |
| Bronbestanden (ai/eps/pdf/svg/png, print + web) | `madeflow-marketing/assets/bron/huisstijl-2026-09/` |
| Web-afgeleiden opnieuw maken | `madeflow-marketing/merkbestanden.py --installeer` |
| Kleurkaart zoals geleverd | `huisstijl-2026-09/kleurgebruik/MadeFlow-brand-colors.pdf` |

De hex-waarden staan op twee plekken (web-CSS en mail-Python) omdat mail geen custom properties kent. Wijzig je er een, wijzig dan beide.

## Palet

Negen kleuren, zoals geleverd. De contrastwaarde is gemeten tegen Spring Wood (de papierkleur), volgens WCAG 2.1.

| Naam | Hex | PANTONE | Op papier | Rol |
|---|---|---|---|---|
| Black | `#000000` | Black 6 C | 19.0 : 1 | zelden; echt zwart |
| White | `#FFFFFF` | n.v.t. | 1.1 : 1 | vlak, tekst op donker |
| Lunar Green | `#444C42` | 4224 C | 8.0 : 1 | bodytekst |
| Siam | `#5D6558` | 4193 C | 5.5 : 1 | secundaire tekst, woordmerk |
| Spring Wood | `#F6F3EC` | 9043 C | n.v.t. | papier, de achtergrond van alles |
| Rum | `#786684` | 667 C | 4.7 : 1 | accent (paars) |
| Paarl | `#B8683D` | 7566 C | 3.7 : 1 | accent (terracotta), **vlak** |
| Amulet | `#89A47F` | 4206 C | 2.5 : 1 | het merkteken, **vlak** |
| Marigold | `#C89A3D` | 7407 C | 2.3 : 1 | warm accent, **vlak** |

### Afgeleiden

Een scherm heeft meer nuances nodig dan negen kleuren. Deze staan niet in de PDF; het zijn verdiepingen of verzachtingen van een paletkleur, geen nieuwe kleuren.

| Token | Hex | Op papier | Waarvoor |
|---|---|---|---|
| `--mf-ink` | `#2E332C` | 11.7 : 1 | koppen, donkere vlakken, tekst op Amulet/Marigold |
| `--mf-siam-light` | `#697065` | 4.6 : 1 | meta-tekst |
| `--mf-paarl-deep` | `#A25A33` | 4.7 : 1 | Paarl waar het tekst moet zijn (links) |
| `--mf-amulet-deep` | `#526D48` | 5.2 : 1 | Amulet waar het tekst moet zijn, knoppen |
| `--mf-marigold-light` | `#E3C589` | vlak | zacht goud vlak |
| `--mf-paper` | `#FCFBF7` | n.v.t. | kaartvlak boven papier |
| `--mf-mist` | `#E4EAE0` | n.v.t. | Amulet-waas, rustvlak |

### De regel die je niet ziet als je hem overtreedt

**Amulet en Marigold zijn vlakken, geen tekstkleuren op papier** (2.5 : 1 en 2.3 : 1). Wil je die kleuren als tekst, pak dan `--mf-amulet-deep` of een Marigold-verdieping. Tekst *óp* een Amulet- of Marigold-vlak is altijd `--mf-ink`.

Dit is dezelfde val als `--thema-on-primary` in het website-thema: bij een donkere kleur valt de fout niet op, bij een lichte wel. Zie `docs/features/website-thema.md`.

## Lettertypes

Bij de levering zat geen letterrichtlijn, alleen kleur en logo. Deze is daarna zelf bepaald (8 sep 2026) door het woordmerk na te meten.

| Rol | Letter | Token | Waarvoor |
|---|---|---|---|
| Koppen | Fraunces | `--mf-ff-kop` | h1 tot en met h3, en alle cursief |
| Tekst en UI | Outfit | `--mf-ff-tekst` | bodytekst, knoppen, labels, navigatie, aanloopregels |

Twee letters, geen derde. **De aanloopregel boven een kop is een vorm, geen lettertype**: Outfit op 0,8rem, gewicht 600, letterafstand 0,18em, in kapitalen. Bijschriften onder foto's krijgen dezelfde vorm een maat kleiner (0,72rem, letterafstand 0,16em).

Tot september 2026 stond daar Caveat, een handgeschreven letter. Die is eruit: naast het geometrische woordmerk en de verfijnde Fraunces oogde het als een marker, en het was een derde stijl die verder nergens terugkwam. De productowner koos de schreefloze variant boven de schreef-variant (8 sep). Dat scheelt ook honderd kilobyte: de bundel ging van 421 naar 319 kB.

**Het woordmerk is Outfit.** Vastgesteld door de letters uit `madeflow-logotype-black-rgb.svg` te meten: verhouding breedte tot inkthoogte 6,25, en bij Outfit 500 vallen de letterposities en de eindbreedte samen met het woordmerk. Poppins, Urbanist en Questrial lopen uit de pas. Het is dus Outfit, of het commerciële origineel waar Outfit dichtbij zit. Outfit staat op Google Fonts.

Daarom is Outfit ook de tekstletter van het merk geworden, in plaats van DM Sans. Dat was het echte probleem: het woordmerk hoorde bij niets op de pagina, want DM Sans is een andere wereld (dubbeldeks a, ander karakter). Nu is elke knop, elk label en elke alinea dezelfde letter als het logo.

**Fraunces houdt de koppen**, en dat is een keuze, geen restant. Een warme schreefletter boven een geometrische schreefloze is de eigen smaak van de productowner in typografie: oude ambachten, nieuw bewustzijn. Alles naar Outfit trekken zou de site richting standaard-SaaS duwen, precies weg van de positionering.

**Outfit heeft geen echte cursief.** Een browser maakt er dan een scheefgetrokken versie van, en dat is zichtbaar lelijk. Cursief is daarom altijd Fraunces; dat staat zo in `uitleg.css` op de `em`.

**De letters staan op onze eigen server**, in `static/landing/fonts/`, en worden geladen via `fonts.css` in de `<head>` van de landing-templates. Niet meer via `fonts.googleapis.com`: dan gaat het IP-adres van elke bezoeker naar Google, wat niet past bij wat de privacyverklaring belooft, een extra verbinding kost bij het laden, en de contract-PDF afhankelijk maakt van een externe aanroep tijdens het renderen. Het stond al als open punt in `PLAN_ONDERTEKENEN_ONLINE` en `COMMIT_5`.

Ophalen en bijwerken doet `scripts/haal_webfonts.py`. Dat schrijft de woff2-bestanden, de `fonts.css` met dezelfde `unicode-range`-regels als Google gebruikt, en de OFL-licenties. De bestanden zelf niet met de hand bijwerken: een volgende run overschrijft ze.

Samen 319 kB, maar door de unicode-ranges haalt een Nederlandse pagina alleen de latin-helft op (97 kB); latin-ext komt pas als er echt een teken uit dat bereik op de pagina staat. Nagemeten: de lokale Outfit rendert op elk gewicht (400 tot 700) exact even breed als de versie van Google.

Beide staan onder de SIL Open Font License, die zelf hosten toestaat zolang de licentie meereist. De licenties staan naast de bestanden.

In mail blijft `google_fonts_import_url` leeg, want mailclients laden webfonts onbetrouwbaar; daar valt Fraunces terug op Georgia en Outfit op de systeem-schreefloze.

## Logo

Het merkteken is een cirkel waar twee stromen doorheen lopen, in Amulet, met de vormen uitgesneden (transparant, niet wit gevuld). Daarnaast staat het woordmerk "MadeFlow" in Siam.

Drie vormen, elk in zeven kleurvarianten (full color, black, white, creme white, grayscale, inverted, inverted 2), elk in print (cmyk: ai/eps/pdf/jpg) en web (rgb: ai/svg/png/jpg):

- **Logo**: merkteken + woordmerk, liggend. De standaard.
- **Logo Mark**: alleen het merkteken. Voor favicon, BIMI, en waar het klein of vierkant moet.
- **Logotype**: alleen het woordmerk.

### Bestanden in `static/landing/img/`

| Bestand | Wat | Waar gebruikt |
|---|---|---|
| `madeflow-logo.svg` | merkteken + woordmerk, full color | nav van de homepage, blog-header, juridische pagina's |
| `madeflow-logo-creme.svg` | idem, crème | op donkere vlakken |
| `madeflow-logo-mark.svg` | alleen het merkteken | favicon van de onboarding-wizard |
| `madeflow-logo-horizontal.png` | liggend logo, 1400px, transparant | mailheader, schema.org `logo` |
| `madeflow-favicon.svg` | vector-favicon, papiervlak in lichte modus en transparant in donkere | browser-tab, moderne browsers |
| `favicon.ico` | 16/32/48 in één bestand | browser-tab, terugval voor oude browsers |
| `favicon-16.png`, `favicon-32.png` | losse png-favicons | browser-tab, terugval voor oude browsers |
| `apple-touch-icon.png` | 180x180, merkteken op Spring Wood | iOS-homescreen |
| `madeflow-bimi.svg` | vierkant BIMI-merkteken, SVG Tiny 1.2 PS | afzender-logo in de inbox (BIMI) |
| `madeflow-footer-flourish.png` | merkteken op 18% dekking, transparant | decoratieve achtergrond rechtsonder in de mailfooter |

Al deze bestanden komen uit `madeflow-marketing/merkbestanden.py`. Handmatig bijwerken heeft geen zin: een volgende run overschrijft het. Nieuwe levering van de ontwerper? Zet die in `assets/bron/`, wijs `BRON` in het script aan en draai `--installeer`.

### Waar het logo wordt ingeladen

- **Homepage** (`landing/templates/landing/home.html`): `madeflow-logo.svg` in `.logo`, styling in `static/landing/css/uitleg.css`. Het woordmerk zit ín het bestand; er staat geen losse tekst "MadeFlow" naast.
- **Blog** (`blog_base.html`) en **juridische pagina's** (`legal_base.html`): hetzelfde SVG-logo. Was tot sep 2026 de getypte tekst `Made<b>Flow</b>` in Fraunces.
- **Favicon**: `<head>` van `home.html`, `blog_base.html`, `legal_base.html`, `onderteken.html`, `403_csrf.html`. Elk van die vijf laadt de minimale set: `favicon.ico` met `sizes="32x32"`, dan `madeflow-favicon.svg`, dan de apple-touch-icon. Die maat op de `.ico` is geen detail maar de workaround voor een Chrome-bug: staat er `sizes="any"`, dan kiest Chrome de ICO boven de SVG en zie je de donkere modus nooit. Losse `favicon-16.png` en `favicon-32.png` horen hier níet als `rel=icon` bij: ze concurreren met de SVG en voegen niets toe, want de `.ico` draagt 16, 32 en 48 en een browser schaalt zelf. De PNG-bestanden blijven wel bestaan, want daar bouwt `merkbestanden.py` de `.ico` uit op.
- **Donkere browsermodus**: de PNG-iconen hebben een dichtgelopen Spring Wood-vlak, en dat moet ook, want Amulet haalt op wit 2,5 : 1 en verdwijnt dan in een lichte tabbalk. In een donkere tabbalk is datzelfde vlak juist een hard licht blokje. `madeflow-favicon.svg` laat het vlak weg zodra `prefers-color-scheme: dark` geldt; het merkteken staat dan los op de balkkleur en haalt tegen de donkere tabbalk van Chrome (#35363A) 4,4 : 1. De `apple-touch-icon` houdt zijn vlak: die staat op een homescreen, niet in een balk.
- **Onboarding-wizard** (`onboarding/templates/onboarding/base_wizard.html`): `madeflow-logo-mark.svg` als favicon. De wizard is MadeFlow-vlak, nog vóór er een tenant bestaat.
- **Platform-mails**: `templates/emails/base_email_madeflow.html`, via absolute URL naar `madeflow-logo-horizontal.png`. Raakt de vijf MadeFlow-platformmails (demo-uitnodiging, staff-invite, postvak-bericht, refund-melding, demo-welkom). De footer draagt het merkteken als achtergrond rechtsonder; clients die mail-achtergronden negeren (o.a. Outlook-desktop) tonen de egale `#E4EAE0`. Bewuste degradatie, want puur decoratief.
- **MadeFlow-operationele mails** (bakker-gericht): erven van het gedeelde `base_email.html` en krijgen de huisstijl via `MADEFLOW_TOKENS` + `MADEFLOW_BRAND_EXTRAS` in `notifications/context/_brand.py`. De vlag `madeflow_brand` gate't de huisstijl-blokken, zodat de tenant-order-mails (zelfde template, eigen K5-kleuren) ongemoeid blijven.

## Vormen

De landing volgt dezelfde radius-ladder als de rest van het platform: 4px voor badges en tags, 6px voor kleine chips, 8px voor knoppen en invoervelden, 10px voor kaarten, containers, secties en beelden. Die ladder staat in `DESIGN_SYSTEM.md` en geldt platformbreed.

Tot september 2026 hield de landing zich daar niet aan: er stonden pillen (999px en 100px) op de knoppen en labels, en kaarten op 12, 14, 16, 18, 20, 22 en 24px. Dat gaf de site een zachtere, rondere uitstraling dan de backoffice waar de bakker de hele dag in werkt, terwijl het hetzelfde product is.

Een cirkel blijft een cirkel: stippen, portretjes, avatars en ronde nummers houden 50%. Dat is dezelfde uitzondering als de radio button in het design system, en het gaat om vormen die rond hóren te zijn, niet om vlakken met afgeronde hoeken.

## De landing als product

De uitlegpagina is geen verkooppagina; dat besluit staat in de vault (juli 2026). Wat er sinds 8 september wel staat:

- **Foto's in drie maten** (480, 960, 1600) met `srcset`, gemaakt door `scripts/maak_beeldvarianten.py`. Komen er foto's bij, draai dat script opnieuw. Elke foto heeft `width` en `height`, anders verspringt de pagina tijdens het laden.
- **Een deelkaart** (`madeflow-deelkaart.jpg`, 1200 x 630) voor wat er verschijnt als iemand de link deelt. Bij een nieuwe kop of een nieuw logo hoort die opnieuw gemaakt te worden.
- **Toegankelijkheid als norm**: een `<main>`, een overslaan-naar-inhoud-link, een koppenstructuur zonder sprongen, een zichtbare focus, en respect voor `prefers-reduced-motion`. Dat is niet vrijblijvend: op diezelfde pagina staat dat er 14.795 tests draaien en dat een red team het systeem heeft aangevallen. Dat verhaal houdt geen stand op een site die een schermlezer niet bedient.

## Waar de huisstijl NIET geldt

- **Webshop en backoffice van een tenant** krijgen hun kleuren per-tenant via branding runtime (`BrandKit`). Zie `DESIGN_SYSTEM.md`.
- **`static/img/favicon.svg`** (het broodje) blijft de tenant-neutrale favicon voor webshop en backoffice. Daar hoort geen MadeFlow-merkteken: het is de winkel van de bakker.
- **De kleurpresets in `templates/settings/_tab_uitstraling.html`** zijn keuzes die de bakker voor zijn eigen huisstijl maakt, geen MadeFlow-kleuren.
- **Reeds verstuurde contracten** staan sinds 24 nov 2026 niet meer in de repo (persoonsgegevens); ze blijven zoals ze de deur uit gingen. Alleen de bron-templates in `docs/juridisch/` zijn omgezet.

## Afzender-logo in de inbox (BIMI)

Het MadeFlow-merkteken naast de afzender in Proton/Apple Mail loopt via BIMI. Configuratie, DNS-records en hoe je de SVG opnieuw genereert: zie een intern runbook (niet in de open-source-uitgave).

## Aandachtspunten

- Het merkteken heeft veel detail voor 16 pixels; op die maat wordt het een herkenbare cirkel-met-stroom, geen scherp beeld. Dat is de prijs van dit merkteken en geen fout in de export.
- Logo IN de mail = gewoon PNG. Logo NAAST de afzender (BIMI) = vereist een echte vector-SVG (standaard-eis), niet een PNG.
- De uitsnedes in het merkteken zijn transparant, niet wit. Op een donkere achtergrond schijnt die achtergrond er dus doorheen; gebruik daar de crème- of witte variant.
