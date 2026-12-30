# Nieuw ingrediënt in het receptscherm (modal)

Status: in aanbouw (branch `feature-nieuw-ingredient-modal`). Plan: `docs/plans/PLAN_NIEUW_INGREDIENT_MODAL.md`.
Mockup en besluiten van de productowner (6 dec 2026): `~/madeflow-mockups/nieuw-ingredient.html`.

## Wat het doet

Typt de bakker in een receptregel een naam die niet bestaat, dan vraagt een modal "Nieuw ingrediënt" wat het is,
in plaats van het stil aan te maken: bedoel-je (tot drie bestaande ingrediënten), soort (zes zoals de code) met
rekenuitleg, allergenen eenmaal bevestigen, voeding uit een exacte NEVO-treffer of "Vul ik later aan", prijs per kg
optioneel.

## Backend (C1)

- `Ingredient.allergenen_onbevestigd` (migratie recipes 0047, default False): True na een stille aanmaak
  (`get_or_create_ingredient`: import, AI-recept, receptproef, pakbon) en na de modal zonder bevestiging;
  False zodra de bakker de allergenen bevestigt of "bevat geen allergenen" kiest. Bestaande ingrediënten blijven False.
- `GET /recipes/api/ingredients/voorstel/?name=` (`recipes/services/ingredient_voorstel.py`): alleen lezen.
  Geeft `bestaat` (exacte naam), `bedoel_lijst` (tot drie actieve ingrediënten, `bedoel_suggesties`: eerst zelfde naam
  na weglaten van spaties, streepjes, hoofdletters en -en/-s, dan tikfout (difflib >= 0,8), dan 'zit erin of bevat het'
  vanaf 4 letters; klikronde productowner 8 dec 2026) en `bedoel` (de eerste daarvan), met id, naam, soort, allergenen en prijs zodat het scherm de regel meteen koppelt (zonder soort telt bloem niet als meel),
  `gearchiveerd` (een gearchiveerd ingrediënt met exact deze naam: bezet, geen suggestie),
  soort + `category_herkend`, sterke `allergens`, zwakke gok als ja/nee-`vragen`, en `nevo` (alleen exacte treffer).
- `POST /recipes/api/ingredients/create/` geeft bij een gearchiveerde naamgenoot een 400 ("Er is een gearchiveerd
  ingrediënt met de naam X. Kies een andere naam.") in plaats van stil het gearchiveerde ingrediënt. Krijgt `allergens_bevestigd`, `allergen_free`, `categorie_gekozen`,
  `auto_allergenen` en `auto_voeding`; de update-API krijgt `allergens_bevestigd`.
- Bevestigen kan alleen met allergenen of "bevat geen allergenen"; een wijziging van allergenen of allergen_free
  bevestigt ook. Alle wijzigingen staan in het ingrediëntenspoor (`allergenen_onbevestigd`).
- `allergens_bevestigd` false (de modal met een open vraag, knop "Toevoegen, allergenen nog open") bevestigt
  nooit, ook niet met "bevat geen allergenen" of een wijziging: het ingrediënt blijft op Aandacht nodig (koude
  blik 8 dec 2026, punt 3). Zonder het veld (ingrediëntenpagina, import) geldt de regel hierboven.
- Aanvullen toont dezelfde open vragen als aanmaken: het voorstel van een bestaand ingrediënt draagt
  `vragen` (melk en soja bij couverture). Bevestigen kan pas als ze beantwoord zijn; met open vragen
  heet de knop "Opslaan, allergenen nog open". Een bevestigd ingrediënt opent met de vragen
  beantwoord. Een onbevestigd ingrediënt staat in de lijst en het QuickView-paneel als "Nog
  bevestigen", nooit als "Vrij" of "Allergeenvrij" (klikproef 9 dec 2026, ronde 2). Na opslaan of
  aanmaken nemen lijst en paneel `allergenen_onbevestigd` uit het antwoord over, zonder herladen
  (koude blik d89dfcc32, L1).
  De balk "Allergenen x/y" op de ingrediëntenpagina telt alleen bevestigde allergenen (bakkersproef 9 dec).
- Zekere allergenen uit de naam (`STERKE_AANVULLING`: notenmix, notenmengsel, studentenhaver -> noten)
  vallen nooit weg: aanmaken vult ze aan (ook via pakbon of recept), het voorstel van een bestaand
  ingrediënt draagt ze en Aanvullen zet ze aan bij een onbevestigd ingrediënt. Bevestigen zonder dat
  allergeen weigert de server ("Notenmix bevat zeker noten. Kies dat allergeen om te bevestigen."),
  aanmaken met "bevat geen allergenen" blijft onbevestigd en de bulk "allergeenvrij" slaat zo'n
  ingrediënt over (koude blik d89dfcc32, M1). De melding staat in `ingredient_voorstel.melding_zeker_ontbreekt`
  (schermcode: alleen daar mogen de vertaalde allergeennamen).
  Het voorstel geeft die zekere allergenen als `zeker`; in de modal staan ze aan en zijn ze niet uit te
  vinken, ook niet bij "Opslaan, allergenen nog open" (klikproef 9 dec 2026, ronde 4).
  De server weigert elke wijziging die een zeker allergeen weghaalt of "bevat geen allergenen" zet
  (ook QuickView → Bewerken, de kale API en een andere naam), met de melding "… bevat zeker …".
  Dezelfde lijst opnieuw meesturen (alleen een prijs wijzigen) blijft kunnen (bakkersproef 9 dec, R1).
  Aanmaken met zelf gekozen allergenen vult een zeker allergeen ook aan (Notenmix met alleen Pinda
  krijgt Noten erbij, onbevestigd); "bevat geen allergenen" gaat dan uit (koude blik 9453906d4, middel 5).

## Aandacht nodig en receptmelding (C2)

- Ingrediëntenpagina: een ingrediënt in gebruik met `allergenen_onbevestigd` telt mee voor Aandacht nodig en toont
  "allergenen bevestigen" in de reden. `?tab=aandacht` opent die tab direct.
- Het detail-antwoord van een recept heeft `ingredients_aanvullen` (hele receptboom, id, naam, wat openstaat:
  allergenen, voeding, prijs). Het scherm toont boven de boom "N ingrediënten nog aanvullen: namen" met een link naar
  Aandacht nodig. Alleen onbevestigde (nieuwe) ingrediënten tellen mee; oude ingrediënten zonder prijs of voeding
  blijven buiten deze melding.
- Aandacht nodig (teken en tab, sinds 7 dec 2026, proef als Ruben M5, keuze productowner b): een ingrediënt in gebruik
  waarvan de allergenen leeg of onbevestigd zijn, of de prijs ontbreekt. Voedingswaarden tellen niet mee; die staan
  als grijze tekst "voedingswaarden nog invullen" in de rij. Server (`list_detail._heeft_aandacht_nodig`) en scherm
  (`ingredient-manager.js` `needsAttention`, `voedingOntbreekt`) volgen dezelfde regel. Het teken is het scheve
  MadeFlow-vakje met stip uit de mails (`static/img/email/status-warning.png`), geen driehoek
  (`tests-browser/unit/ingredienten-aandacht.spec.js`).

## De modal (C3)

- `static/js/nieuw-ingredient-modal.js`: klassiek script, `window.NieuwIngredientModal.open({naam, voorstel})` of
  `open({modus:'aanvullen', ingredient})`; belofte met het API-antwoord of null. Frame `bo-modal-overlay`/`-card`,
  eigen stijl `nieuw-ingredient-modal.css`; tot 600px volledig scherm. Alle tekst via textContent.
- Volgorde: bedoel-je (de suggesties als knoppen, de eerste met focus zodat Enter hem kiest; "Nee, nieuw: <naam>"
  gaat verder; bij een gearchiveerde naam alleen "Andere naam typen"), soort (zes, met uitleg wat het voor het rekenen betekent),
  allergenen (herkend uit de naam, zwakke gok als ja/nee; een allergeen aanklikken, een vraag beantwoorden of "Bevat
  geen allergenen" is bevestigen, zonder tweede knop (klikronde productowner 8 dec 2026); alleen een ongemoeid herkend
  voorstel vraagt "Allergenen kloppen"),
  voeding (exacte NEVO-treffer of "Vul ik later aan"), prijs per kg optioneel.
- Toevoegen zonder bevestigde allergenen mag; de knop heet dan "Toevoegen, allergenen nog open".
- Receptscherm (`aanvullen.js`, `nieuwIngredientMixin`): Enter, Tab of het verlaten van de naam roept het voorstel aan;
  bestaat de naam, dan niets. Na een keuze in het venster staat de cursor op het gewicht van die regel (`_focusGram`). Annuleren maakt niets aan, de tekst blijft staan en de vraag komt terug bij Enter, bij het
  verlaten van de regel en vóór opslaan (`saveAll`, `saveStructure`, `saveNew`). Ook een getypte naam op een regel die al een ingrediënt had telt (de server kiest bij opslaan op naam); bestaat de naam exact, dan blijft het stil. Geen antwoord van de server geeft het
  oude gedrag (de server maakt aan bij opslaan).
- Ingrediëntenpagina (laadt `bo-modal.css` voor het modal-frame; zonder dat staat de modal onderaan de pagina): knop Aanvullen op onbevestigde rijen en in het QuickView-paneel, zelfde modal in modus aanvullen.
- Import, AI-recept, receptproef en pakbon maken aan zoals voorheen en krijgen geen modal; hun ingrediënten staan
  op onbevestigd en dus op Aandacht nodig.

## Test

`recipes/tests/test_services_ingredient_modal.py`, `test_services_ingredient_voorstel.py`, `test_serializers_ingredient_modal.py`, `test_ingredient_aanvullen.py`; browser: `tests-browser/unit/nieuw-ingredient-modal.spec.js` en `nieuw-ingredient-receptscherm.spec.js` (`npm run test:browser:unit`).

## Koude blik ecee1cee7 (6 dec 2026)

- **M1:** `allergenen_onbevestigd` gaat alleen uit bij "Allergenen kloppen" of een echte wijziging
  van de lijst of van "bevat geen allergenen" (`ingredient_crud._allergenen_gewijzigd`). QuickView
  en de modal sturen de lijst bij elke opslag mee; dezelfde lijst bevestigt niets.
- **M2:** opslaan naar een proef (`versies.js` `saveAll`, `maakProefEnBewaar`) loopt eerst langs de
  modal voor nieuwe namen, net als live opslaan; Annuleren slaat niets op
  (`tests-browser/unit/recipe-proef-nieuwe-naam.spec.js`).
