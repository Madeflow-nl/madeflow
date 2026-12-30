# Vaste bestelling: waar de klant hem zelf aanzet

## Wat het doet

Een klant die elke week hetzelfde brood haalt, kan dat laten terugkomen zonder er achteraf een knop
voor te zoeken. Hij regelt het op het moment dat hij bestelt, en hij hoort daarbij wat hij aangaat.

Plan-bron: `docs/plans/archive/PLAN_KLANT_PLANT_VASTE_BESTELLING.md`.
Beeld: `docs/plans/archive/klant-plant-vaste-bestelling-vanuit-mandje.html` (waar het vinkje komt) en
`docs/plans/archive/uitleg-vaste-bestelling-verplichting.html` (wat de klant te horen krijgt).
Het incasso-pad staat apart beschreven in `docs/features/herhaling-incasso.md`; hieronder alleen
waar de twee paden elkaar raken.

## De vijf ingangen

| Plek | Akkoord en herstel | Mail en log | Oordeel |
|---|---|---|---|
| Checkout | Ingelogde klant leest de vier regels vóór het vinkje; een mislukte tweede POST blijft als herstelpoging bewaard. | `create_schedule` verstuurt de bevestiging en logt de klant als actor. | Gelijk |
| Bevestigingspagina, `/bevestiging/<token>/` | Toont dezelfde vier regels. Een gast rondt eerst zijn account af; een klant kan de afspraak direct aanzetten. | Dezelfde centrale service, mail en actorlog. | Gelijk |
| Mijn bestellingen | "Herhaal automatisch" opent de wijzigpagina met de volledige modal direct open. Zo bestaat er geen tweede, onvolledige kaart-modal. | Dezelfde centrale service, mail en actorlog. | Gelijk na read-side herstel |
| Wijzigpagina van een bestelling | De modal toont de gedeelde partial met producten, ritme, live bedrag en stoppen. | Dezelfde centrale service, mail en actorlog. | Gelijk |
| Backoffice orderdetail | De bakker kiest ritme, startdatum en betaalwijze. De klant krijgt de vier regels meteen daarna in de bevestigingsmail; de bakker handelt namens de klant. | Dezelfde centrale service, mail en de ingelogde bakker als actor. | Gelijk |

De checkout en bevestigingspagina zijn nieuw. Mijn bestellingen, de wijzigpagina en de backoffice
bestonden al. Alle vijf komen uit bij dezelfde serializer op `/api/order-schedules/`; er is geen
tweede aanmaakpad en dat moet zo blijven. De read-side controle vond dat de bestelkaart nog een
oude, onvolledige kopie van de modal bevatte. Die ingang verwijst nu naar de volledige modal op de
wijzigpagina en opent hem daar meteen met `?herhalen=1`.

De bevestigingspagina bouwt haar aanbod via
`shop/services/confirmation_recurring.py`. Die service scheidt gast, eigen account en een al actieve
afspraak voordat de view POST-opties aan het template meegeeft.

De voorwaarde staat één keer, in `recurring_orders/services/self_start.py` ->
`can_start_recurring(tenant, customer, account)`. Wie daar een plek bij zet, gebruikt die functie en
schrijft de voorwaarde niet opnieuw op: de incasso-feature liet zien wat er gebeurt als dezelfde
klant de knop op de ene pagina wel en op de andere niet ziet. De bevestigingsmail gebruikt deze
poort voor een bestaand account. Bij een gast toetst de mail alvast de incassopoort die na
accountaanmaak geldt, omdat een nieuw account standaard nog geen rekeningrecht heeft. Zo verschijnt
er nooit een aanbod waarvan de bevestigingspagina het vervolg moet verbergen. Een gedeactiveerd
account geldt daarbij niet als gast: de mail verbergt het aanbod totdat dat account weer actief is.

## Wat een gast wel en niet kan

Sinds PLAN_VASTE_BESTELLING_ALS_GAST (13 sep 2026) ziet een gast in de checkout wél de keuze
"Vaste bestelling", maar alleen met automatische incasso, aangevinkte toestemming en iDEAL, en
alleen als de bakkerij incasso aan heeft. De volledige flow staat in
`docs/features/vaste-bestelling-als-gast.md`.

De R1-regel blijft hard: een account ontstaat pas na bewijs dat de klant bij de mailbox kan
(`docs/audit/REDTEAM_2026-08-19.md`). Daarom start de vaste bestelling van een gast niet bij het
betalen, maar pas na de klik op de knop in de mail (`/vaste-bestelling/activeren/<token>/`). Tot die
klik staat de machtiging op `awaiting_activation` en schrijft nergens af; zonder klik vervalt de wens
na 72 uur en trekken we de machtiging in.

Geen enkel scherm en geen enkele mail mag een gast daarom "je vaste bestelling staat" beloven vóór
die klik. Checkout, bevestigingspagina en orderbevestiging zeggen "bevestig je vaste bestelling in je
mail". `can_start_recurring` blijft een `CustomerAccount` eisen voor de andere vier ingangen.

## Waarom er een akkoord-moment is

Een vaste bestelling is een doorlopende verplichting. Er wordt elke week brood voor deze klant
gebakken, en er wordt elke week geld gerekend.

Op het incasso-pad bestaat dat moment al: de klant komt op een bevestigpagina met het volledige
overzicht en zet daar zelf zijn machtiging aan. Op het pad zonder incasso, waar de klant op rekening
koopt, bestond het niet. `create_schedule` verstuurde daar geen enkel bericht, en in de mail-registry
(`notifications/constants.py`) stond geen "je vaste bestelling staat"-type. De klant kreeg een
verplichting zonder dat iemand het hem vertelde.

Dat geldt ook voor de klant bij wie de bakker de afspraak in de backoffice aanmaakt: ook die kreeg
niets. Het akkoord-moment hangt daarom aan `create_schedule` zelf, niet aan de nieuwe schermen.

Uitzondering: **niet op het incasso-pad**. Daar is de bevestigmail al de aankondiging, en twee mails
over hetzelfde maken een klant onzeker.

Na het aanmaken op het rekeningpad plant `create_schedule` na de database-commit de mail
`recurring_schedule_created` in. De queue draagt alleen het schedule-id en haalt de actuele,
tenant-gescopeerde inhoud pas bij het renderen op. De idempotency-key is aan het schedule-id
gekoppeld. Dezelfde service schrijft `recurring_schedule_created` naar de activity-log met de
ingelogde klant of bakker als actor.

## De vier regels

Wat de klant te horen krijgt is overal identiek: in de checkout, op de bevestigingspagina, in de
modal op de wijzigpagina, in de bevestigingsmail en in het aanbod in de bestelbevestiging. De
bestelkaart opent diezelfde wijzigpagina-modal. Eén template-partial houdt de belofte op de
webpagina's bij elkaar; de e-mailvariant gebruikt dezelfde contextservice en dezelfde vier regels.

1. **Wat komt terug** - de regels van de bestelling, met aantallen.
2. **Hoe vaak, en wanneer de eerste keer** - "Elke week, voor het eerst op zaterdag 6 september
   2026". De datum staat er voluit; "wekelijks" alleen zegt de klant niet wanneer hij iets moet
   ophalen. In de checkout begint de standaard één week na de gekozen afhaaldatum, niet morgen.
   Faalt de tweede POST, dan bewaart `sessionStorage` het gekozen ritme en de startdatum voor het
   herstelblok op de bevestigingspagina.
3. **Wat het per keer kost** - het bedrag wordt live doorgerekend, niet bevroren op wat deze
   bestelling toevallig kostte. De som komt van `build_schedule_overview(schedule, customer)`
   (`recurring_orders/services/mandate_overview.py`), hetzelfde prijs-pad als de order-creatie. Die
   functie zat tot 1 sep 2026 vast aan een machtiging; het rekening-pad kon er dus niet bij. Sinds
   3 sep 2026 staat er alleen het bedrag; `excl. btw` verschijnt alleen bij een zakelijke
   prijscategorie. De uitleg over "prijs van dat moment" is bewust weg (te veel tekst voor de klant);
   het gedrag zelf, live doorrekenen, is ongewijzigd.
   **Hoe je betaalt** (13 sep 2026, alleen waar een betaalkeuze in beeld is: checkout, wijzigmodal,
   wijzigpagina) - "Je betaalt 1x per maand via automatische incasso." of "Je betaalt 1x per maand
   op rekening.", via `betaling_x_text` op de partial.
4. **Wat je zelf kunt** - "Aanpassen, toevoegen, pauzeren of stoppen kan altijd via je account."
   (sinds 13 sep 2026; daarvoor "via Mijn herhalingen", `/account/mijn-herhalingen/`). Geen
   opzegtermijn. De mails (bevestiging vaste bestelling, eenmalige extra) gebruiken dezelfde "via je account"; hun knop heet sinds 5 okt 2026 "Bekijk je vaste bestelling" en linkt naar het blok op Mijn bestellingen (`notifications/context/shop_links.py`).

Regel 4 is niet de kleine lettertjes maar de kern. Wie na het aanvinken niet kan navertellen hoe hij
er weer af komt, heeft geen akkoord gegeven maar een vinkje aangeklikt.

Waar het staat: de partial `shop/templates/shop/account/_recurring_explain.html`, gevuld door
`build_recurring_explain` (`recurring_orders/services/explain.py`). Regel 2 kent twee standen. Op een
scherm waar de afspraak al bestaat rendert de server hem; op een scherm waar de klant het ritme en de
startdatum ter plekke kiest komt hij uit Alpine (`ritmeZin` in `static/js/webshop/recurring.js`),
want een vaste server-zin zou "elke week" beloven aan iemand die zojuist "maandelijks" aanklikte.

Zonder regels rendert de partial niets: "komt terug" zonder te zeggen wát is een lege belofte.

## Twee vormen: afhalen en bezorgen

Het sjabloon achter een vaste bestelling kan sinds migratie `0012` allebei de vormen dragen:
afhalen met een `pickup_location`, of bezorgen zonder afhaalpunt maar met een adres-snapshot in
dezelfde vorm als `Order.shipping_*`. Een databaseconstraint houdt de twee uit elkaar, zodat een
half sjabloon niet stil kan ontstaan.

`ensure_template_for_schedule` (`recurring_orders/_backfill_schedule_templates.py`) maakt sindsdien
van allebei de vormen een sjabloon. Bij bezorgen geldt de regel: het adres volgt de klantkaart,
tenzij de bestelling er bewust van afweek.

Dat "tenzij" vraagt een vergelijking en niet alleen een lege-check. Elke bezorgorder draagt zijn
adresvelden gevuld, want `create_order` weigert een bezorging zonder adres en schrijft de dict daarna
veld voor veld weg. Klakkeloos snapshotten zou het adres dus altijd bevriezen: de klant verhuist,
past zijn gegevens aan, en de cron blijft naar het oude adres bezorgen zonder dat er ergens een plek
is om dat nog te wijzigen. `_afwijkende_adres_snapshot` legt het orderadres daarom naast het adres
van de klantkaart (straat, toevoeging, postcode, plaats, hoofdletter- en spatie-ongevoelig). Gelijk
betekent een lege snapshot en dus het live klantadres bij elke run; verschillend betekent een bewuste
keuze, en die houden we vast.

Drie dingen worden geweigerd, elk met een tekst die de klant kan lezen
(`recurring_orders/services/create.py`):

- een verkoop aan de toonbank, want een kassabon herhaal je niet;
- een bezorging zonder bruikbaar adres, ook niet op de klantkaart, want die zou elke week een
  bestelling zonder adres opleveren zonder één foutmelding;
- een bezorging bij een bakkerij zonder bruikbaar verzendkostenproduct, want elke bezorgorder krijgt
  automatisch een verzendregel en `create_order` loopt daar anders 's nachts in de cron op stuk.

Een afhaalbestelling zonder afhaalpunt blijft geweigerd zoals hij was.

De checkout-intentie (`recurring_orders/models/checkout_intent.py`) stelt dezelfde vraag aan de
bronbestelling: geen toonbankverkoop, en een afhaalbestelling heeft een afhaalpunt. De startdatum
wordt vergeleken met `Order.fulfilment_date`, dus met de bezorgdatum bij een bezorging en met de
afhaaldatum bij afhalen. De twee bezorgvoorwaarden hangen aan de klantkaart en aan de bakkerij en
niet aan die rij; die staan in de service hierboven en straks in de poort bij de knoppen.

De generator maakt van een bezorgsjabloon een echte bezorgorder. De fulfilment-helft van de
`create_order`-aanroep komt uit `recurring_orders/services/fulfilment_kwargs.py`, gedeeld door de
cron en door het incassopad dat de eerste bestelling zelf aanmaakt. Bij bezorgen is de bezorgdatum
de run-datum, is er geen afhaalpunt, en is `pickup_date` expliciet `None`, want `_validate_delivery`
weigert anders hard.

De verzendregel en de productiedatum komen uit `create_order` zelf, niet uit een eigen berekening.
Het tarief wordt dus elke run vers berekend: gaat het verzendkostenbedrag omhoog, dan rekent de
eerstvolgende bestelling automatisch het nieuwe tarief. Staat het tarief op 0, dan staat de regel er
met bedrag 0.

Daarom hoort de verzendregel nooit op het sjabloon. `ensure_template_for_schedule` kopieert hem niet
mee uit de bronorder, en `_build_line_inputs` slaat hem over als een ouder sjabloon hem toch draagt.
Tot 28 sep 2026 werd hij wel meegekopieerd: elke run had dan twee verzendregels. Zolang het
horeca-tarief 0 was viel dat niet op; bij de bezorgkosten per 1 okt wel (sjabloon van de Herberg,
toen met de hand opgeschoond).

### Sluitingen bij een bezorgafspraak

Een sluiting pauzeert ook een bezorgafspraak. Omdat er geen afhaalpunt is, tellen de tenantbrede
sluitingen: een `Announcement` met `blocks_orders=True` en een lege locatielijst. Een sluiting die
aan één afhaalpunt hangt raakt een bezorgafspraak niet. De afspraak schuift door naar de
eerstvolgende open dag, precies zoals bij afhalen, en een bestelling die al klaarstond voor een dag
die daarna dicht ging vervalt op dezelfde manier (`closure_cancel`, op `Order.fulfilment_date`).

In `closure_shift` zitten twee soorten "geen locatie" die niet hetzelfde betekenen. Bij een
bezorgafspraak is `None` een geldige waarde die "alleen tenantbrede sluitingen" betekent; geen
sjabloon betekent dat er sowieso geen bestelling kan komen, en dan wordt er niets verzet. Een
afhaalsjabloon zonder afhaalpunt bestaat sinds migratie `0012` niet meer.

Dit is bewust strenger dan een losse bezorgbestelling, die vandaag helemaal niet op sluitingen
toetst (`orders/services/webshop_checkout.py`). Dat verschil is een aparte bevinding en geen
onderdeel van deze feature: bij een vaste afspraak weet niemand op het moment van bestellen dat de
bakkerij die week dicht gaat, en bij een losse bestelling staat de klant er zelf bij.

### De poort: waar mag een vaste bestelling ontstaan

`recurring_orders/services/self_start.py` beantwoordt die vraag, en alle vijf de ingangen stellen
hem daar: de checkout, de bestelkaart, de wijzigpagina, de backoffice-orderdetail en de
bestellingenlijst. De vraag is drieledig:

1. **Account**: is er een webshop-account, en koopt de klant op rekening, kost de bestelling hem
   echt niets (zie "Bestelling van nul euro" hieronder) of kan hij automatische incasso gebruiken? De backoffice stelt deze vraag niet: de bakker mag een afspraak maken voor een
   klant zonder webshop-account.
2. **Fulfilment**: een toonbankverkoop kan nooit terugkomen, en bezorgen alleen als de bakkerij
   bezorgt (`get_effective_fulfilment_mode`, de cascade tenant/prijscategorie/account).
3. **Bezorgvoorwaarden**: een bezorgadres (op de bestelling zelf of op de klantkaart) en een
   bruikbaar verzendkostenproduct.

Kan het niet, dan verdwijnt de knop en staat de reden eronder, in de vorm uit blok 5 van de mockup.
In de backoffice staat die reden in de Meer-dropdown op de plek van het menu-item
(`order-detail-dropdown__note`). De account-lookup daar gebeurt alleen bij een bezorging, zodat het
querybudget van de orderdetail blijft staan (`orders/tests_order_detail_cohesie.py`).
Dat is het hele punt: tot 8 sep 2026 stond de knop er onvoorwaardelijk en weigerde de server hem
daarna, en in de checkout viel een `delivery_only`-klant juist hard af. Dat raakte precies de groep
waar een vaste bestelling het meest waard is.

Op de bestellingenlijst wordt de poort één keer per fulfilment-vorm bevraagd en het antwoord op de
kaart gezet (`OrderCardData.recurring_allowed` en `.recurring_reason`), niet per kaart opnieuw: alle
bestellingen zijn van dezelfde klant, dus het adres en het verzendkostenproduct zijn voor de hele
lijst hetzelfde. Zo blijft het querybudget van de lijst staan.

### Klant op rekening start zelf vanuit een iDEAL-bestelling

19 nov 2026. Een klant met rekening-vinkje startte zelf een vaste
bezorging vanuit een webshopbestelling die met iDEAL was betaald. De template nam `mollie` over;
de generator maakte er een `pending` Mollie-order zonder betaallink van, die buiten productie en
het bestellingenoverzicht viel en na drie dagen geannuleerd zou worden.

De regel (besluit productowner 19 nov, 1a en 2a), één bron: `betaalwijze_afspraak.betaalwijze_voor_afspraak`.
- **Klant die zelf start** (zonder machtiging): altijd `on_account`, wat de bron of zijn keuze
  ook was (`mollie`, `bitcoin`, `pin`, `contant`, `cod`, `not_paid`). Hij mag alleen starten met
  vinkje of nulpad, checkout en aanmaakmail beloven hem de rekening, en alleen `on_account` wordt
  gefactureerd.
- **Bakker**: houdt `cod`, `on_account` en `not_paid` (die laatste alleen zolang
  `require_payment_before_processing` uit staat); al het andere wordt `on_account`.
- `direct_debit` loopt ongewijzigd via de machtiging.

Ingangen: `create_schedule` (bron), `OrderScheduleMandateSerializer._apply_payment_method`
(expliciete keuze in de API) en `checkout_activation._intent_betaalwijze` (keuze uit de checkout,
ook bij de vergelijking voor een dubbele callback). Het latere wisselen van betaalwijze door de
bakker (`update_payment_method`) volgt dezelfde lijn via de schermen (zie hieronder).

Schermen (19 nov 2026, 1a): de bakker ziet "Online betaling" niet meer, niet in "Maak een vaste
afspraak" en niet in "Betaalwijze wijzigen" (`betaalwijze_afspraak.BAKKER_KEUZES`); de serializer
en `mandate_switch` weigeren `mollie` ook als hij toch binnenkomt. De optie "Zoals deze bestelling"
zegt erbij dat online betaald op rekening wordt. De klant ziet bij afrekenen en in zijn account
"Op rekening" in plaats van "Per keer, zoals deze bestelling", want dat is wat er gebeurt.

### Bestelling van nul euro: zonder incasso, op rekening

Besluiten van de productowner, 13 en 14 nov 2026. Een klant met 100% persoonlijke korting kon zonder
rekening-vinkje alleen via incasso, en dat liep stil dood: de eerste iDEAL-betaling van nul euro
weigert `mandate_confirm` (`RESULT_ZERO_AMOUNT`), na een week trok `expire_mandate_requests` de
aanvraag in. Ontstond de afspraak toch, dan nam de template de `mollie` van de webshopbestelling
over en maakte de generator elke week een Mollie-order van nul met betaalherinnering.

De regel (14 nov, 1a): het pad zonder incasso geldt alleen als de bestelling **echt nul kost**.
Eén bron: `recurring_orders/services/self_start.py` -> `nulpad_voor_bestelling(account, order)`:
100% korting (`klant_betaalt_niets`, alleen de voorwaarde), afhalen (bezorgen kost verzendkosten)
en een live bedrag per keer van nul uit `mandate_overview.build_order_overview` (dezelfde rekensom
als de modal; een optie met meerprijs bij `discount_includes_options` uit telt mee). Kost hij wel
iets, dan gaat incasso gewoon open zoals voor elke klant: dat werkt, want het bedrag is boven nul.

- **Gratis is gratis** (besluit van de productowner, vondst 1 koude blik 4): bij 100% korting zijn ook
  optie-meerprijzen (het vinkje `discount_includes_options` telt dan als aan) en de tekst-toeslag
  nul. Eén plek: `pricing.services.optiekorting_geldt` en `tekst_toeslag`, gebruikt door de
  orderregel (`orders/services/order_line_pricing.py`, dus webshop-checkout en generator), de
  tekst-snapshot (`custom_text_pricing`, ook bij wijzigen van een order), het overzicht van de
  vaste bestelling (`mandate_overview`), de catalogus (`api/serializers/webshop_catalog.py`, optie
  en `custom_text_fee`), de boeklink en het "Bestel opnieuw"-mandje (`shop/services/reorder.py`:
  tekst-toeslag via `tekst_toeslag`, opties nul bij 100%; de bestellingenlijst geeft het account
  mee). Verzendkosten volgen `discount_includes_shipping`. Onder
  100% verandert er niets. Afhalen bij 100% korting kost dus altijd nul.
- **Wijzigen** (vondst 1): `wijzig_vaste_bestelling` weigert een wijziging waardoor een afspraak
  met kenmerk `zonder_betaalweg_bedoeld` die nu niets kost iets zou gaan kosten
  (`InvalidProductForTemplateError` met `REASON_WIJZIGING_KOST_IETS`, 400 op het veld `lines`).
  Na "gratis is gratis" kan dat bij afhalen niet meer; het is het vangnet, zodat zo'n afspraak niet
  later stil wordt overgeslagen.
- **Poort**: `evaluate_recurring_start` laat hem door bij een bestelling van nul. Zonder bestelling
  (checkout, bestellingenlijst) voorlopig bij afhalen; de echte toets gebeurt op de bestelling.
  `can_start_recurring` (alleen het account) blijft zoals hij was.
- **Incasso**: `direct_debit_refusal_reason` vraagt geen bedrag en weigert hem dus niet.
  `request_mandate` weigert een machtiging op een bronbestelling van nul
  (`REASON_NIETS_TE_BETALEN`), het service-vangnet; `mandate_confirm` vangt nul daarnaast al.
- **Incasso op nul, ook bij bezorgen** (koude blik 4, A): kost een bestelling of afspraak niets
  (`self_start.bestelling_kost_niets` / `afspraak_kost_niets`, live bedrag inclusief verzendkosten),
  dan weigeren `request_mandate`, `start_mandate_for_schedule` en beide serializers incasso met
  `REASON_NUL_GEEN_INCASSO`; Mollie zou de eerste betaling van nul toch weigeren. Alleen als er
  nog geen lopende machtiging is: een lopende wordt hergebruikt en heeft geen eerste betaling nodig.
  "Kost niets" betekent aantoonbaar nul: minstens één productregel, alle regels met een bekende
  prijs, samen nul. Een lege bestelling (ook met alleen een verzendregel) of een regel zonder prijs
  laat de toets aan `mandate_confirm`. Bij afhalen gaat
  het nulpad voor (`REASON_NIETS_TE_BETALEN`); bij bezorgen blijft er geen nulpad (1a) en toont de
  poort (`evaluate_recurring_start`) voor een klant met 100% korting geen knop maar die reden.
- **Buitendeur**: `OrderScheduleSerializer._valideer_aanmaker` laat hem zonder betaalwijze door als
  de bronbestelling nul kost, en weigert dan elke andere keuze dan `on_account` (400). Kost hij
  iets, dan gelden de gewone regels (zonder rekening alleen incasso).
- **Checkout**: `_validate_recurring_checkout` laat hem voorlopig door; `_toets_nulpad_na_rekenen`
  toetst na het rekenen binnen de transactie: nul en incasso gekozen geeft
  `REASON_NIETS_TE_BETALEN`, een bedrag zonder incasso geeft `REASON_NIET_GRATIS`; de order rolt
  dan terug.
- **Service**: `create_schedule` laat de klant-gestarte afspraak door
  (`_customer_allows_on_account` met de bronbestelling) en zet de template op `on_account`
  (`_zet_op_rekening_als_klant_niets_betaalt`), alleen bij een bestelling van nul. Daarna de gewone
  bevestigingsmail `recurring_schedule_created`.
- **Generator** (14 nov, 2a; koude blik 3, 1a): alleen de template bepaalt de betaalwijze; een
  afspraak op `mollie`, `cod` of incasso blijft zo. Een afspraak die bewust zonder betaalweg op
  rekening loopt, draagt het kenmerk `OrderSchedule.zonder_betaalweg_bedoeld` (migratie 0020,
  met `db_default=False`, zodat oudere code zonder het veld na terugdraaien nog kan inserten).
  Valt een order van zo'n afspraak (kenmerk aan, template `on_account`) niet op nul uit, dan rolt
  de order terug in een savepoint, wordt een uitzondering van die dag als afgehandeld gemarkeerd,
  schuift de afspraak door naar de volgende keer en krijgt de bakker een melding in de backoffice
  (`AlertService`, type `recurring_kost_iets_zonder_betaalweg`, één open melding per afspraak; de
  bel toont datum, bedrag en wat te doen, en de melding linkt naar de tab Bestellingen van de
  klant; gemaakt in een eigen savepoint, titel afgekapt op de veldlengte),
  wie de afspraak ook maakte (`generate._zonder_betaalweg`). De generator leest daarvoor niet de
  huidige accountstand: een afspraak op rekening zonder kenmerk (ook als het vinkje later uitging)
  maakt gewoon een order op rekening, zoals voor deze branch. De order van nul euro gaat zoals
  elke op-rekening-order direct naar `processing`; een nul-euro-factuur is bewust geaccepteerd als
  administratief spoor (vault-besluit 1 jul 2026).
- **Kenmerk `zonder_betaalweg_bedoeld`**: aan bij het aanmaken via het nulpad
  (`create._zet_op_rekening_als_klant_niets_betaalt`, dus serializer, checkout-activatie en
  backoffice), en als de bakker of de checkout de betaalwijze op rekening zet voor een klant met
  100% korting zonder rekening-vinkje, alleen als de afspraak echt nul kost
  (`nulpad_voor_afspraak`; koude blik 4, C: een afspraak van 1,10 op rekening krijgt geen kenmerk
  en levert gewoon een order op) (`create.kenmerk_na_betaalwijze`, vanuit `mandate_switch`,
  `_apply_payment_method` en `checkout_activation`). Uit als de template naar incasso gaat
  (`start_mandate_for_schedule`, `mandate_switch`) of als de bakker het rekening-vinkje aanzet
  (`accounts.services.account_settings.save_account_setting` -> `create.wis_kenmerk_bij_rekening`)
  of als de eerste incassobetaling het vinkje aanzet (`ensure_customer_account_for_mandate`). Bij
  het aanmaken via het nulpad komt het kenmerk er alleen op als de klant geen vinkje heeft.
  Bestaande afspraken: datamigratie 0021 (`recurring_orders/_backfill_zonder_betaalweg.py`) zet
  het kenmerk op vaste bestellingen met template `on_account`, afhalen en minstens één regel, van
  een klant met 100% korting zonder vinkje (bij 100% kost afhalen altijd nul, ook met opties of
  tekst). Niet de bronbestelling: die
  kan van vóór de korting zijn (schedule 19: bron van 13,25 via mollie). Niet de live rekensom: die
  is app-code en hoort niet in een migratie (op 14 nov 2026 in productie alleen schedule 19). Terugdraaien is een noop.
- **Omzetten naar incasso**: ook de bakker kan een afspraak die niets kost niet op incasso zetten
  (`TemplatePaymentMethodSerializer` en `start_mandate_for_schedule`, 400 met
  `REASON_NIETS_TE_BETALEN`). Op de afspraak zelf toetst `nulpad_voor_afspraak` (bedrag uit
  `build_schedule_overview`). De backoffice toont die reden pas na het kiezen, niet als
  uitgeschakelde optie.
- **Aanmaakmail** `recurring_schedule_created`: bij een afspraak die niets kost "Niets te betalen."
  in plaats van "Je ontvangt ... een factuur" (`nulpad_voor_afspraak` in
  `notifications/context/recurring_orders.py`).
- **Tekst-toeslag** (koude blik 3, vondst 3): `ensure_template_for_schedule`
  (`_backfill_schedule_templates.py`) kopieert de persoonlijke tekst van een orderregel mee naar
  de template. Zonder die tekst rekende de afspraak zonder tekst-toeslag en zag
  `nulpad_voor_afspraak` (en dus `request_mandate` via `start_mandate_for_schedule`) ten onrechte
  nul. Gevolg voor elke nieuwe vaste bestelling: de tekst komt nu ook op de gegenereerde orders,
  net als de opties.
  Koude blik 5: de tekst wordt bij het overnemen getoetst met `schone_custom_text` (zelfde
  vloer als het wijzigpad); een ongeldige tekst gaat niet mee, de regel wel. Kan de generator
  een tekst niet meer gebruiken (product staat geen tekst meer toe of hij is te lang), dan maakt
  hij de bestelling zonder die tekst en krijgt de bakker een melding
  (`recurring_tekst_niet_meegenomen`, met product en tekst en een link naar de klant).
- **Mail** (14 nov, 3a): de afhaalbevestiging (`notifications/context/order_lifecycle.py`,
  `order_confirmed_pickup.html`) toont bij een bestelling van nul "Niets te betalen." in plaats van
  de incassobelofte, ook als de bakkerij geen incasso aanbiedt.

Tests: `recurring_orders/tests_services_nulkorting.py`,
`recurring_orders/tests_services_nulkorting_poort.py`, `recurring_orders/tests_api_nulkorting.py`,
`orders/tests_services_webshop_checkout_nulkorting.py`, `shop/tests_recurring_nulkorting.py`,
`notifications/tests_recurring_offer_nulkorting.py`.

### Het bedrag dat de klant vóór akkoord leest

Bij een bezorgafspraak telt `mandate_overview` de verzendkosten mee, langs dezelfde bron als
`create_order`: het actieve verzendkostenproduct, en de regel vervalt zodra het subtotaal inclusief
btw boven de gratis-verzenddrempel uitkomt (`get_effective_thresholds`). Het tarief wordt niet
bevroren en niet gekopieerd van de bronbestelling; het wordt elke keer vers berekend, dus een
tariefwijziging loopt vanzelf mee.

De drempel wordt op het bedrag inclusief btw getoetst, ook als de klant zijn prijzen exclusief btw
ziet. Anders zou een zakelijke klant net onder de drempel uitkomen waar de factuur er net boven zit.

Een test bewijst dat het beloofde bedrag exact gelijk is aan het totaal van de bestelling die de
generator daarna maakt (`tests_services_generate_bezorging.py`). Dat is de belofte van dit blok: de
klant leest nooit een lager bedrag dan hij betaalt.

`first_confirmable_run_date` slaat bij een bezorgafspraak de tenantbrede sluitingen over, dezelfde
bron als de cron en `closure_shift`. De datum op de kaart en de datum waarop de eerste bestelling
ontstaat mogen nooit uit elkaar lopen.

### Wat de schermen tonen bij een bezorgafspraak

In het backoffice-zijpaneel heet "Volgende pickup" dan "Volgende bezorging", en staat er waar het
afhaalpunt stond een adresblok met `<dt>/<dd>`, zodat een schermlezer "Bezorgadres" bij de waarde
hoort. Dezelfde vakjes, dezelfde plek; een afhaalafspraak verandert geen millimeter.

Op de webshop-wijzigpagina staat waar de afhaalpunt-kiezer stond het blok "Wordt bezorgd op", met
daaronder de regel dat een ander adres op de gegevens-pagina hoort. Het adres is daar niet te
bewerken: het leeft op de klantkaart, en een tweede bewerkplek zou een tweede waarheid zijn.

De adresregels komen uit `orders/services/shipping_address.py`, dezelfde bron die de generator
gebruikt. Het scherm kan dus nooit een ander adres tonen dan waar de bestelling straks heen gaat.

### De mails van een bezorgafspraak

Vier mails delen dezelfde contextbouwer: `recurring_schedule_created`,
`recurring_mandate_request`, `recurring_mandate_confirmed` en `recurring_extra_added`. Die bouwer
takt af op de vorm van het sjabloon en vult óf de sleutels van `_pickup_block.html` óf die van
`_delivery_block.html`; de bestaande blokken blijven dus gedeeld en er ontstaat geen tweede vorm van
dezelfde sleutels. De mail over een gegenereerde bestelling was al bezorg-bewust en is ongemoeid.

De zinnen staan er als hele zin per vorm, niet als een afhaalzin met een woord eruit geknipt. Is er
geen bruikbaar adres, dan blijven de adresregels weg in plaats van dat er iets verzonnen wordt; dat
kan niet ontstaan via de poort en is hier het vangnet.

Er is geen nieuwe verzendroute bijgekomen: dit is puur context, de mails lopen langs dezelfde
queue en dezelfde afzender als voorheen.

### Wat je aan een bezorgafspraak kunt wijzigen

De datum verzetten kan, en wordt getoetst op de tenantbrede sluitingen in plaats van op de open
dagen van een afhaalpunt. De capaciteitscheck is voor allebei de vormen gelijk: de productie-cap
hangt aan de tenant en de datum, niet aan een afhaalpunt.

Een afhaalpunt kiezen kan niet, en dat wordt in twee lagen geweigerd: de serializer geeft een nette
400 en de service weigert fail-closed, ook als de knop in de UI weg is. Een knop verbergen is geen
slot.

Het bezorgadres pas je aan op de klantkaart, niet hier. Het adres leeft daar, en een tweede
bewerkplek zou een tweede waarheid zijn. Stond er bewust een afwijkend adres op de bronbestelling,
dan zit dat in de snapshot op het sjabloon en verandert het niet mee met de klantkaart; dat is
dezelfde regel als bij een losse bestelling.

Bij `specifieke weekdagen` wordt de dagselectie van een bezorgafspraak niet meer tegen de open dagen
van een afhaalpunt gehouden. Er bestaat geen bezorgdagen-instelling, dus daar valt niets tegen te
toetsen; wat overblijft is de sluitingscheck op het moment van genereren.

Tot nu toe werd een afspraak op een bezorgbestelling stil aangemaakt en was hij meteen dood:
`ensure_template_for_schedule` weigerde de template, logde dat, en gaf `None` terug; de aanroeper
`_ensure_schedule_template_link` logde ook alleen en ging door. Resultaat was een afspraak met
`template=None` die nooit een bestelling genereert. Zolang niemand de knop vond viel dat niet op;
deze feature zet die knop voor iedereen neer. Het aanmaakpad weigert nu luid, met een reden die de
klant kan lezen.

Bestaande afspraken met `template=None` blijven staan zoals ze staan; alleen het aanmaakpad is
dichtgezet. Op prod stonden er op 1 sep 2026 nul van (read-only geteld vóór de reparatie), dus er
valt niets op te ruimen.

### Eén levering naar een andere dag (PLAN_LEVERING_ANDERE_DAG, dec 2026)

Aanleiding: een klant wilde haar zaterdag tijdens de kerstsluiting naar de donderdag ervoor zetten
en kon alleen het aantal aanpassen. Nu kan ze dat zelf op Mijn bestellingen:

- Een dichte dag staat in de agenda als "Bakkerij dicht" met de knop **Andere dag**; de lade opent
  meteen op het datumveld. Bij een gewone levering zit **Andere dag** in de lade naast Sla deze over.
- **Alleen deze keer**: de bestelling van die ritmedag komt er nu al, op de gekozen dag
  (`levering_datum.verzet_geplande`), of de klaarstaande bestelling verhuist. De vaste bestelling
  blijft zoals hij is; de cron maakt op de oude dag niets meer.
- **Voortaan**: alleen bij wekelijks of tweewekelijks, voor de eerstvolgende levering terwijl er
  nog niets klaarstaat. Dan verzet de bestaande wijzig-API de volgende keer en loopt het ritme vanaf
  de nieuwe dag door ("Voortaan op donderdag").
- De server weigert een dichte, volle of al bezette dag, een dag in de pauze en een dag waarvoor de
  besteltijd voorbij is, met een zin voor de klant. Een extra openingsdag mag wel.
- De "staat klaar"-mail van zo'n levering zegt "Deze levering komt in plaats van za 26 dec."
  (afgeleid uit `ScheduleOrderLink.run_date`, geen nieuw veld).
- Een sluiting die later over de nieuwe dag valt, annuleert die bestelling ook als haar ritmedag
  al voorbij is (`closure_cancel` kijkt sinds 3 dec 2026 naar de echte leverdag).
- Komt de cron later bij een dichte ritmedag die de klant al verzette, dan geen sluitingsmail: de dag is
  gedekt en schuift stil door, en een eenmalige keuze die al op de bestelling zit blijft staan
  (koude blik /merge, 4 dec 2026).

**Bij een losse bestelling op die dag (COMMIT_8, 4 dec 2026).** Staat er op de gekozen dag al een
open losse afhaalbestelling van dezelfde klant op hetzelfde afhaalpunt, dan vraagt de lade
"Op do 24 dec heb je al een bestelling. Wil je deze levering erbij voegen?" (`SamenvoegVraag`).
**Samenvoegen** zet de regels van die levering, met eenmalige wijziging en extra's, in de losse
bestelling via het extra-pad (`levering_samenvoegen`, alles of niets). Een klaarstaande bestelling
vervalt dan zonder annuleringsmail. De ritmedag wordt een overgeslagen dag met
`ScheduleRunException.samengevoegd_met`; de losse bestelling blijft los (geen link), zodat een
sluiting haar niet als vaste levering annuleert. Samenvoegen kan alleen op rekening, niet
gefactureerd en zonder lopende bijbetaling (`kan_erbij`): dan gaat alles via dezelfde
verzamelfactuur en incasso. Anders biedt de lade alleen **Toch apart** (gedrag van vóór COMMIT_8).
De deur is `wijzig_alleen_deze(..., samenvoegen=None|True|False)`: None geeft de vraag, True
voegt samen, False verzet apart. Een tweede klik op Samenvoegen geeft dezelfde losse bestelling
terug, zonder dubbele regels; de log `recurring_levering_alleen_deze` krijgt `samengevoegd`.
API: `POST .../levering/` met `samenvoegen` (leeg, true of false). Zonder keuze antwoordt hij
409 met `vraag: "samenvoegen"`, `kan_erbij`, `order_number`, `datum` en, als alleen apart kan, een
`uitleg` voor de klant; daarna 200 met `samengevoegd`.
In de agenda staat de ritmedag daarna als "Samengevoegd" met "Bij je bestelling van donderdag
24 december", zonder knop; ook als die dag dicht is (geen "Bakkerij dicht" meer). Vervalt de losse
bestelling, dan is de ritmedag gewoon overgeslagen.
De lade (`levering_lade.js`) vangt de 409 op als keuze, niet als fout: de vraag met
**Samenvoegen** en **Toch apart**, of bij `kan_erbij` false alleen de uitleg en **Toch apart**.
Een andere datum kiezen wist de vraag. Na samenvoegen meldt de pagina "Je levering van za 26 dec
zit nu in je bestelling van do 24 dec."
Na samenvoegen gaat één mail (`recurring_levering_samengevoegd`, idempotent per ritmedag):
"Je levering van za 26 dec is toegevoegd aan je bestelling van do 24 dec", met de regels van de
losse bestelling, in vier talen; geen "staat klaar"-mail (productowner, 4 dec 2026). Was een klaarstaande
bestelling eerder verzet, dan komt de overgeslagen dag op haar ritmedag uit de link en noemt de
mail de dag die de klant zag (koude blik COMMIT_8).
De agenda haalt de uitzonderingen met hun losse bestelling op in de prefetch, per tenant.
Samenvoegen toetst elk product met dezelfde deur als een extra (assortiment, prijs voor deze klant,
leverbaar op die dag); zonder prijs maakte `add_order_line` er stil 0,00 van (E2E test, 4 dec 2026).

**E2E op de feature-server (ADR-0005), 4 dec 2026, COMMIT_8.** Tenant `testbakker-feature`, één
transactie die terugrolt (verzonnen klanten, geen mail; na afloop 0 testklanten). Ingelogde klant via
de echte API en pagina: 409 met de vraag; Samenvoegen 200, regels in de losse bestelling tegen de
retailprijs, uitzondering overslaan met samengevoegd_met, geen bestelling op de ritmedag, één mail
ingepland; tweede klik dezelfde bestelling; agenda "Bij je bestelling van vrijdag 18 december" met
"Samengevoegd"; lade met Samenvoegen en Toch apart; mail NL en EN gerenderd. Online betaalde losse
bestelling: 409 met `kan_erbij` false en de uitleg.

**E2E op de feature-server (ADR-0005), 4 dec 2026.** Build met merge 2f370c4fd op de feature-server,
tenant `testbakker-feature`, afhaalpunt open do t/m zo. Proefdraai in één transactie die terugrolt
(verzonnen klanten, geen mail; na afloop 0 testklanten en 0 sluitingen). Ingelogde klant via de
echte pagina en de echte API:

1. Za 19 dec dicht: de agenda toont "Bakkerij dicht" met "Andere dag", de lade opent op de datum;
   de interne sluitingstekst staat nergens op de pagina.
2. 19 dec naar vr 18 dec: 200, bestelling op 18 dec, op rekening, link op 19 dec. Tweede klik:
   dezelfde bestelling, nog steeds één.
3. Daarna de klaarstaande bestelling van 18 naar do 17 dec: 200, de link blijft op 19 dec. Naar
   za 26 dec (ritmedag met een eigen levering): 400 "Op zaterdag 26 december heb je al een bestelling."
4. "Staat klaar"-mail gerenderd: "Deze levering komt in plaats van za 19 dec."
5. Cron met `next_run_date` op de dichte 19 dec: schuift naar 26 dec, geen sluitingsmail.
6. Tweede klant, eerstvolgende levering za 12 dec zonder klaarstaande bestelling: "voortaan" wordt
   aangeboden; `wijzig/` met do 10 dec: 200, volgende keer 10 dec, daarna 17 dec, geen bestelling gemaakt.

Niet gedekt: de echte mailbezorging via Postmark en tikken op een echte telefoon. De lade is lokaal
op 390 px breed gerenderd en doorgeklikt (4 dec 2026).

### Wat de koude blik ving

Negen bevindingen, allemaal verwerkt vóór de merge. De vier die er het meest toe deden:

- **Het bedrag liep uiteen van de factuur.** Een verzendproduct wordt anders geprijsd dan een
  broodje: geen categorie-afleiding, wel terugval op de default-categorie, en de klantkorting alleen
  als `discount_includes_shipping` aan staat. Het uitlegblok rekende het op de gewone manier en gaat
  nu langs `_get_product_price` van de order-creatie zelf.
- **De startdatum-grendel was dood bij bezorgen.** Serializer en service vergeleken met
  `pickup_date`, dat bij een bezorging leeg is, dus elke startdatum kwam erdoor. Een startdatum op de
  bezorgdag van de bronbestelling leverde een tweede bestelling voor diezelfde dag. Beide lagen
  vergelijken nu met `fulfilment_date`.
- **Het bewerkpaneel in de webshop was stuk bij bezorgen.** `parseInt(null) !== parseInt(null)` is
  `NaN !== NaN` en dus altijd waar: het paneel meldde "1 wijziging" zonder wijziging en stuurde bij
  opslaan een lege locatie mee, waarop de hele keten afbrak. De klant kon dus niets meer wijzigen.
- **De machtigingspagina zei "Afhalen" met een leeg vak**, en legde dat zo vast in het
  `confirmation_snapshot` dat hoort te bewaren wat de klant las.

### Tweede koude blik: drie vondsten

- **De belofte "een verhuizing loopt mee" was onwaar.** De snapshot werd altijd gevuld, want elke
  bezorgorder draagt zijn adresvelden. Vier plekken beloofden het omgekeerde, en er was geen enkele
  plek om het sjabloon-adres nog te wijzigen. Zie de vergelijkingsregel hierboven.
- **Drie klantmails spraken nog over afhalen.** De verschuif- en pauzemail vuren sinds de
  sluitingscommit ook op bezorgafspraken; die kregen alsnog een bezorgtak. En de mail na een
  bevestigde machtiging wees een bezorgklant naar het afhaalpunt-veld dat voor hem juist ontbreekt.
- **De reden onder de knop werd op de checkout wel berekend en nergens getoond.** Een
  `delivery_only`-klant bij een bakkerij zonder verzendkostenproduct zag alleen een verdwenen vinkje.

### E2E van de bezorgvariant: nog te doen

De vijf scenario's uit `docs/commitplan/herhaling_bezorging/COMMIT_10_e2e_en_docs.md` zijn nog niet
op de feature-server gedraaid. Deployen is een rode actie en gebeurt door de productowner; zonder deploy is er
geen omgeving om ze op te doen. Wat er nog moet gebeuren, in volgorde:

1. Horecaklant met een afwijkend bezorgadres op de bronbestelling: afspraak maken in de backoffice,
   het zijpaneel en de bevestigingsmail controleren.
2. `generate_recurring_orders` draaien (eerst dry-run): bezorgorder met de juiste bezorgdatum, een
   lege afhaaldatum, het adres uit de snapshot en niet dat van de klantkaart, een verzendregel en
   een gevulde productiedatum.
3. De klantkant in de webshop: knop, uitlegregels en het bedrag inclusief bezorgkosten.
4. Een tenantbrede sluiting op de eerstvolgende run-datum: geen order op die dag, afspraak
   doorgeschoven.
5. Een tenant zonder verzendkostenproduct: geen knop, wel de reden.

Het artifact hoort daarna hier te staan, met wat er gezien is per scenario, niet met "werkt".

## E2E-controle

Voer deze drie klantreizen op de feature-server uit zonder echte klantmail te versturen:

1. **Gast:** plaats een afhaalbestelling zonder account. De gewone bestelbevestiging bevat het
   wekelijkse aanbod en zegt in dezelfde zin dat eerst het account moet worden afgemaakt. De knop
   wijst naar `/bevestiging/<token>/`, waar het accountblok zichtbaar is.
2. **Klant met account:** vink in de checkout "Herhaal deze bestelling automatisch" aan.
   De bestelling blijft leidend, de afspraak ontstaat via `/api/order-schedules/`, de activity-log
   bevat de klant als actor en de bevestigingsmail bevat de vier regels. De gewone
   bestelbevestiging toont geen aanbod meer zodra de afspraak bestaat.
3. **Herstelpad:** laat de bestelling slagen en onderschep of laat alleen de tweede schedule-POST
   falen. De bevestigingspagina leest de bewaarde poging, toont dezelfde keuzes en kan de afspraak
   alsnog via hetzelfde endpoint aanmaken. Een herhaling die bij de tweede poging al bestaat wordt
   als gelukt behandeld en maakt geen duplicaat.

Uitgevoerd op de feature-server op 1 sep 2026, merge `35ea79321`: healthcheck groen, 12/12
herhaal-smokes groen en de klant-E2E groen. De bestelkaart wees naar `?herhalen=1`; de echte
serverrender opende de wijzigmodal direct en toonde de vier regels. De API gaf 201, de mailqueue
werd onderschept en precies eenmaal aangeroepen, de activity-log bevatte de klant als actor en het
aanbod verdween uit de gewone bestelbevestiging zodra de afspraak bestond. Er is geen echte mail
verstuurd. De testafspraak, klant, gebruiker, order en activity-log zijn verwijderd; de
restantcontrole gaf voor alle drie de getelde objectgroepen nul.

## Wat niet doen

- **Geen tweede aanmaakpad.** Alles gaat door `/api/order-schedules/`; die serializer draagt de
  poorten en is drie keer bewezen.
- **De afspraak nooit in de order-aanmaak meebakken.** De bestelling is heilig: die komt er hoe dan
  ook, de afspraak is de toegift. Faalt de afspraak, dan landt de klant gewoon op de
  bevestigingspagina en zet hij hem daar alsnog aan.
- **Geen vinkje voor een gast in de checkout.** Dat vraagt een wens die bewaard blijft tot na de
  account-mail, en dat is een nieuwe wachtstand middenin het betaalpad. Eigen plan.
- **`allows_on_account` niet automatisch aanzetten** voor wie een vaste bestelling wil. Dat is
  precies de volgorde die de incasso-flow met opzet omdraait.
- **Niet in `static/js/webshop/checkout.js` en `templates/webshop/checkout/_form.html` bouwen.** Die
  staan allebei boven het harde plafond van 800 regels en op de bevroren worklist in
  `tests/architecture_baseline.json`. De pre-commit-hook slaat ze over, dus hier houdt niets je
  tegen behalve deze regel.

## Feature-server-E2E nulkorting (ADR-0005), 14 nov 2026

Build `test-nulkorting-op-feature` 162d71693 (origin/feature + deze branch) op de feature-server,
tenant 2 "Test Bakker (feature)", proefdraai in één transactie die terugrolt (geen data, geen mail).
Script: scratchpad `e2e_nulkorting.py`, Mollie gemockt (faalt luid bij aanroep).

1. Klant 100% korting zonder vinkje, afhalen, product met optie "gesneden" (+1,00): order €0,00,
   regel €0,00. Afhaalbevestiging gerenderd: "Niets te betalen." aanwezig, incassotekst afwezig.
2. Vaste bestelling via nulpad: template on_account, kenmerk `zonder_betaalweg_bedoeld` True.
   Mail `recurring_schedule_created` (aan klant@example.com, gerenderd): "Je hoeft niets
   te betalen." aanwezig, incasso- en factuurtekst afwezig.
3. `request_mandate` en `start_mandate_for_schedule`: geweigerd met REASON_NIETS_TE_BETALEN, zonder Mollie-aanroep.
4. `generate_recurring_orders --dry-run --tenant testbakker-feature` foutloos; `generate_due_order`:
   order on_account, processing, €0,00.
5. Korting naar 50%: geen order, next_run schuift een week, Alert `recurring_kost_iets_zonder_betaalweg`
   met datum, bedrag (EUR 6.09) en drie oplossingen; link `/customers/<id>/?tab=bestellingen`; bel toont de tekst.
6. Regressie: klant 50% met vinkje: geen kenmerk, gewone order op rekening €5,00.
7. Wijzigpagina als klant: 200, "Je hoeft niets te betalen." aanwezig, geen incassoknop.

Na de run: 0 testklanten en 0 nieuwe afspraken in de database (rollback bevestigd).
Niet gedekt: echte mailbezorging via Postmark en de bel als ingelogde bakker (2FA).
