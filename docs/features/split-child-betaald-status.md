# Split-kind erft de betaalstatus van de moeder

## Wat het doet

Wordt een **betaalde** bestelling gesplitst, dan tonen de deel-bestellingen (children)
dat ze al betaald zijn en kan de kassa er nooit een tweede keer voor innen. Algemener:
een split-kind erft de **betaalwerkelijkheid van de moeder** — betaald → betaald,
op-rekening → op-rekening, niet-betaald → niet-betaald — in plaats van de oude harde
`not_paid`.

Mini-voorbeeld: klant betaalt **KRS-2026-0382** (€10) via Mollie. De bakker splitst die
in **0396** (€5,01) en **0397** (€4,99). Aan de balie en in de backoffice tonen beide
kinderen **"betaald"**; de kassamedewerker ziet "Markeer afgehaald", geen betaalknoppen.
De €10 telt precies **één keer** in de dagomzet.

## Waarom het bestaat

Vóór deze feature kreeg elk split-kind hard `payment_method="not_paid"`, ongeacht of de
moeder al betaald was. Gevolg: een al-afgerekende bestelling kwam na een split aan de
balie binnen als "nog te betalen € …", met het risico dat de klant **dubbel** afrekent.
Tegelijk viel een betaalde same-day-split in een **omzet-gat**: de parent werd uitgesloten
en de kinderen telden nergens mee, waardoor de €10 nooit geboekt werd. Deze feature laat
"betaald = betaald" doorlopen tot in de weergave, beschermt de kassa tegen dubbel innen,
en zorgt dat de echte betaling exact één keer in de dagomzet en de boekhouding landt.

## De twee lagen (de kern)

Weergave en omzet zijn bewust **twee aparte lagen**. Het door elkaar halen is dé valkuil:

1. **Weergave / kassa** — de afgeleide toestand "dit kind is al betaald". Gestuurd door het
   nieuwe veld `paid_via_split_parent` via de gedeelde bron `Order.is_paid`. Raakt de
   betaal-badge, de betaalkaart, de quickview, de pakbon en de webshop-status. Verandert
   **niets** aan de omzet-attributie.
2. **Omzet (exactly-once)** — wie draagt de €10 in de dagomzet. Dat blijft de **echte
   betaling**: de betaalde split-parent. De kinderen dragen de omzet bewust **niet**. Het
   `payment_method`-veld op een kind flippen alleen verandert de boeking dus niet — dat is
   een aparte laag (zie de revenue-carve-out in `docs/reference/ORDER_SPLIT_INVARIANTS.md`).

Eén waarheidsbron: alle weergave loopt via `is_paid` / `paid_via_split_parent`; nergens een
losse `payment_method == "not_paid"`-check, anders ontstaat drift tussen de lagen.

## Het veld `paid_via_split_parent`

Additief `BooleanField(default=False)` op `Order`. Betekenis: "dit kind is al afgerekend
omdat de moeder dat was; het kind heeft géén eigen Payment-record." Het veld:

- maakt `is_paid` waar en `outstanding_balance` nul (zonder `amount_paid` aan te raken —
  dat blijft semantisch "som van eigen Payments");
- laat de guard `pending → processing` het kind als "al afgerekend" accepteren zonder
  Payment-record (anders blokkeert een geërfde `mollie`/`contant`/`pin`-methode de
  finalize-loop);
- sluit het kind uit de dagomzet-selectie zodat de parent als enige drager telt.

## Het veld `split_covered_amount` (restbedrag-grondslag, C7a)

Additief `DecimalField(null=True)` op `Order`. De split legt hierin het kind-totaal vast
op het moment van splitsen — exact het bedrag dat de moeder dekte. Daarmee wordt het
openstaand saldo van een vlag-kind: `outstanding_balance = max(0, total − covered −
amount_paid)`. Onbewerkt is dat 0; na een ophoging boven het gedekte bedrag verschijnt het
restbedrag; na inning van dat restbedrag (een eigen delta-Payment) zakt het zelf-corrigerend
weer naar 0. Alleen gezet bij een **betaalde** split (vlag aan); anders `None`.

## De kassa-grendel (C7b)

De grendel weigert **niet** alle inning — hij beschermt alleen het al-betaalde deel.
Het bestaande delta-patroon wordt gespiegeld: is een kind ná de split bewerkt zodat het
totaal stijgt (bv. €5,01 → €7,00), dan toont de balie "betaald" + een **restbedrag**
"€1,99 bij te betalen" (gestuurd door `split_covered_amount`), dat wél geïnd mag worden via
het bestaande counter-delta-pad — en **alléén** dat saldo, niet het volle bedrag. Een kind
zónder restbedrag (`outstanding 0`) kan alleen afgegeven worden (`mark_picked_up`), nooit
afgerekend. Fail-closed op het betaalde deel, niet op het hele kind. Twee lagen (ADR-0002):
de serializer-buitendeur (`PickupSettleSerializer.validate`) wijst een poging tot dubbel
innen netjes af met een 400, de pickup-service (`settle_pickup`) is het fail-closed vangnet
voor callers die de buitendeur overslaan. De kassa-kaart toont het restbedrag automatisch
omdat het paneel al aan `outstanding_balance` (→ `openstaand_saldo`) hangt — geen UI-wijziging.

## Waar de code leeft

Deze feature-doc is een **contract** dat de code-commits invullen; de ankers hieronder zijn
geverifieerd op `feature` HEAD (commit-nummers verwijzen naar
`docs/commitplan/split_child_betaald_status/`):

- `orders/models/order.py` → velden `paid_via_split_parent` (C2) + `split_covered_amount`
  (C7a); `is_paid` en `outstanding_balance` honoreren ze (`outstanding = max(0, total −
  split_covered_amount − amount_paid)` voor een vlag-kind), `packing_slip_payment_text` toont
  "Betaald via samengestelde bestelling" (C3/C6). Let op de god-file-marge (991/1000 regels).
- `orders/services/order_status.py` → `_guard_pending_to_processing` accepteert
  `paid_via_split_parent=True` als "al afgerekend" (C3).
- `orders/services/daily_revenue.py` → `generate_daily_revenue`: betaalde split-parent blijft
  drager, `paid_via_split_parent`-kinderen uitgesloten (C4).
- `orders/services/integrity.py` → mirror van de revenue-regel (`_check_orphan_order`) +
  `_check_not_paid_orphan` telt een `paid_via_split_parent`-kind niet als onbetaald (C4).
- `orders/services/order_split.py` → `_create_child_orders_in_db` + helper
  `_inherited_child_payment`: de kinderen erven de betaalmethode van de moeder (onbetaalde
  Mollie → `not_paid`), en `_distribute_parent_total` legt `split_covered_amount` vast (C5/C7a).
- Read-side templates + serializers (C6): `templates/orders/detail/_overzicht_payment_card.html`,
  quickview, de kassa-badge, `packing_slip_reportlab.py`, `api/serializers/webshop_order.py`,
  `shop/templates/shop/account/_order_card.html`.
- `kassa/services/pickup.py` + `kassa/serializers.py` → de kassa-grendel (C7).

## Hoe je het test

```
python manage.py test orders.tests_split_mail orders.tests_split_downstream
```

De load-bearing test is de **invariant-test** uit C4 (revenue exactly-once): één test, drie
scenario's, elk bewijst `sum(dagomzet) == €10`:

- `test_betaalde_same_day_split_telt_eenmaal` — split vóór de nachtrun, parent blijft drager.
- `test_betaalde_split_na_nachtrun_telt_eenmaal` — split ná de nachtrun, timing-onafhankelijk.
- `test_onbetaalde_split_kind_betaalt_later_aan_balie` — kind betaalt later, telt dan pas mee.

Verder per overgeërfde methode (C5) een test (mollie/contant/pin/on_account/cod/not_paid) die
bewijst dat de finalize-loop nog precies één bevestigingsmail én nul factuur-per-kind oplevert,
en misbruik-tests op de kassa-grendel (C7).

## Wat je hier niet moet doen

- **Niet** de weergave en de omzet door elkaar halen: het `payment_method`-veld op een kind
  flippen verandert de boeking niet. Weergave loopt via `paid_via_split_parent`/`is_paid`,
  omzet via de revenue-carve-out. Twee lagen, twee commits (C6 vs C4).
- **Niet** `amount_paid` aanraken om een kind "betaald" te laten lijken — dat is "som van
  Payments" en aanpassen geeft drift met de boekhouding. Gebruik `paid_via_split_parent`.
- **Niet** een losse `payment_method == "not_paid"`-check laten staan als betekenis-bron;
  dat ontwijkt de gedeelde `is_paid` en drift terug naar de oude bug.
- **Niet** de hele kassa-grendel als "weiger alle inning" bouwen: een echt restbedrag na een
  post-split bewerking moet wél geïnd kunnen worden (delta-patroon, `pickup.py:123-126`).
- **Niet** een backfill-/migratiescript voor bestaande gevallen schrijven: bewust buiten
  scope (productowner zet de paar Korenschoof-gevallen met de hand goed). De fix geldt vooruit.
- **Niet** Optie B bouwen (omzet fysiek naar de kinderen verplaatsen): één echte
  Mollie-transactie hoort één boekingsregel te zijn.
- Let op: de guard `_guard_pending_to_processing` blokkeert een geërfde `mollie`/`contant`/
  `pin`-methode zónder Payment-record. Daarom moet C3 het veld kennen vóór C5 de overerving
  zet — anders breekt de finalize-loop uit `order_split.py`.

## Visueel anker en plan

- Mockup (goedgekeurd): `docs/mockups/split_children_betaald_status_2026-06.html` — voor/na
  kassa-kaartjes en het dubbel-inn-risico.
- Plan: `docs/plans/PLAN_SPLIT_CHILD_BETAALD_STATUS.md`.
- Commitplan: `docs/commitplan/split_child_betaald_status/` (8 commits, C4 vóór C5).
- Invarianten: `docs/reference/ORDER_SPLIT_INVARIANTS.md` (revenue-carve-out).
</content>
</invoke>

## Geen eigen factuur voor een via de moeder betaald kind (22 nov 2026)

Een deelbestelling met `paid_via_split_parent` krijgt geen eigen factuur. De moeder draagt de
omzet in de dagomzet en het kind heeft geen eigen betaling; een factuur zou open blijven staan
en de omzet dubbel tellen. De weigering zit in `orders/services/invoice_service.py`
(`_reject_split_orders`), de plek waar de knop op de bestelling, het klantscherm, de
verzamelfactuur, de retourstroom en de automatische factuur samenkomen. De kassa weigerde dit
al (`kassa/services/factuur.py`).

Bekende beperking: een klant die een gesplitste bestelling vooraf heeft betaald, kan nu geen
factuur krijgen, want ook de moeder wordt geweigerd. Zie `docs/plans/PLAN_BOEKING_GATEN.md`.
