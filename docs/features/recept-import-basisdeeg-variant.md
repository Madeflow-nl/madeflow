# Recept-import: "variant van bestaand deeg" als basisdeeg-koppeling

**Status**: gebouwd (C1-C8) op `feature-import-basisdeeg-variant`, nog niet gedeployd (plan `docs/plans/PLAN_IMPORT_BASISDEEG_VARIANT.md`, commitplan `docs/commitplan/import_basisdeeg_variant/`). Open: live render-check + deploy.
**Aanleiding**: bereidingsoverzicht toonde "losse recepten" bij Korenschoof (Pain aux Germe naast Liberté), terwijl het hetzelfde deeg met een extra is.

> R13a (8 dec 2026): de actie "Koppel aan bestaand deeg" in het receptscherm loopt via
> `pas_toe` en `basisdeeg_plan.plan_koppelen` (melding vooraf); de import zelf niet (R11b, R15).

## Probleem

Bakkerijen werken vaak met varianten op één basisdeeg: een brood is "hetzelfde deeg + iets extra's"
(Pain aux Germe = Liberté-deeg + een Soaker). Er zijn twee invoerpaden die zo'n variant moeten
vastleggen, en ze deden het ongelijk:

- De **handmatige wizard-editor** doet het al goed: "Gebaseerd op bestaand recept -> Als basisdeeg
  (wrapper)" stuurt `{role:'basisdeeg', child_recipe_id, is_main_dough_ingredient:true}`
  (`static/js/sheets/common/io.js:209-214`) en landt op `create_recipe_with_components`. Het nieuwe
  recept krijgt 0 eigen basis-ingredienten; de engine leest ze via FK uit het gekoppelde basisdeeg
  en schaalt ze mee.
- De **AI-recept-import** wijkt af: hij herkent de containment-match wel, maar gooit juist de
  hoofddeeg-pairing weg en slaat het deeg een tweede keer los op. Resultaat: een dubbel-opgeslagen
  deeg dat nergens als "variant van X" herkenbaar is.

De import is daarmee het enige pad dat een andere datavorm produceert voor exact hetzelfde concept.

## Het "root-match-weggooien"-mechanisme

`recipes/services/recipe_import/structure_match.py:398` (`dough_links()`) levert de naam->recept-id
paren voor gedeelde sublagen, maar filtert bewust de root-pairing eruit:

```python
if imp_node is not imp and exi_node.recipe_id is not None
```

Die `imp_node is not imp`-conditie laat alleen de sublagen (voordeeg/desem) door en gooit precies de
hoofddeeg-match weg. Daardoor weet `confirm` niet dat het geïmporteerde recept een variant van een
bestaand deeg is, en bouwt het een eigen, los hoofddeeg in plaats van een basisdeeg-koppeling.

## Oplossing (twee sporen)

**Spoor 1 - import-convergentie.** De import laten ophouden de root-match weg te gooien, zodat
bevestigen van "dit recept = bestaand deeg + extra" dezelfde basisdeeg-koppeling produceert als de
handmatige wizard:

- `structure_match` geeft een vol contract terug: de basisdeeg-target (root-recept-id), de gedekte
  sublagen, en de echte extra's (de drie sets bestaan al als `pairs` / `matched_import` /
  `extra_components`).
- Een gedeeld helper-modul (`recipes/services/recipe_import/basisdeeg_takeover.py`) zet dat contract
  om; review (`take_over_dough`) slaat de target in `raw` op, en `confirm` bouwt op het create-pad
  één `ComponentInput(child_recipe_id=<bestaand deeg>, role="basisdeeg")` als **rest-gewicht**
  (percentage/grammen `None`) en dropt alles wat het basisdeeg al levert.
- De `take_over_dough`-knop neemt voortaan het héle deeg over als variant (was: alleen de gedeelde
  sublagen). Dat zwakke pad veroorzaakte juist de losse-recepten-bug en verdwijnt.

**Spoor 2 - in-place reparatie.** Een editor-actie "variant van bestaand deeg" die de bestaande,
volledig geteste maar nergens aangeroepen service `link_basisdeeg` / `ontkoppel_basisdeeg`
(`recipes/services/recipe_basisdeeg.py:31-134`) aan een endpoint + UI-knop hangt. Daarmee is een
al-opgeslagen duplicaat-deeg achteraf om te koppelen zonder her-upload, en bestaande rommel in de
tenant-base te repareren.

- **Endpoints** (COMMIT_7): `POST /recipes/api/recipes/<id>/link-basisdeeg/` en
  `.../ontkoppel-basisdeeg/` (`recipes/views/recipe_basisdeeg_view.py`, geregistreerd in
  `recipes/urls.py`). Buitendeur = `BasisdeegLinkSerializer`
  (`recipes/serializers/recipe_crud.py`): `source_recipe_id` + `mode` (`rest_gewicht` default /
  `percentage`) + cross-field-validatie; service = fail-closed vangnet (ADR-0002). Function-views met
  `@login_required` + `@role_required(ROLE_BAKER)` + `@ratelimit` (volgt het recept-domein; geen DRF
  `APIView`). De service-signatuur is verbreed naar `component_percentage: Decimal | None` zodat de
  buitendeur rest-gewicht (pct=None) kan meegeven. Tests: `recipes/tests/test_basisdeeg_endpoint.py`
  (16: link/ontkoppel, al-basisdeeg/circulair/zelf → 400, cross-tenant → 404, anoniem geweigerd,
  reconciliatie behouden) + `recipes/tests/tests_serializers.py` (`BasisdeegLinkSerializerTests`).
- **Editor-UI** (COMMIT_8, in Fase 2 recept-detail verhuisd): twee menu-items in het Meer-menu
  van het recept-detail-scherm. Staat-afhankelijk: géén basisdeeg → "Variant maken" opent een
  bron-zoeker-modal (`templates/recipes/detail/_variant_modal.html` op het gedeelde
  bo-modal-frame, hergebruikt de autocomplete) → link in rest-gewicht-modus; wél basisdeeg →
  "Ontkoppel basisdeeg" via een bevestig-dialoog. Logica in
  `static/js/sheets/common/basisdeeg_actions.js` (mixin op de component-data); roept alleen de
  endpoints aan via `apiPost`, geen reken-/structuurlogica in JS. Een bestaand basisdeeg wordt
  als Hoofddeeg-kaart met bron getoond (`static/js/sheets/common/load.js`), wat `hasBasisdeeg()`
  gebruikt om het menu-item te kiezen.

## De invariant

**Eén canonieke wrapper-vorm; beide invoerpaden produceren dezelfde basisdeeg-data.** Een variant
wordt opgeslagen als precies één `RecipeComposition(role=basisdeeg)` + de echte extra's, met 0 eigen
kopie van de basis-ingredienten. De engine is de enige bron: hij leest de basis-ingredienten via FK
uit het basisdeeg en schaalt ze (`recipes/services/calc/payload_io.py`, `engine.py`).

Deze cross-representatie-invariant bestaat al en is sterk:

- `recipes/tests/test_basisdeeg_service.py:193,213` bewijst dat de wrapper-vorm en de platte
  (ontkoppelde) vorm identieke grammen geven, inclusief het 90% basisdeeg + 10% soaker-geval = exact
  het Pain-Germe-patroon.
- `recipes/tests/test_calc_nested_regression.py:680-735` ("made equals consumed") pint de
  reconciliatie vast op 2/3/4-niveau.

De reconciliatie-gate (COMMIT_5) test daarom de generieke invariant **wrapper-vorm == ontkoppelde
vorm** (vangt dubbeltel-bugs), niet "== Pain Germe's oude losse getallen".

## "Niet"-gotchas

- **Weergave-code niet aanraken.** family_grouping, proceskaart en dagkaart verwerken de wrapper-vorm
  al correct (trace bewezen). Ze "slimmer" maken zou de bugklasse herintroduceren via verdeeld
  eigenaarschap. De levende "hoofddeeg"-string (`family_grouping.py`, `dagkaart_context.py`) is een
  afgeleide weergave-rol, geen opgeslagen waarde (migratie 0006 zette opgeslagen `hoofddeeg` om naar
  `overig`).
- **Rest-gewicht voor de verdringende extra.** De basisdeeg-koppeling krijgt percentage/grammen
  `None` (rest-gewicht), niet `100%`. Pain Germe = basisdeeg + Soaker: de Soaker verdringt een deel,
  de rest is basisdeeg. `link_basisdeeg` default `component_percentage=100`; de buitendeur geeft
  rest-gewicht mee via `mode=rest_gewicht` (default) → `component_percentage=None`. De
  service-signatuur is daarvoor verbreed naar `Decimal | None`.
- **Anti-dubbeltel: gedekte sublagen droppen.** Pain Germe verwijst nu direct naar Spelt Voordeeg.
  Zodra Liberté het basisdeeg wordt, bevat Liberté dat voordeeg al. `confirm` moet Pain's eigen
  voordeeg-link droppen, anders telt het voordeeg dubbel (via Liberté én via de eigen link). De
  suppressie is dus "alles wat het basisdeeg levert", niet alleen losse ingredienten.
- **Mens-bevestigde keuze.** Geen automatische auto-merge: alleen de bakker weet of het écht hetzelfde
  deeg is. De koppeling blijft een bevestigde review-actie (ADR-0002, fail-closed bij
  cross-tenant/al-basisdeeg/circulair).

## Diepte-trace-bevindingen

Vijf parallelle read-only agents (datamodel / import-capture / handmatige-editor / consumers /
geschiedenis), zie `docs/plans/PLAN_IMPORT_BASISDEEG_VARIANT.md` sectie Context. Kern:

- Datamodel ondersteunt de wrapper-vorm volledig; `link_basisdeeg()` bestaat
  (`recipes/services/recipe_basisdeeg.py:32-63`), max 1 basisdeeg per recept.
- De handmatige editor doet het al goed; de import is het enige afwijkende pad.
- Geen enkele consumer (kostprijs, massabalans/SKAL, declaraties, nutritie, allergenen) hoeft te
  wijzigen; ze lezen role-agnostisch en kunnen niet dubbeltellen.
- Geen migratie nodig: `ComponentRole.BASISDEEG` bestaat.
