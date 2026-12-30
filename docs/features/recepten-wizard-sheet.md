# Recepten wizard/sheet split (VERVANGEN, Fase 2 recept-detail)

## Status
Dit document beschreef de twee losse recept-schermen (wizard = 3-staps editor,
sheet = productieweergave). Beide zijn op 3 juli 2026 verwijderd in Fase 2 van
het recept-detail-project (commits `b15067e8` sheet, `c3d580a8` wizard): het
recept-detail 1-scherm op `/recipes/<id>/` is sindsdien de enige viewer en
editor. De oude URLs (`/recipes/sheet/...`, `/recipes/wizard/...`) zijn
302-redirects naar het detail-scherm.

**Actuele documentatie: `docs/features/recept-detail-scherm.md`.**

## Wat er van de split overleefde
De waardevolle kern van de split leeft door in het nieuwe scherm en is daar
gedocumenteerd:

- **API-scheiding structuur vs productie** (ADR-0002): `structure-update`
  raakt nooit productie-velden, `production-update` alleen de vier
  productie-velden. Het detail-scherm bedient beide paden met één
  Opslaan-knop; de serializers en services zijn ongewijzigd.
- **Nesting-invarianten** (depth-cap 5, cyclus-guards, geen stille dubbele
  subrecept-koppeling, pct/gram-normalisatie): zie
  `docs/features/recepten-module.md`.
- **De gedeelde JS-datalaag** `static/js/sheets/common/` (state/calc/load/
  cascade/io/mappers, plus de in Fase 2 daarheen verhuisde
  `basisdeeg_actions.js` en `search.js`) was de basis van beide oude schermen
  en is nu de basis van de detail-component.

## Historie
De volledige beschrijving van de oude schermen staat in de git-historie van
dit bestand (vóór commit van de Fase 2-afsluitpass) en in
`docs/archive/receptuurmodule/`.
