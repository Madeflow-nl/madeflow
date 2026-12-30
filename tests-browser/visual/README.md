# Visual regression

Pixel-diff tests die UI-regressies vangen die functional tests missen.

## Setup eenmalig

Visual tests draaien tegen de tenant `demobakker-feature` op de feature
server. Die tenant is gevuld met content uit `testbakker-feature` via
`copy_tenant_content`. Login als `visualtest-bot` (owner-role).

Vul `.env.playwright` aan (gitignored):

```
VISUAL_BASE_URL=https://demobakker-feature-backoffice.madeflow.nl
VISUAL_USER_USERNAME=visualtest-bot
VISUAL_USER_PASSWORD=<vraag aan de productowner of regenereer via openssl rand -base64 24
                      en update User.set_password op feature server>
```

## Lokaal draaien

Vereist: `npm install` heeft `@playwright/test` geinstalleerd, browsers
geinstalleerd via `npx playwright install`.

```
npm run test:visual
```

Eerste keer (nog geen baseline-PNGs): de tests falen omdat er geen
referentie is. Run met `--update-snapshots` om de baseline te zetten:

```
npm run test:visual -- --update-snapshots
```

Verifier daarna dat een tweede run zonder `--update-snapshots` GROEN is.
Pas dan committen.

## Wanneer baseline bijwerken

ALLEEN bij een bewuste UI-wijziging. Niet om een vage rode test te
"oplossen". Bij update: documenteer in de commit-message waarom de
baseline mocht groeien of wijzigen, bijvoorbeeld:

```
chore(visual): baseline geupdate voor sectie 7 cards-cluster

Cards in sectie 7 hebben nu een 4px hogere padding (afgesproken in plan
PLAN_X commit Y). Verwachte diff op dashboard.png en orders-list.png.
```

Een baseline-update zonder rationale is een tripwire-signaal en moet
in code review worden teruggedraaid.

## Tenant onderhoud

`demobakker-feature` mag door niemand handmatig worden gewijzigd. Bij
deploys op feature server: laat staan, alleen content updaten via
nieuwe `copy_tenant_content --import` met een nieuwe seed-snapshot van
de bron-tenant. Daarna ALLE baselines opnieuw genereren via
`--update-snapshots` in een aparte commit met expliciete rationale.

## Waarom niet in CI

Solo-dev tempo, ~3 min per run, en de baseline-onderhoud-cost weegt
niet op tegen wat CI zou vangen dat lokale runs niet vangen. Wel
verplicht voor merge: voor elke PR die CSS/templates raakt moet de
visual run lokaal groen zijn. Eerlijke gentleman's agreement.
