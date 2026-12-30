# Winkelpagina's

## Wat het doet
Elk product van de webshop krijgt een eigen openbare pagina op het domein van de bakkerij
(bij Korenschoof sinds 8 nov 2026 `bestellen.korenschoof.example/winkel/<slug>/`, het oude adres
`korenschoof.example/winkel/<slug>/` geeft een 301; zie "Op het bestel-domein"), die mens, Google, Bing en AI-assistenten
hetzelfde laat lezen: wat het is, waar het vandaan komt, hoe het gemaakt is, waarvoor je het
gebruikt, welke keuring erachter zit, wat het kost en een knop naar het mandje. Deze doc groeit per commit mee.

## Waarom het bestaat
Producten moeten vindbaar zijn in Google, Google Shopping, Bing en AI-antwoorden op specifieke
vragen ("speltmeel T80 5 kg", "welke bloem voor desem"). Daarvoor is per product een stabiel
adres nodig met feiten in velden, niet een webshop-app waar een zoekmachine niet in kijkt.

## Adressen
- `Product.slug` is het adres van de productpagina; alleen hoofdproducten hebben er een.
  Varianten (een product met `parent`) krijgen er geen: zij hangen aan de pagina van hun ouder.
- Uniek per tenant (constraint `uniq_product_slug_per_tenant`); twee bakkerijen mogen dezelfde
  slug hebben. Bij een botsing krijgt het product een volgnummer: `speltbloem`, `speltbloem-2`.
- Gemaakt uit de naam (`products/services/slug.py::basis_slug`, Django `slugify`): kleine
  letters, accenten weg, alleen letters, cijfers en streepjes, maximaal 200 tekens, nooit leeg
  (terugval `product`).
- `Product.save()` roept `ken_slug_toe` aan na het opslaan, alleen als de naam meegaat
  (`update_fields` leeg of met `name`). Zo krijgt elk schrijfpad (backoffice, API, import,
  kopie tussen tenants) een slug. Een unique-botsing bij gelijktijdig opslaan wordt in een
  savepoint opnieuw geprobeerd.
- **Volgt de naam tot de eerste publicatie.** Zolang `slug_vastgezet_op` leeg is, past de slug
  zich aan bij hernoemen (ook om later de leverancier in het adres te zetten). `zet_slug_vast`
  zet hem vast bij de eerste publicatie; daarna verandert hij nooit meer, ook niet bij een
  nieuwe naam. Vastgezet wordt bij publicatie: het ophalen van de winkelsitemap zet alle
  zichtbare producten in één query vast (`zet_slugs_vast`), en het eerste bezoek aan een
  productpagina zet dat product vast (`zet_slug_vast` in `bouw_productpagina`). Tot 4 nov 2026
  werd `zet_slug_vast` nergens aangeroepen: vrijwel alle adressen van de eerste bakkerij stonden los en een
  hernoeming veranderde het adres.
- Bestaande producten kregen hun slug in migratie `0077_product_slug_vullen` (zelfde regels,
  los van de app-code; terugdraaien maakt alles weer leeg).
- Backoffice: het productformulier toont het adres alleen-lezen onder de SKU. De beheer-API
  geeft `slug` mee als alleen-lezen veld; een slug meesturen heeft geen effect.

## Keuring
- `sourcing.BioCertificaat` (`sourcing/models_certificaat.py`): per tenant, met een leverancier
  of zonder (= het certificaat van de bakkerij zelf). Velden: nummer (uniek per tenant),
  controleorgaan (standaard Skal Biocontrole), geldig van en tot (database weigert een einddatum
  voor de begindatum), TRACES-link (alleen `https://webgate.ec.europa.eu`), wat het dekt en de
  laatste inspectie. Een leverancier van een andere tenant weigert `clean()`.
- `sourcing/services/bio_claim.py::bio_claim_toegestaan(product, op=None)`: een bio-claim op
  pagina, markup en feed mag alleen als het product `biologisch` is, de gekoppelde leverancier
  een certificaat heeft dat op die dag geldt, en de bakkerij zelf ook. Fail-closed: zonder
  leverancier, bij een verlopen certificaat of bij een fout is het antwoord False (fout wordt
  gelogd).
- `geldig_certificaat(tenant_id, supplier_id, op)` geeft het geldende certificaat met de
  langste looptijd, of None.
- Voor titels van overzichts- en kennispagina's (meerdere producten tegelijk):
  `bio_producten(tenant_id, producten, op=None)` met `bio_houders` (één query) en
  `mag_bio_heten`; gebruik per pagina staat onder "Zoektekst". De feed gebruikt `bio_houders` ook.
- **Beheren**: via de link bovenaan Massabalans en via de melding (`/leveringen/certificaten/`; geen eigen menuregel omdat `base.html` op zijn regelplafond zit; rol bakker,
  `sourcing/views_certificaat.py`, form `sourcing/forms_certificaat.py`). Lijst met status
  (Geldig, Verloopt over N dagen, Verlopen, Nog niet geldig) en een formulier om toe te voegen;
  per certificaat een wijzigscherm. Leverancier leeg = "Mijn eigen bakkerij". Het formulier
  weigert een TRACES-link naar een ander domein, een dubbel nummer en een leverancier van een
  andere tenant. Toevoegen en wijzigen staan in het activiteitenlog
  (`bio_certificaat_toegevoegd`, `bio_certificaat_gewijzigd`).
- **Waarschuwing**: `sourcing/services/certificaat_verloop.py`. Per houder (leverancier of de
  bakkerij zelf) telt het laatst aflopende certificaat; loopt dat binnen 60 dagen af of is het
  verlopen, dan zet `meld_verlopende_certificaten` één melding (type `biocertificaat_verloopt`,
  link naar het scherm). Een nieuw certificaat dat langer doorloopt, sluit de melding. Niet
  wegklikbaar (staat in `SYSTEM_MANAGED_ALERT_TYPES`). Draait dagelijks om 06:40 via
  `check_biocertificaten` (`scripts/crontab`) en direct na elke opslag in het scherm.

- **Keurmerk op de website** (vanaf migratie `branding/0046`): het keurmerk is van de bakker, niet
  van MadeFlow. Vier velden op de huisstijl (`branding/models/keurmerk.py`, mixin `KeurmerkVelden`):
  controle-instantie (`keurmerk_orgaan`), eigen nummer (`keurmerk_nummer`), code (`keurmerk_code`,
  bijv. NL-BIO-01 of DE-ÖKO-006) en een link om het na te kijken (`keurmerk_link`, alleen https;
  vangnet op het model). EU-biologo en bio-regel alleen met nummer én code (`keurmerk_aan`,
  fail-closed: verordening (EU) 2018/848 art. 32 vraagt de code); een nummer zonder code weigert het
  formulier en `clean()` van het model. Weergave letterlijk, zonder vertaling, in de vorm van vóór
  de omzetting per plek: welkomblok `keurmerk_regel` ("Skal 117746 · NL-BIO-01"), voet
  "Biologisch gecertificeerd, `keurmerk_houder` (code)", productvenster "· code · `keurmerk_houder`". De migratie zette elke huisstijl met het oude `skal_nummer` om naar
  "Skal" + dat nummer + "NL-BIO-01", met als link de TRACES-link van het eigen geldige certificaat
  (`branding/services/keurmerk_omzetten.py`); zonder zo'n certificaat blijft de link leeg. `skal_nummer`
  staat nog één release en wordt niet meer gebruikt (plan `PLAN_KEURMERK_LANDNEUTRAAL`).

## Herkomst en leverancier
- Naam voor klanten: `Supplier.openbare_naam` ("Boerderij Landgoud", de productowner 4 nov 2026), via
  `Supplier.publieke_naam` op profiel, analyses, oogstpagina en productpagina; leeg = `name`, en
  `name` blijft voor inkoop en administratie. In het leveranciersprofiel als "Naam voor klanten".
- `Product.supplier` (FK, leeg mag, `PROTECT`): van wie het product komt. Voedt herkomst en
  bio-claim. Een leverancier van een andere tenant weigert `Product.clean()`; een leverancier
  met gekoppelde producten kan niet weg.
- Backoffice: het productformulier (basis-kaart) heeft "Van welke leverancier?" met de actieve
  leveranciers van de bakkerij (`_form_context` in `products/views.py`). De beheer-API
  (`api/serializers/product_mgmt.py`) leest en schrijft `supplier`; een leverancier van een
  andere bakkerij of een inactieve leverancier geeft een 400 (queryset per tenant plus
  `validate_supplier`).
- Openbaar profiel op `Supplier`: `plaats`, `korte_tekst`, `bron_url`, `foto` met
  `foto_maker`, en `openbaar` (standaard uit). Een openbare foto zonder maker weigert
  `Supplier.clean()`; de service toont zo'n foto ook niet.
- `sourcing.LeverancierFeit` (`sourcing/models_profiel.py`): feiten met bron en volgorde
  ("Biologisch sinds" = "2002"). Tenant volgt via de leverancier.
- `sourcing/services/profiel.py::openbaar_profiel(supplier)`: één dict voor pagina, markup
  en feed; None als er geen leverancier is, of als die niet openbaar of inactief is.
- Profiel beheren: Leveranciers (`/leveringen/leveranciers/`, link vanaf Certificaten) toont de
  actieve leveranciers met de stand van hun profiel; per leverancier een profielscherm
  (`sourcing/views_profiel.py`, `sourcing/forms_profiel.py`) met de velden hierboven en tot 30
  feiten (inline formset, toevoegen, wijzigen en verwijderen). Opslaan in één transactie en in
  het activiteitenlog (`leveranciersprofiel_gewijzigd`). Vreemd id geeft 404.

## Vulling
- Bestandsinvoer gebruikt `core/services/json_import.py`: UTF-8 en een JSON-object als
  root. Onleesbare bestanden, ongeldige tekst/JSON, dubbele sleutels en NaN/Infinity
  worden met een invoerfout geweigerd. De herkomstroot bevat alleen `leveranciers` (lijst)
  en optioneel `_uitleg` (tekst). Lege leverancierslijst is een geldig voorstel zonder mutatie.
  Commandfouten tonen geen ruwe bestandsinhoud. Dit is geen sandbox voor onbetrouwbare bestandspaden.
  Parserlimieten worden als invoerfout gemeld wanneer ze optreden; er is geen vaste
  applicatielimiet op bestandsomvang of nestingdiepte afgesproken.
- `python manage.py vul_herkomst --tenant <slug> --bestand <eigen-bestand.json>` toont per leverancier wat er zou veranderen:
  profiel (plaats, tekst, bron), feiten, een nieuw certificaat en welke producten aan de
  leverancier gekoppeld worden. Schrijven alleen met `--leverancier <naam> --apply`, één
  leverancier per keer, in één transactie, met een regel `herkomst_ingelezen` in het
  activiteitenlog. Een tweede keer wijzigt de herkomstgegevens niet; de uitvoering krijgt
  wel een nieuwe activiteitenlogregel.
- Schrijven vereist precies één passende bestandsregel. Alle aliassen samen moeten naar
  precies één actieve leverancier binnen de tenant wijzen, ook in proefmodus. Herhaalde
  aliassen voor dezelfde rij zijn toegestaan. Dubbelzinnigheid stopt vóór enige mutatie.
  De import en het activiteitenlog delen één DB-transactie; succes verschijnt pas daarna.
  Een logfout draait de DB-wijzigingen terug. Dit garandeert geen rollback van beeldbestanden.
- Tenant en invoerbestand zijn verplicht. Relatieve paden gelden vanaf BASE_DIR, absolute
  paden werken direct. Er is geen automatisch gekozen organisatiebestand. Brondata en
  publicatierechten blijven de verantwoordelijkheid van de beheerder; tests gebruiken
  synthetische leveranciers, bronnen en actuele test-ID's.
- De herkomstimport valideert de bestandsstructuur vóór selectie en iedere directe
  `maak_plan`-/`pas_toe`-aanroep opnieuw. Alleen bekende velden, passende containers, echte positieve
  integer-ID's, tekst binnen modelgrenzen en canonieke ISO-datums zijn toegestaan.
  Het gekozen leveranciers-ID moet binnen het 32-bit activiteitenlog passen; preview
  en apply weigeren een groter ID vóór profiel-, product- of beeldmutaties.
  Certificaatvelden kunnen nooit tenant, leverancier of object-ID bepalen. Ongeldige
  certificaten/analyses worden ook bij bestaande nummers/identiteiten geweigerd; een
  certificaatnummer van een andere leverancier is een conflict. Preview valideert dezelfde
  modelvelden als apply, vóór productopslag of andere mutaties.
  Ontbrekende/lege feiten vervangen bestaande feiten door leeg; ontbrekende/lege producten
  maken geen nieuwe koppelingen en verwijderen geen bestaande. Ontbrekend/null certificaat
  voegt niets toe. Herhaalde product-ID's en analyse-identiteiten binnen één regel zijn ongeldig.
  Tekst moet zonder NUL als UTF-8 opslaanbaar zijn. Feiten en waardenlijsten hebben maximaal
  32.768 regels, passend bij hun modelvolgordeveld dat vanaf nul telt.
- Fail-closed (`sourcing/services/herkomst_vulling.py`): een onbekende of inactieve
  leverancier, een product-id van een andere tenant of een TRACES-link buiten het EU-register
  weigert die leverancierswijziging. De bestaande publicatiestatus blijft behouden;
  de vulling maakt een profiel niet openbaar. Er is geen foto-import; de normale
  productopslag kan bestaande beelden verwerken. Prijzen en landbouwvermelding blijven behouden.

## Productkennis
- `products.Kenmerk` (`products/models/kennis.py`): sleutel en waarde per product, in vaste
  volgorde, sleutel uniek per product. Tenant volgt via het product. Zo komt er geen veld per
  productsoort op `Product`.
- `Product.gebruik` (waar je het voor gebruikt) en `Product.waarom_de_bakker` (waarom de bakker
  het zelf gebruikt; bij gereedschap zonder groothandelsnaam).
- `products/kennis_sjablonen.py`: per productsoort de vaste sleutels (meel: Type, Graan, Ras,
  Maling, Molen; koffie: Land, Regio, Boon, Verwerking, Branding, Smaak, Zetmethode; zaden en
  noten: Land, Ras, Bewerking; gereedschap: Materiaal, Maat, Gemaakt door). De soort volgt uit
  de categorienamen (`soort_van`). De T-typentabel (Frans, Duits, Italiaans) staat er als
  constante, gelijk aan de akkoord-mockup, en hoort alleen bij meel.
- `products/services/kennis.py`: `kenmerken_voor` (lezen, één bron voor pagina, markup en
  feed), `zet_kenmerken` (vervangen in één transactie; lege waarden vallen weg, dubbele sleutel
  of meer dan 30 geeft een fout zonder iets te wissen) en `lege_sjabloonrijen` (de
  sjabloonsleutels die nog ontbreken, voor het formulier).
- Backoffice: kaart "Productkennis" in het productformulier (`_kennis_card.html`, onder de
  basis-kaart) met gebruik, waarom de bakker en kenmerken (regels toevoegen en weghalen). De
  beheer-API leest en schrijft `gebruik`, `waarom_de_bakker` en `kenmerken`; bij een enkel
  product komen de ontbrekende sjabloonsleutels als lege regels mee, in de lijst helemaal geen
  kenmerken (dat zou 2 queries per product kosten). Een PATCH zonder `kenmerken` laat ze staan;
  een dubbel kenmerk geeft een 400 zonder iets te wissen.
- `products.ProductVraag` (in `products/models/kennis.py`): vraag en antwoord per product, in
  volgorde. `vragen_voor` en `zet_vragen` in `products/services/kennis.py` (lege regels vallen
  weg, maximaal 15). Zichtbaar op de pagina; geen `FAQPage`-markup (plan, AI-gereed 2).

## Analyses
- `sourcing.Analyse` (`sourcing/models_analyse.py`): een labrapport van een leverancier over
  een oogstjaar en partij, met lab, rapportdatum en bron, eventueel gekoppeld aan een product
  (bijvoorbeeld een zelf gekozen testpartij). `AnalyseWaarde`: sleutel, waarde en eenheid per meting, in
  volgorde, zodat elk lab zijn eigen set kan hebben. Een leverancier of product van een andere
  tenant weigert `clean()`.
- `sourcing/services/analyse.py`: `analyses_voor(product)` (nieuwste eerst, met waarden; één
  bron voor pagina en markup) en `zet_analyse(...)` (in één transactie; zonder waarden of over
  tenants heen geweigerd).
- Invoeren: via de vulling (`vul_herkomst`, sleutel `analyses` per leverancier; dezelfde
  leverancier, oogstjaar en partij wordt niet nog eens ingelezen). Tests gebruiken een
  fictief laboratorium, een testpartij en zelfgemaakte meetwaarden. Een invoerscherm is nog open.
- Vragen invullen: in de kaart "Productkennis" (vraag plus antwoord, regels toevoegen en
  weghalen). De beheer-API leest en schrijft `vragen`; meer dan 15 geeft een 400 voordat er iets
  wordt opgeslagen.

## Recepten
- Receptinhoudimport gebruikt dezelfde gecontroleerde JSON-lezer. Root: `recepten` als
  object en optioneel `_uitleg` als tekst. Sleutels zijn canonieke positieve integer-ID's
  (geen voorloopnul/teken, maximaal 2147483647 vanwege het activiteitenlog); rijen bevatten `naam`, `recept` en optioneel `bron` als tekst.
  Alle inhoud en receptdoelen worden gecontroleerd vóór enige opslag. Versie is strikt
  het gehele getal 1; tekst moet zonder NUL als UTF-8 opslaanbaar zijn. Lege inhoud `{}`
  blijft toegestaan en verwijdert de receptinhoud, met nul secties/stappen in het voorstel.
  ISO-duurtekst is maximaal 200 tekens en moet volledig passen, zonder afsluitende newline.
- `Product.producten_in_recept` (M2M naar Product, `related_name="in_recepten"`): welke
  producten in een recept zitten. Alleen bij een recept (`is_digitaal`); een digitaal product
  kan zelf niet in een recept. Zo ontstaat de infoloop: de productpagina toont de recepten waar
  het in zit, de receptpagina de producten.
- Grendel (`products/receivers.py`, `m2m_changed`): elk schrijfpad weigert een product van een
  andere tenant en een recept in zichzelf, ook via `.add()` vanaf beide kanten.
- `products/services/receptkoppeling.py`: `zet_receptproducten` (vervangt in één transactie),
  `recepten_met(product)` en `producten_in(recept)` (alleen actief en niet gearchiveerd).
- Backoffice: bij een digitaal product in de kaart Instellingen "Wat zit erin?" (meerkeuze).
  De beheer-API leest en schrijft `producten_in_recept`; bij een gewoon product geeft dat een
  400. In de lijst (`action == "list"`) zit het veld niet, zodat het querybudget gelijk blijft.
- Vulling: `vul_receptkoppeling --tenant <slug> --bestand <eigen-bestand.json>` toont een
  expliciet gekozen voorstel. Tenant en bestand zijn verplicht; er is geen standaardbestand.
  `--apply` schrijft alles in één transactie of niets. Preview en apply controleren dezelfde
  complete doelset vóór koppelingen of activiteitenlogs worden geschreven. Product-ID's
  zijn een lijst unieke, strikt positieve gehele 64-bit getallen, zonder bool/float/string.
  Alle producten horen bij dezelfde tenant en zijn niet digitaal; `[]` wist koppelingen.
  `valideer_receptproducten` bewaakt dit ook voor directe servicecallers. De bestandslezer
  gebruikt dezelfde envelop-/recept-ID-controles als inhoudimport, met `naam` en `producten`.
- Receptinhoud: `Product.recept_inhoud` (JSON, leeg = geen inhoud) met ondertitel, kenmerken
  (zoals "3 broden", "66 % hydratatie") en secties met stappen (tijd, titel, ingrediënten,
  tekst, tips; verloop-stappen met `rust`, keuzes met `keuze`). Eén bron voor de receptpagina,
  de `Recipe`-markup en de rekenhulp. `products/services/receptinhoud.py`:
  `valideer_receptinhoud` laat alleen die vaste vorm door (versie 1, onbekende velden, verkeerde
  types en tekst boven 200 of 2000 tekens geven een `ValidationError`), `zet_receptinhoud`
  schrijft alleen bij een recept.
- Vulling: `vul_receptinhoud --tenant <slug> --bestand <eigen-bestand.json>` toont per
  recept secties en stappen. `--apply` schrijft de databasewijzigingen in één transactie
  en logt per recept. Absolute paden werken direct; relatieve paden gelden vanaf BASE_DIR.
  Beide opdrachten verwachten een object `recepten` met recept-ID's als sleutels. Een
  inhoudsregel bevat `naam` en `recept`; een koppelregel `naam` en de product-ID-lijst `producten`.
  De tests maken deze bestanden synthetisch met actuele test-ID's, zonder organisatie-JSON.
  Bestands-, JSON- en schemafouten geven in beide opdrachten een gecontroleerde invoerfout.
- Receptpagina: een recept (digitaal product) met receptinhoud krijgt op zijn eigen
  `/winkel/<slug>/` de template `winkel_recept.html` (akkoord-mockup de productowner 4 nov 2026): foto met
  kenmerken, "Wat je nodig hebt" (de zichtbare producten uit de receptkoppeling met de laagste
  prijs; "In het mandje" bij één zak, anders "Kies je zak"; het label "Biologisch" alleen als
  het product volgens `bio_claim` bio mag heten; zit er bloem of meel in (product met kenmerk
  Type), dan daaronder "Verder lezen" met de artikelen over "Bloem en meel" van dezelfde
  bakkerij, productowner 18 nov 2026), per sectie een tijdlijn, losse
  alinea's, het verloop (rust gestippeld), keuzes en genummerde stappen, tips, onderaan de pdf.
  Geen eigen `/recepten/`-adres: alleen `/winkel/*` loopt via de proxy, en zo bestaat elk recept
  één keer. Titel zonder ", recept". Stijl in `static/css/webshop/recept.css` met thema-tokens.
- `shop/services/receptpagina.py`: `recept_producten` (twee queries plus prijzen, varianten,
  kenmerk Type en de certificaathouders; per product `bio` en `meel`),
  `bouw_receptweergave` (None zonder inhoud: dan de gewone productpagina) en
  `koppel_ingredient`: een ingrediënt linkt naar een product uit het recept op zijn kernwoord,
  het laatste woord van 4 letters of meer vóór een toelichting (", na het wellen", "(goed zacht)",
  " aan het eind"). Een productwoord past als het gelijk is ("rozijnen"), erop eindigt ("zout" bij
  Frans zeezout) of, bij een kernwoord van 6 letters of meer, ermee begint ("abrikozen" bij
  Abrikozenstukjes). Bij meer passende producten wint het product met de meeste woorden uit het
  ingrediënt, dan de naam die met het kernwoord begint, dan de kortste naam. Sinds 18 nov 2026;
  daarvoor koppelde het eerste woord, waardoor "gedroogde vijgen" naar Gedroogde cranberry's
  linkte en "gekiemde spelt" naar Speltbloem. Op prod veranderden van de 223 koppelingen alleen
  die twee.
- Markup (`shop/seo_recept.py`): `Recipe` met naam zonder ", recept", `inLanguage` nl, auteur
  (`auteur_jsonld`: de bakker uit `Tenant.winkelpaginas_auteur` als `Person` met `jobTitle` en
  `worksFor`, anders de bakkerij), `publisher`, `datePublished`/`dateModified` (het product),
  beschrijving (ondertitel plus "Recept voor thuis, <duur>."), `recipeYield` (getal en tekst uit
  het eerste kenmerk), `recipeCategory`, `cookTime`/`totalTime`, `tool`, `keywords`, alle
  ingrediënten en per sectie een `HowToSection`; elke `HowToStep` heeft een naam en een `url`
  naar zijn eigen anker op de pagina (`id` op elke stap). Plus `BreadcrumbList` (gedeeld via
  `kruimelpad_jsonld`). Geen `Product`/`Offer` (een recept is gratis) en geen keuken,
  voedingswaarde of beoordeling: die staan niet in de receptinhoud (de productowner 4 nov: geen keuken).
- Optionele receptvelden (vorm in `valideer_receptinhoud`): `duur` ("in twee dagen", ook als
  koptekst op de pagina), `categorie`, `tijden` (`bakken`, `totaal` als ISO 8601-duur, op de
  pagina als "Bakken 40 minuten · Totaal ongeveer 32 uur"), `gereedschap` ("Verder nodig: ...")
  en `trefwoorden`. Gevuld uit de bladen (de productowner 4 nov "1a"): broden bakken 40 minuten en totaal
  32 uur, kokosmakronen 14 minuten en 1 uur, speculaas 45 minuten, desem opstarten 7 dagen;
  trefwoorden zonder "biologisch" (bio-claim alleen bij gecertificeerde producten).
- Recept zonder inhoud: de gewone productpagina met "Gratis" en de knop "Gratis downloaden"
  ("Je krijgt de pdf per mail."), niet meer "Nu niet leverbaar".
- Querybudget receptpagina: 32, vastgepind in `shop/tests_winkelpagina_recept.py` (de
  artikelen kosten alleen een query als er bloem of meel in het recept zit).

## Kennispagina's
Twee pagina's onder `/winkel/kennis/` (zo lopen ze via dezelfde proxy), uit dezelfde velden als
de productpagina's: `shop/services/kennispagina.py`, views in `shop/views/winkel.py`, markup in
`shop/seo_kennis.py`.
- `/winkel/kennis/bloemtypen/` ("Bloemtypen vergeleken: T55, Type 550, tipo 0"): uitleg van het
  asgehalte, de T-typentabel (`T_TYPEN`, sinds 4 nov met T65 = Type 630 spelt, en T80 als
  halfvolkoren) met per type de zichtbare producten met dat kenmerk Type (hoofdletterongevoelig),
  per type een productraster en de recepten waar die producten in zitten. Zonder één getypt
  product 404. Markup: `Article` met de bakker als auteur, `about` een `DefinedTermSet` (elk type
  met Duitse en Italiaanse naam) en `mentions` met de producten.
- `/winkel/kennis/oogst-<jaar>/` ("Oogst 2026, gemeten"): per analyse van dat jaar leverancier,
  partij, het product (als dat zichtbaar is), de waarden en de bronregel, daaronder uitleg per
  gemeten waarde (`METINGEN` in `products/kennis_sjablonen.py`: eiwit, gluten, valgetal, Zeleny,
  hectolitergewicht, vocht, zetmeel, met de grenzen uit de lezing van het SPNA-rapport). Zonder analyses
  een nette tekst, `noindex` en geen markup. Markup: `Dataset` met `variableMeasured` (naam,
  eenheid, uitleg), `measurementTechnique` (het lab of de eigen graananalyser van de boer, zoals de Granolyser HL
  van Graanbroeders, 26 okt 2026), `temporalCoverage` en de bakker als maker.
- De productpagina linkt naar beide: onder de T-tabel als het product een type heeft, onder elke
  analyse naar het oogstjaar. Beide staan in de winkelsitemap als er gegevens zijn
  (`kennis_in_sitemap`).
- Prod-gegevens (4 nov 2026, de productowner "zoek uit en zet bij alle meel en bloem"): kenmerken Type,
  Graan en waar bekend Ras, Maling en Molen op 7 meelproducten: Lennox T55 (molen Joeswert),
  Tarwebloem Graanbroeders T55, speltbloem T65 (Landgoud: Oberkulmer Rotkorn), speltmeel en
  roggemeel T150. Graanbroeders maalt zelf op steenmolens in Harich. Tarwemeel Graanbroeders nog
  open (naam zegt ±T80, Graanbroeders noemt meel het hele graan).

## Rekenhulp watertemperatuur
`/winkel/kennis/watertemperatuur/` (in de winkelsitemap): hoe warm het water moet zijn zodat het
deeg na het kneden op de gewenste temperatuur uitkomt. Rekenregel als pure functie in
`shop/services/watertemperatuur.py`, de vakmethode met de gewenste deegtemperatuur (bronnen:
King Arthur Baking "Dough temperature", Wordloaf "Desired dough temperature"):
- water = 3 × deeg − meel − keuken − wrijving, plus (deeg − desem) × aandeel desem op het meel.
  Zonder desem, keuken op deegtemperatuur en geen wrijving is dat de workshopregel van de bakker
  2 × deeg − meel (blad Masteluin: meel 12 °C, water 36 °C).
- Standaarden: deeg 24 °C, keuken 20 °C, met de hand 2 °C wrijving, met een machine 12 °C, of
  een eigen wrijving (uit een proefdeeg: 3 × gemeten deeg − meel − keuken − water,
  `wrijving_uit_proef`).
- Meldingen: meel buiten 10 tot 40 °C, water boven 50 °C ("dan help je je desem om zeep"),
  water onder 1 °C (geen getal; meel koelen of ijsblokjes).
- Invoer via `WatertemperatuurForm` (GET, `?meel=13&ruimte=20&deeg=24&kneden=hand`): rekent
  zonder JavaScript; `static/js/webshop/rekenhulp.js` rekent live mee met dezelfde regel.
  Ongeldige invoer = de lege staat. Stijl met thema-tokens (`rekenhulp.css`).
- De regel, het waarom, de eigen wrijving en een voorbeeldtabel staan als gewone tekst op de
  pagina. Markup: `WebApplication` (gratis) plus `HowTo` met vijf stappen.
- Gelinkt vanaf elke receptpagina (feitenregel en inhoudsopgave), elke meelpagina met een type
  en de bloemtypenpagina; de pagina linkt naar de recepten met receptinhoud.

## Zoektekst
Titel en metabeschrijving zijn wat een zoekmachine in het resultaat zet. Ze komen uit de gegevens
van de pagina, niet uit één korte zin (`shop/zoektekst.py`, pure functies; 12 nov 2026):
- Overal: `"Kern | Winkelnaam"`; past dat niet in 65 tekens, dan valt de winkelnaam weg
  (`paginatitel`). De beschrijving stopt op een hele zin of een heel woord, hooguit 155 tekens
  (`knip`). Beide zitten in `build_meta_context`, dus ook de webshop en de contentpagina's.
- Product: naam, dan "biologisch" (met geldige certificaten zoals op de pagina, of een eigen
  product zonder leverancier onder het eigen geldige certificaat: `Productpagina.bio_eigen`),
  het type en "1 kg tot 20 kg" als alle zakken een maat zijn; zonder iets daarvan "<naam> kopen".
  Beschrijving: de lange tekst, dan maten met vanaf-prijs, de beoordeling (vanaf 3 stemmen) en
  "Afhalen of opgestuurd." als een zak per post kan (`Verzendbeleid.kosten`).
- Categorie: "<naam> kopen" (een schap met alleen recepten houdt zijn naam); de beschrijving
  begint met de eigen zin van de bakker (`ProductCategory.zoektekst`, hooguit 200 tekens, in de
  backoffice onder de categorienaam: "Zin voor Google toevoegen") en noemt dan de eerste
  producten bij naam. Recept: "<naam> recept: <ondertitel>" en de gekoppelde producten.
- Verkooppunten: de plaatsen in de titel. Oogst: "Graanmetingen oogst <jaar>: eiwit, valgetal en
  Zeleny". De voordeur (`order_landing`): "Online bestellen" met de afhaalpunten.
- Geen lang streepje meer in een titel. Vastgepind in `shop/tests_zoektekst.py`.
- "Biologisch" op de overzichts- en kennispagina's (18 nov 2026, de productowner: "ja overal"),
  zodat de winkel gevonden wordt op "biologische bloem" of "biologisch meel kopen". Alleen als
  de bakkerij vandaag een geldig eigen certificaat heeft én er een product op de pagina staat dat
  zelf bio mag heten: `sourcing/services/bio_claim.py::bio_producten` (één query via
  `bio_houders`; regel `mag_bio_heten` = die van de producttitel, dus ook een eigen product
  zonder leverancier onder het eigen certificaat). Fail-closed: geen eigen certificaat, verlopen,
  alleen een leverancierscertificaat, een certificaat van een andere bakkerij of een fout = de
  oude teksten. Per pagina:
  - Bloemkiezer: "Welke biologische bloem heb je nodig?" (ook de kop) met een kortere
    beschrijving die "biologische bloem" vooraan heeft. Keuzepagina: `Keuze.vraag_bio`
    ("Welk biologisch meel voor volkorenbrood?") als titel, kop en FAQ-vraag; de beschrijving
    begint dan met die vraag. Telt alleen de producten bij dat advies.
  - Bloemtypen: "Biologische bloem en meel: T55, T65, T80 en T150 vergeleken", beschrijving
    "welke biologische bloem en welk meel".
  - Vragenoverzicht: "Vragen over desem, biologische bloem en brood bakken" als een gepubliceerde
    vraag een bio meel/bloem (product met kenmerk Type) heeft. Een vraagpagina houdt de vraag als
    titel (tekst van de bakker, ook de kop); de beschrijving eindigt met "Biologisch: <hooguit
    twee van die producten>." (`vraag_beschrijving`, het antwoord wordt ingekort, niet de staart).
  - Categorie: "<naam> kopen, biologisch" (achteraan: "biologisch/biologische" hangt van het
    woord af) alleen als élk zichtbaar product in het schap bio mag heten, niet alleen die van
    de huidige pagina; de standaardbeschrijving krijgt ", biologisch", de eigen zin van de bakker
    blijft van hem.
  - `/winkel/`: "Winkel, biologisch gecertificeerd" en "Biologisch gecertificeerd, met herkomst,
    prijzen en recepten." (zelfde woorden als de voet).
  Vastgepind in `shop/tests_winkel_bio_titels.py` en `sourcing/tests/test_services_bio_claim.py`.

## Bloemkiezer
"Welke bloem heb je nodig?" Zeven keuzes, genoemd naar wat je bakt (de productowner 9 nov 2026): wit brood,
volkoren brood, speltbrood, desembrood, pizzadeeg, koek en gebak, desem onderhouden (slugs
ongewijzigd; `recept_woorden` filtert recepten op naam, bv. speltbrood alleen speltrecepten) in `shop/services/bloemkiezer.py` (`KEUZES`): per keuze een vraag als
paginatitel, het advies en het waarom (vaste tekst, de productowner 4 nov "3a"), en welke (graan, type)
erbij past. De producten volgen uit de kenmerken Graan en Type (alleen zichtbare producten, met
laagste prijs), de recepten uit de receptcategorie in de receptinhoud. Een keuze zonder passend
product: "Hiervoor hebben we nu niets op voorraad."
- `/winkel/bloemkiezer/` (overzicht, markup `ItemList`) en `/winkel/bloemkiezer/<keuze>/` (eigen
  titel, markup `Article` met de producten als `mentions`); in de winkelsitemap als er getypte
  producten zijn. Gelinkt vanaf meelpagina's met een type en de bloemtypenpagina.
- Het advies is één gedeeld stuk (`webshop/partials/_bloemadvies.html`): op de keuzepagina
  linken producten naar hun winkelpagina, in de webshop naar het assortiment (`?product=`).
- Webshop: een knopje "Bloemkiezer / Welke bloem voor jouw brood?" linksonder (`webshop/includes/
  _bloemkiezer_knop.html`, via het blok `bloemkiezer_knop` in `webshop/base.html`), sinds 9 nov 2026
  alleen bij de producten: assortiment, productdetail, winkeloverzicht, categorie en winkelproduct;
  niet op de keuze voor dag of locatie, de homepage of de checkout,
  alleen met de winkelpagina's aan. Sinds 9 nov 2026 een zwevend wit vlak (`--color-surface`, radius 16px) met
  gouden rand (`--color-button`) en schaduw (DESIGN_SYSTEM "Floating"), een klein label boven de
  vraag, en een ronde meelfoto met gouden ring in plaats van een emoji (DESIGN_SYSTEM: geen emoji in UI-tekst); de
  foto komt uit `knopfoto()` in `shop/services/bloemkiezer.py` (tag `bloemkiezer_knopfoto`,
  hooguit één query per bakkerij per tien minuten, cache). Staat de cookiebalk open, dan schuift
  de knop erboven (`--bk-onder`, gezet door `bloemkiezer.js`). De keuzetegels tonen een broodfoto (`Keuze.beeld`, slug van
  het brood of recept, één query; zonder beeld de foto van het eerste aanbevolen meel), allemaal
  even groot. Na een keuze: het advies in een vak, dan "Dit meel gebruiken wij" en "Recepten" als
  tegels. Bij de eerste klik haalt
  `static/js/webshop/bloemkiezer.js` de adviezen op (`/bloemkiezer/venster/`, server-HTML,
  5 minuten cache) en toont ze in een venster; sluiten met Esc, de sluitknop of ernaast klikken.
  Zonder afhankelijkheden (Safari 14).
- Stijl `static/css/webshop/bloemkiezer.css` volgens de backoffice UI-kit, met de thema-tokens
  van de winkelpagina's en terugval op de webshop-tokens.

## Vraagpagina's
Echte vakvragen van klanten en workshopdeelnemers met het antwoord van de bakker, elk op een
eigen pagina: de kennisvragen waarbij AI-assistenten de bakkerij op 4 nov 2026 nergens noemden. Model
`shop.KennisVraag` (per tenant, unieke slug, onderwerp desem/temperatuur/bloem/bakken, producten,
bron, volgorde, gepubliceerd). Bewust los van `FaqItem` (praktische vragen over bestellen, met een
plek op de bestelpagina) en van `ProductVraag` (vragen op één productpagina).
- `/winkel/kennis/vragen/` (per onderwerp, markup `FAQPage` met elke vraag en de url van zijn
  pagina) en `/winkel/kennis/vragen/<slug>/` (antwoord als eerste alinea, de zichtbare producten
  erbij, max. vijf verwante vragen; markup `FAQPage` met één vraag en de producten als
  `mentions`; onderaan "Verder lezen" met de gepubliceerde artikelen over hetzelfde onderwerp,
  `artikelen_over`). Alleen gepubliceerde vragen; 404 zonder vragen of met het vinkje uit. In de
  winkelsitemap; een gepubliceerde vraag gaat bij het vastleggen naar IndexNow (`meld_pad`).
- Antwoord is platte tekst; een witregel begint een nieuwe alinea (`alineas`).
- Vastleggen via `zet_kennisvraag` (bijwerken op slug, producten alleen van dezelfde bakkerij
  en alleen hoofdproducten). Inlezen met `vul_kennisvragen --tenant <slug> --bestand pad|-
  [--apply]`: zonder `--apply` alleen tonen, alles of niets, `-` leest stdin zodat een
  bijgewerkte lijst zonder release ingelezen kan worden. `--bestand` is verplicht: elke
  bakkerij levert haar eigen lijst (`shop/data/kennisvragen_*.json`). Afspraak 10 nov: na elke
  workshop met opname komen nieuwe vragen erbij.
- Op de productpagina staat onder "Hiermee bakken wij" een blok "Vragen over dit product" met de
  gepubliceerde vragen die dit product noemen (`Productpagina.kennisvragen`, één query), zodat elke
  vraagpagina vanaf de producten gelinkt is.

## Artikelen
Verhalen van de bakker in de kennisrubriek, elk op een eigen pagina: het eerste is "Waarom wij
bakken met biologisch en lokaal graan" (keuze productowner 18 nov 2026: het hele verhaal in de
winkel, een korte versie met link op de eigen site). Model `shop.KennisArtikel` (per tenant,
unieke slug, titel, beschrijving max. 160 tekens, tekst, onderwerp, knoppen, volgorde,
gepubliceerd). Bewust los van `KennisVraag`: een verhaal is geen vraag met antwoord en heeft
tussenkoppen.
- `/winkel/kennis/<slug>/` (`shop/views/winkel_artikelen.py`): titel als `<title>` en `h1`, de
  beschrijving als meta description, markup `Article` met de hele tekst als `articleBody`. Alleen
  gepubliceerde artikelen; 404 voor een concept, een onbekende slug of met het vinkje uit. In de
  winkelsitemap; een gepubliceerd artikel gaat bij het vastleggen naar IndexNow (`meld_pad`).
- De route staat na de vaste kennispagina's; `bloemtypen`, `watertemperatuur`, `vragen` en
  `oogst-<jaar>` zijn als slug geweigerd (`GERESERVEERD` in `shop/services/kennisartikelen.py`).
- Tekst is platte tekst (`blokken`): een witregel begint een nieuwe alinea, een regel met `## `
  is een tussenkop. Geen HTML, dus niets te ontsmetten. Knoppen onderaan (`{"tekst", "url"}`)
  mogen alleen naar een pad op dezelfde site (`/winkel/...`); bij vastleggen geweigerd, bij tonen
  vallen andere weg.
- Artikelen met onderwerp "Bloem en meel" staan onder "Verder lezen" op de bloemtypen, de
  bloemkiezer en elke receptpagina met bloem of meel; elke vraagpagina toont de artikelen over
  haar eigen onderwerp (`artikelen_over`, `_kennis_artikelen.html`).
- Vastleggen via `zet_kennisartikel` (bijwerken op slug). Inlezen met `vul_kennisartikelen
  --tenant <slug> --bestand pad|- [--apply]`: zonder `--apply` per artikel nieuw, gelijk of
  gewijzigd (met de velden), alles of niets, twee keer draaien geeft geen dubbel artikel. De
  bakkerij levert haar eigen lijst (`shop/data/kennisartikelen_*.json`). "Biologisch" in een
  artikel is de tekst van de bakker zelf; de automatische bio-titels (`bio_claim`) gaan
  hier niet over.

## Beoordelingen
Echte sterren uit de reviewmail (`ProductRating`, één per product per bestelling, alleen van
klanten met een bestelling). `beoordeling_van` in `shop/services/productpagina.py` geeft het
gemiddelde (één decimaal) en het aantal, vanaf 3 beoordelingen (`MIN_BEOORDELINGEN`); minder is
geen gemiddelde. Op de pagina onder de naam: "★ 4,9 · 45 beoordelingen van klanten"; in de
markup hetzelfde getal als `aggregateRating`. Een product zonder prijs maar met sterren blijft
daardoor een geldig `Product`. De feedbacktekst komt nooit op de pagina: die schreef de klant aan
de bakker, niet voor publicatie. Tests: `shop/tests_services_sterren.py`.

## Verkooppunten
Zaken die ons brood verkopen of serveren (natuurwinkels, horeca, boerderijen), zodat wie zoekt
op "biologisch brood Wolvega" of "natuurwinkel Oosterwolde" ook ons vindt, en de zaak ook gevonden
wordt via ons.
- Model `customers/models_verkooppunt.py::Verkooppunt` (tenant, klant één-op-één, naam, plaats,
  soort, website, `openbaar`, `toestemming_op`). De productowner 4 nov 2026: we zetten de zaken er gewoon
  op en laten het ze weten, en vragen ze om ons op hun eigen site te noemen; `toestemming_op`
  is alleen voor wie het expliciet bevestigde. Vastleggen met
  `customers/services_verkooppunt.py::zet_verkooppunt` of het commando `zet_verkooppunt --tenant
  korenschoof --klant <id> --naam .. --plaats .. --soort .. [--website ..] [--verborgen]` (logt
  `verkooppunt_gezet`). Een kaart in de backoffice volgt later.
- `shop/services/verkooppunten.py`: `verkooppunten(tenant)` met per zaak de zichtbare
  hoofdproducten uit hun bestellingen van de laatste 120 dagen (geannuleerd, terugbetaald en
  mislukt tellen niet), `verkooppunten_voor(product)` in één query.
- `/winkel/verkooppunten/` (alleen met minstens één openbare zaak, anders 404; in de
  winkelsitemap via `kennis_in_sitemap`): per zaak naam, plaats, soort, de broden als links en
  hun eigen site. Markup
  `ItemList` met per zaak `Store`, `FoodEstablishment` of `LocalBusiness`, plaats en url.
  Introzin: `BrandKit.verkooppunten_intro` (Instellingen > Teksten), leeg = `VERKOOP_INTRO` in
  `shop/services/verkooppunten.py`, zonder plaatsnaam. Een bakkerij met eigen ophaalplek zet die
  daar zelf in (open-source-voorbereiding, 14 nov 2026).
- Productpagina: "Ook te koop bij Zonnewinkel, Westdorp · ..." (winkels en boerderijen) en
  "Op tafel bij Herberg De Wilg, Oostdorp · ..." (horeca serveert ons brood, verkoopt het niet;
  productowner 4 nov) voor elk product dat een openbare zaak de laatste 120 dagen kocht. De pagina
  "Waar je ons brood vindt" heeft dezelfde twee groepen. Een klant die alleen afneemt voor eigen
  gebruik (Tussen de Velden, voor hun clinics) is geen verkooppunt. Querybudget productpagina 26.

## Productpagina
- `/winkel/<slug>/` (`shop/views/winkel.py`, alleen HTTP) rendert
  `templates/webshop/thema/winkel_product.html` in het website-thema, met
  `static/css/webshop/winkel.css` (alleen thema-tokens, geen vaste kleuren) en
  `static/js/webshop/winkel.js` (prijs volgt de gekozen zak; zonder JavaScript stuurt een
  knop het GET-formulier). Achter `Tenant.winkelpaginas_aan` (standaard uit).
- De inhoud komt uit `shop/services/productpagina.py::bouw_productpagina` (één bron per feit):
  zakken (varianten met prijs via `winkelprijs` en prijs per kg), herkomst uit het
  leveranciersprofiel, bio-regel en keuringsblok alleen als de leverancier en de bakkerij
  allebei een geldig certificaat hebben, kenmerken, analyses, vragen, recepten en de
  T-typentabel (bij meel, met de eigen T-waarde gemarkeerd).
- `?gewicht=5kg` loopt via `WinkelVariantForm` (`shop/forms_winkel.py`); een onbekende of
  ongeldige waarde valt terug op de eerste zak. De canonical heeft geen querystring.
- Statussen: tenantvinkje uit, onbekende slug of een product van een andere tenant = 404;
  gearchiveerd, inactief, alleen-kassa of buiten de zichtbare periode = 410; alleen in
  verborgen categorieen = 404; alleen voor zakelijke klanten (`alleen_zakelijk`: een
  beschikbare prijs in een andere prijscategorie, niet in de standaard, ook niet via een
  variant; zelfde regel als de webshop) = 404 en geen 301 vanaf het oude adres (3 nov,
  de productowner: "zichtbaar voor alle klanten behalve retail", bv. broodzakken). Zonder enige
  beschikbare prijs: "Nu niet leverbaar", geen knop. Elk blok valt weg
  zonder gegevens.
- De knop "In het mandje" gaat naar `/bestellen/start/?product=<id>` (postdeur, zie
  `docs/features/twee-deuren.md`).
- Querybudget: 26 per pagina (sinds 4 nov 2026 één voor de sterren en één voor de verkooppunten), waarvan 7 uit het thema (tenant, onderhoud, header, footer,
  menu), 13 voor de pagina, 2 voor "Uit hetzelfde schap" en 2 voor het verzendbeleid; vastgepind in `shop/tests_winkelpagina.py`. Het plan mikte op 8
  voor de pagina; analyses, certificaten, recepten en de zichtbaarheidscheck kosten elk een
  query.
- Render-check 2 nov 2026 (headless Chrome, testgegevens, 1280 px en 375 px) naast de
  akkoord-mockup: zelfde opbouw. Op 375 px staan naam, herkomst, bio, zakkeuze, prijs en knop
  boven de vouw; de foto staat daar onder.
- Aanzetten en auteur: Instellingen > Bestelproces, kaart "Winkelweergave": "Eigen pagina per
  product" (`Tenant.winkelpaginas_aan`) en "Geschreven door" (`Tenant.winkelpaginas_auteur`,
  bijv. "Jan Jansen, bakker"; geen HTML-tekens). Wijzigingen staan in het activiteitenlog
  van de tab. Met een auteur toont elke productpagina "Geschreven door ..., <bakkerij>." onder
  de knop; zonder auteur valt de regel weg.

## Overzicht
- `/winkel/` (`winkel_overzicht`): per zichtbare categorie de eerste vier producten als kaart,
  met een link "Alles in <categorie>". Lege winkel: "Hier staat nu niets." Markup: een
  `CollectionPage` met de categorieën als `ItemList` plus kruimelpad
  (`shop/seo_winkel.py: winkeloverzicht_jsonld`); de metabeschrijving noemt de eerste vier
  categorieën (`overzicht_beschrijving`).
- `/winkel/<slug>/` (`winkel_adres`): eerst een product met die slug, anders een categorie met
  die slug (een productslug wint bij een botsing). Categoriepagina: alle producten van de
  categorie, 24 per pagina (`?pagina=` via `WinkelPaginaForm`; ongeldig = pagina 1), met
  `rel=prev/next`. Een verborgen of inactieve categorie geeft 404.
- Service `shop/services/winkeloverzicht.py`: `zichtbare_producten` (hoofdproduct met slug,
  actief, niet gearchiveerd, niet alleen-kassa, niet `alleen_zakelijk`,
  `visible_for_customer`; ook de bron voor sitemap, categorie en "Uit hetzelfde schap"),
  `zichtbare_categorieen`, `kaarten` (foto via `image_small_url`, korte tekst en de
  laagste prijs, "vanaf" bij meer zakken; zelfde `winkelprijs` als de productpagina),
  `overzicht` en `categoriepagina`.
- Kaarten: drie per rij, twee onder 640 px (`static/css/webshop/winkel.css`). De kruimels van
  de productpagina linken nu naar `/winkel/` en de categorie.
- Querybudget: categoriepagina 15, overzicht 14 (elk 7 uit het thema), onafhankelijk van het
  aantal producten; vastgepind in `shop/tests_services_winkeloverzicht.py`.
- "Uit hetzelfde schap" onder de productpagina: drie andere zichtbare producten uit de eerste
  categorie (`winkeloverzicht.verwant`), als dezelfde kaart als op de categoriepagina.
- Herkomstregel ("Landgoud, Kloosterburen") en bronregel van een analyse worden in de service
  opgebouwd (`herkomst_regel`, `bron_regel`), niet in de template: de opmaakhook zet
  templatetekst over meerdere regels en dat gaf een spatie voor de komma.

## Op het bestel-domein
- ADR-0016: een bestelmodule-winkel kan de pagina's op het bestel-domein zetten, in het jasje
  van de webshop. Schakelaar per tenant `winkel_op_hoofddomein` (Django-admin, platformbeheer;
  default aan = proxy-gedrag hieronder). Uit: `publiek_domein()` is leeg, dus canonical, feed,
  sitemap, IndexNow en robots.txt staan op het bestel-domein en er is geen 301 of
  proxy-herschrijving meer. robots.txt van het bestel-domein noemt dan naast `/sitemap.xml` ook
  `/winkel/sitemap.xml` (`shop/views/seo.py`); dat geldt voor elke tenant met winkelpagina's op
  het webshopdomein. Migratie `core/0091`. Tests: `shop/tests_winkel_op_bestel_domein.py`.
- Jasje: op het webshopdomein het webshopjasje (`webshop/base.html`: kop met zoekbalk, vast
  mandje, voet); via de proxy het thema-jasje. Eén regel op `publiek_domein()`, geen eigen vlag
  (`shop/services/winkel_jasje.py`). Productpagina: `webshop/winkel/product.html` met
  `_zoekkop.html` (categorie en zoeken gaan naar `/assortiment/?categorie=` of `?zoek=`) en
  `_kaart.html`; het verhaal eronder is gedeeld met het thema (`webshop/winkel/_product_meer.html`).
  Opmaak `static/webshop/css/pages/_winkelpagina.css`, alleen webshoptokens.
- Overzicht en categorie zien er op het webshopdomein uit als het assortiment (9 nov 2026; eerst
  stond alleen het jasje om de thema-inhoud, terwijl de mockup het schap toonde):
  `webshop/winkel/overzicht.html` heeft per categorie de schuifrij van "Alle producten"
  (`.winkel-rij`, pijltjes via `winkel-overzicht.js` en `WinkelRijen.rijInit`, alle producten:
  `overzicht(tenant, per_rij=None)`), `webshop/winkel/categorie.html` het blok met raster
  (`.winkel-blok`). Overal, ook "Uit hetzelfde schap", dezelfde kaart als het assortiment
  (`webshop/winkel/_kaart.html`, stijl `.winkel .card` uit `_winkel.css`): zachte afbreekpunten
  (`Kaart.naam_afbreek`), kiloprijs (`Kaart.kilo`), biologo, "Vanaf" alleen bij verschillende
  prijzen en "Kies" bij meer zakken, anders "Bekijk". Server-gerenderd als link naar de
  productpagina, dus alle productlinks staan in de HTML.
- De bloemkiezer (overzicht en keuze) toont in het jasje ook de zoekbalk, het kruimelpad
  (`.winkel-kruimel`) en het lichte paneel (`.winkel-blok`) van het assortiment, met dezelfde
  template (`{% if basis %}`); via de proxy blijft de thema-opmaak (9 nov 2026).
- De overige winkelpagina's (kennis, bloemkiezer, recept, verkooppunten)
  houden hun template en kiezen hun basis: `{% extends basis|default:"webshop/thema/base.html" %}`.
  Op het webshopdomein geeft de view `basis = webshop/winkel/basis.html` (kop, mandje, mandbalk,
  voet); die laadt van het thema alleen de kleurvariabelen (`/branding/thema.css`), niet de
  website-opmaak (`thema.css`).
- Quick view in het assortiment: "Alles over dit product" naar de winkelpagina
  (`winkel_url` in de catalogus-API, `api/serializers/webshop_catalog.py`). Alleen bij producten
  die echt een pagina hebben (`winkelpagina_ids()` in `shop/services/winkeloverzicht.py`, één
  query per verzoek, zelfde regel als `zichtbare_producten`), absoluut op het domein waar de
  pagina staat (geen 301 die een browser onthoudt). De vrije link `meer_info_url` van de bakker
  staat er gewoon naast.
- Omschakelen en terugzetten zonder lus: zie ADR-0016 punt 5 (volgorde, 301 met een uur
  browsercache, proxyverzoek met schakelaar uit gaat met een 301 naar het bestel-domein).
- "In het mandje" op de pagina zelf (`static/js/webshop/winkel-product.js`): de knop is de
  bestellink; met JavaScript gaat de gekozen zak direct in hetzelfde mandje als het assortiment
  (`mandje-toevoegen.js`), met het product uit `/api/products/` (zelfde prijs en voorraad). De
  link blijft de route als het product of de zak niet in de catalogus staat, op is, opties heeft
  of een boeking is. Browsertest `tests-browser/unit/winkel-product.spec.js`.
- Vers brood met "Eerst de dag vragen" (`data-dag-eerst`) krijgt het dagvenster
  (`static/js/webshop/winkel-dagvenster.js`, de productowner 8 nov): per afhaalpunt de eerstvolgende vier
  dagen en "Andere dag kiezen" met een maandkalender tot zo ver als de webshop dagen aanbiedt.
  De dagen komen uit `/api/available-dates/` met het mandje plus dit brood, dus gesloten dagen,
  dagen waarop iets uit het mandje niet kan en volle dagen vallen af. Na de keuze toetst de
  catalogus van die dag (`/api/products/?date=`) de voorraad; de dag gaat als
  `checkout_preselect` mee zoals de datumbalk hem bewaart, en een eerder gekozen dag die nog
  geldt wordt hergebruikt (geen venster). Wie het venster krijgt bepaalt
  `dagvenster_aan()` (`shop/services/winkel_jasje.py`): particulier, afhalen mogelijk, winkel
  open, geen demo-rondleiding. Anders blijft de link via de deur Brood naar dag en afhaalpunt.
  Browsertest `tests-browser/unit/winkel-dagvenster.spec.js`.
- De website stuurt `/winkel/*` met een 301 naar hetzelfde pad op het bestel-domein
  (de eigen website-repo, `Caddyfile`). Terugweg: schakelaar aan en proxy terug.

## Proxy
- De terugweg sinds ADR-0016; standaard zolang `winkel_op_hoofddomein` aan staat.
- Bij een bestelmodule-winkel horen de pagina's op het hoofddomein (ADR-0015):
  `shop/services/winkel_toegang.py`. `publiek_domein(tenant)` is `tenant.domain` bij
  `hosting_mode == "module"` met een geverifieerd domein, anders leeg (dan gewoon op het
  webshopdomein).
- De website stuurt `/winkel/` naar de private cadeaugateway (`Caddyfile`, `:8090`,
  `@winkel_routes`: GET en HEAD, geen cookies, geen bezoeker-IP). Die zet
  `X-Website-Proxy: <WINKEL_PROXY_TOKEN>` (SOPS van MadeFlow, ook in de Caddy-omgeving); zonder
  token 404. De publieke ingang verwijdert een binnenkomende `X-Website-Proxy`. Tests:
  `tests/test_gift_gateway_config.py`. Zonder geldige header op het bestel-domein: 301 naar
  hetzelfde pad op het hoofddomein. Zonder ingesteld geheim: altijd 301 (fail-closed).
  Een request die rechtstreeks op het hoofddomein binnenkomt, wordt gewoon geserveerd.
- Canonical en og:url staan altijd op het publieke domein (`canonieke_basis`).
- Via de proxy staat de pagina op het hoofddomein, maar assets, media, bestellen en inloggen
  bestaan alleen op het bestel-domein. `klaar_voor_proxy` maakt daarom in de HTML elke lokale
  `href`, `src` en `action` absoluut op `https://<bestel-domein>`, behalve `/` (de homepage
  van de website) en `/winkel/...`. De CSP krijgt het bestel-domein naast `'self'`
  (`proxy_csp`); `CSPMiddleware` laat een door de view gezette CSP staan. Alleen bij een
  geldige header; een gewone request blijft ongewijzigd. De foutbaken van de webshop
  (`/api/js-errors/`) werkt via de proxy niet; bewust zo gelaten.
- Oude adressen: met het vinkje aan gaat `/product/<id>/` met een 301 naar
  `/winkel/<slug>/` op het publieke domein; bij een variant naar de pagina van de ouder. Zonder
  vinkje blijft het oude gedrag (crawlerpagina en doorverwijzing naar het assortiment).
- De productsitemap van het bestel-domein (`shop/sitemaps.py::ProductSitemap`) is leeg zodra
  het vinkje aan staat: `/product/<id>/` stuurt dan door en hoort niet in een sitemap; de
  winkelsitemap noemt de producten (3 nov, na de livegang 335 doorverwijzingen gezien).

## Markup
- Een product zonder enige prijs (nu niet leverbaar, of een gratis recept zonder receptinhoud)
  krijgt geen `Product`/`ProductGroup`, alleen de `BreadcrumbList`: Google keurt een Product
  zonder offers af als kritieke fout (Search Console, 4 nov 2026).
- `shop/seo_winkel.py::winkel_product_jsonld` maakt uit dezelfde `Productpagina` als de
  zichtbare pagina één JSON-LD met `@graph`: een `ProductGroup` (naam, url, merk = bakkerij,
  `productGroupID`, beschrijving, foto, `variesBy` gewicht, `countryOfOrigin` NL bij
  NL-landbouw, kenmerken als `additionalProperty`) met per zak een `Product` in `hasVariant`
  (eigen url `?gewicht=`, sku, gewicht in gram en een `Offer`), plus een `BreadcrumbList`.
  Eén zak = een gewoon `Product` met één `Offer`; zonder prijs geen `Offer`.
- `shop/seo.py::offer_jsonld` is de enige bouwer van een `Offer` (ook voor de oude
  crawlerpagina): prijs incl. btw uit `winkelprijs`, beschikbaarheid, conditie nieuw, en bij een
  gewicht een `UnitPriceSpecification` per kilo. Nooit `AggregateOffer` (merchant listings
  vereisen `Offer`).
- Voorbestelling (sinds 9 nov 2026, de productowner "2a" bij de kerststollen): ligt de eerste besteldag
  (`available_from`) van het product of de zak nog in de toekomst, dan wordt de `Offer`
  `PreOrder` met `availabilityStarts` (de laatste van de twee startdatums,
  `shop/seo.py::voorbestelbaar_vanaf`). Zo zegt Google niet "op voorraad" terwijl de klant nog
  geen dag kan kiezen. Niet actief = `OutOfStock`, ook met een startdatum.
- Bewust niet: `hasCertification` voor bio (Google gebruikt dat alleen voor energielabels) en
  `FAQPage` (geen rich result meer).
- Verzend- en retourbeleid op de `Offer` van elke zak die per post kan (niet op `Organization`
  zoals het plan zei: per zak klopt het bedrag, want brievenbuspakje of pakket hangt van de zak
  af). `shop/services/winkelverzending.py`: `laad_verzendbeleid` leest de verzendproducten in
  twee queries (zelfde keuze en rekenwijze als `verzendproduct_voor` en
  `shipping_fee_for_display`), `Verzendbeleid.kosten` past de rekenregel van de checkout
  (`bepaal_verzending`) toe op één zak, met de drempel voor gratis verzending.
  Elke zak in `hasVariant` krijgt de omschrijving van het product mee (Search Console keurt
  elke zak apart, "Missing field description", 9 nov 2026).
  `OfferShippingDetails` naar NL, met `deliveryTime` (sinds 9 nov 2026, Search Console meldde
  het ontbrekende veld): tijd tot verzending = de besteltermijn van de checkout
  (`get_effective_cutoff`, of de langere termijn van het product) tot één dag meer, onderweg 1
  tot 2 werkdagen (PostNL, de productowner "1a"), werkdagen = `tenant.verzenddagen`
  (`Verzendbeleid.levertijd`); `MerchantReturnPolicy`: 14 dagen bedenktijd, per post, de
  klant betaalt de terugzending (het tarief van het retourlabel, anders "voor rekening van de
  klant"). Besluit productowner 3 nov ("1a 2a"): vanaf 4,25 brievenbuspakje, 8,95 pakket, retourlabel
  8,95; geopende levensmiddelen en vers brood vallen buiten de bedenktijd (voorwaarden). Niet per
  post (`niet_per_post`, vers brood en gebak): `OfferShippingDetails` met `doesNotShip` en
  `MerchantReturnPolicy` `MerchantReturnNotPermitted` (voorwaarden art. 5a), sinds 20 nov 2026:
  Search Console meldde voor die 15 producten "Missing field shippingDetails /
  hasMerchantReturnPolicy" (13 nov).
- Recept: een deel zonder kop (de tijdlijn bovenaan "desem opstarten") krijgt als
  `HowToSection`-naam de titel van het recept (Search Console, 19 nov 2026: "Missing field name
  (in recipeInstructions)").
- Tests (`shop/tests_seo_winkel.py`) leggen pagina- en markupprijs naast elkaar en bewijzen dat
  tekst niet uit het script-blok kan breken. De Rich Results Test draait op de feature-server.

## Feed
- `/winkel/feed.xml` (`shop/views/winkel.py::winkel_feed`, `shop/services/winkelfeed.py`): RSS
  2.0 met de `g:`-velden van Google en Microsoft Merchant Center. Zelfde regels als de pagina's:
  404 met het vinkje uit, op het bestel-domein zonder proxyheader een 301 naar het hoofddomein.
- Eén regel per zak van een zichtbaar product (`zichtbare_producten`) dat per post kan, een
  prijs boven nul heeft en een echte foto (geen placeholder; Merchant Center keurt die af).
  Prijs en prijs per kilo uit `zak_van` (dezelfde regel als de pagina, een test legt ze naast
  elkaar), `item_group_id` bij meer zakken, `link` naar `?gewicht=`, foto op het bestel-domein,
  `unit_pricing_measure` in gram met basis 1 kg, `shipping` met het bedrag van
  `Verzendbeleid.kosten`, `google_product_category` per productsoort (`soort_van`),
  `identifier_exists` no, merk = de bakkerij.
- Ligt de eerste besteldag nog in de toekomst (`voorbestelbaar_vanaf`, zelfde regel als de
  markup), dan `availability` preorder met `availability_date` (begin van die dag, ISO 8601 met
  de tijdzone van de site); anders in_stock.
- Titel: productnaam plus de zak als die er niet al in staat, met "Bio" vooraan alleen als de
  leverancier en de bakkerij vandaag een geldig certificaat hebben (één query voor alle
  producten). De naam blijft ongewijzigd achter "Bio": "Bio Colombia Cafeïnevrij".
- Vast aantal queries (13), ongeacht het aantal producten; vastgepind in
  `shop/tests_services_winkelfeed.py`. Het retourbeleid staat in Merchant Center zelf (de productowner).

## Sitemap
- `/winkel/sitemap.xml` (`shop/sitemaps_winkel.py`): het overzicht, de zichtbare categorieen en
  de zichtbare producten, met absolute adressen op het publieke domein. Zelfde proxyregel als de
  pagina's; met het vinkje uit 404.
- Daarnaast de kennispagina's (`kennis_in_sitemap`): bloemtypen, oogstjaren, rekenhulp,
  verkooppunten, bloemkiezer en, als er gepubliceerde vragen zijn, het vragenoverzicht en elke
  vraagpagina (`slugs_in_sitemap`), en elk gepubliceerd artikel (`kennisartikelen.slugs_in_sitemap`).
- `lastmod` per product = de laatste `updated_at` van het product, zijn zakken en hun prijzen
  (`laatste_wijziging`). Voorraadmutaties raken die velden niet, dus een verkoop geeft geen
  nieuwe datum. Overzicht en categorieen hebben geen `lastmod`.
- De sitemap van de website van de bakkerij verwijst ernaar (stap Caddy, de eigen website-repo).

## IndexNow
- Een opgeslagen product (niet bij alleen `houd_voorraad`, `webshop_order`, `display_order` of
  ratings) of een opgeslagen prijs zet de winkelpagina van het product (bij een zak: van de
  ouder) in de wachtrij `shop.IndexNowMelding`, pas na de commit en één rij per adres
  (`shop/receivers.py`, `shop/services/indexnow.py::meld`). Alleen met `INDEXNOW_KEY` en het
  vinkje aan.
- Cron `ping_indexnow` (elk uur op :07, `scripts/crontab`; tot 24 nov 2026 elke minuut) stuurt per bakkerij alle adressen in één
  verzoek naar `api.indexnow.org` met host, sleutel en `keyLocation`
  `/winkel/indexnow.txt` (de view geeft de sleutel als platte tekst). Bij 200 of 202 gaat de
  wachtrij leeg; bij een fout of time-out blijft hij staan voor de volgende minuut en komt er
  een waarschuwing in de log. Meldingen ouder dan 7 dagen vervallen. Elk adres gaat mee op de
  basis van nu (`op_huidige_basis`, zonder dubbele): een melding met het oude host van vóór een
  domeinwissel liet IndexNow anders het hele verzoek weigeren (422), tot 7 dagen (9 nov 2026).
- Bing, Yandex en andere IndexNow-deelnemers delen de melding; Google doet niet mee en leest de
  sitemap.
- Instellen: `INDEXNOW_KEY` in SOPS (feature en prod), samen met het proxygeheim.
  De cron ziet de sleutel alleen via de whitelist in `entrypoint.cron.sh`; zonder die regel
  stopt `ping_indexnow` stil en vervalt de wachtrij (gevonden 5 nov 2026).
