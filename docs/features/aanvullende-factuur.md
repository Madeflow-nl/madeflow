# Aanvullende factuur bij een bijbestelling

> In aanbouw op branch `fix-bijbestelling-factuur` (19 dec 2026). Plan:
> `docs/plans/PLAN_AANVULLENDE_FACTUUR.md`. Nog niet op feature of in een release.

## Wat het doet
Bestelt een klant via de webshop iets bij op een bestelling waar al een factuur van is, dan maakt
MadeFlow automatisch een **aanvullende factuur** voor alleen wat erbij kwam. Die wordt gemaild en
geboekt zoals de eerste factuur. De originele factuur blijft zoals hij is.

- De aanvulling hangt aan het origineel via `Invoice.aanvulling_op` (zoals een creditfactuur via
  `credit_for`). Ze heeft geen eigen bestellingen: `factuur_orders(invoice)` in
  `orders/services/factuur_orders.py` geeft voor een gewone, credit- of aanvullende factuur de
  bestellingen waar ze bij hoort. Elke lezer (PDF, mail, boeking, kassa) gaat via die helper.
- Het verschil wordt per regel bepaald: aantal op de bestelling min wat op het origineel en eerdere
  aanvullingen staat. Erbij komt erop tegen de prijs van nu, eraf als min-regel tegen de gefactureerde
  prijs (zoals een creditregel: negatief aantal en bedrag). Het totaal is zo het nettoverschil; een ruil
  van 2 broden naar 1 brood + 1 stol factureert alleen de bijbetaling (koude blik 19 dec 2026, de productowner 1a).
  Creditfacturen van de bakker tellen niet mee: zo'n credit verlaagt wat geleverd wordt, niet wat besteld
  is. De automatische credits bij een klantverlaging (`bij_klantverlaging`, hieronder) tellen wel mee.
- Alleen als het totaal omhoog gaat ontstaat een factuur. Een verlaging krijgt een creditfactuur (hieronder).
- Betaald als het geld dat na het origineel binnenkwam het totaal dekt (`vrij_bedrag`, zie onder);
  anders open met betaallink.
- Niet voor kopiebonnen (`via_dagomzet`), op-rekening-bestellingen (verzamelfactuur), facturen voor
  meer bestellingen en gesplitste bestellingen: daar loopt de boeking anders.

## Waarom het bestaat
KRS-2026-3007 (dec 2026): de klant vroeg een factuur, bestelde daarna drie keer bij en betaalde die
bijbestellingen via iDEAL. Die 34,00 stond op geen factuur en ook niet in de dagomzet, want de
dagomzet slaat bestellingen met een eigen factuur over. Het geld was binnen maar nergens geboekt.

## Waar
- Model: `orders/models/invoice.py` (`aanvulling_op`, `is_aanvulling`), migratie 0138.
- Helper: `orders/services/factuur_orders.py`. Tests: `orders/tests_services_factuur_orders.py`.
- Service: `orders/services/aanvullende_factuur.py` (`te_factureren_verschil`, `maak_aanvullende_factuur`).
  Tests: `orders/tests_services_aanvullende_factuur.py`.
- Haak: aan het eind van `OrderEditService.update_order_lines_for_customer` (`orders/services/order_edit.py`),
  als `transaction.on_commit` naar `na_klantwijziging`. Met e-mailadres gaat de factuurmail (die de
  boeking in gang zet), zonder alleen `sync_or_queue_invoice`. Een fout breekt de wijziging niet en geeft
  één open melding `aanvullende_factuur_mislukt` aan de bakker. Kopiebon: niets (de dagomzet volgt de regels).
  Tests: `orders/tests_services_aanvullende_factuur_haak.py`.
- Leeskant: PDF-context (`orders/invoice_context.py`, regel "Aanvulling op: <nummer>"), mail
  (`invoice_email.py`), credit en terugstorten, CSV-export en de Moneybird-betaling
  (`mollie_candidates`: een aanvulling krijgt alleen betalingen van na zijn origineel, het origineel
  laat de bijbetalingen van daarna aan de aanvulling, `factuur_orders.betaling_hoort_bij`).
- Kassa (`kassa/services/factuur.py`): een open aanvulling maakt de bestelling weer te betalen.
- Betaald: `vrij_bedrag` = alles wat op de bestelling, het origineel en de aanvullingen binnen is min
  het origineel en de betaalde aanvullingen. De herinneringsrun (`send_invoice_reminders`) zet een open
  aanvulling eerst op betaald als er intussen genoeg binnen is (toonbank), in plaats van te herinneren.
  Tests: `orders/tests_services_aanvullende_factuur_leeskant.py`.
- Schermen: factuurdetail van een aanvulling toont de banner "Aanvullende factuur · Aanvulling op <nummer>"
  (`inv-detail-aanvulling`, accentrand); het origineel toont "Aanvullingen" met links; de betaalkaart van de
  bestelling toont een regel "Aanvullingen". Tests: `orders/tests_aanvullende_factuur_ui.py`.
- Eenmalig voor oude gevallen: `manage.py aanvullende_factuur <bestelnummer> --tenant <slug>` (proefrun),
  `--uitvoeren` maakt de factuur en stuurt hem naar de boekhouding, `--mail` mailt hem daarna.
  Tests: `orders/tests_services_aanvullende_factuur_command.py`.
- Betaallink en kassa (koude blik 19 dec 2026, de productowner 2b): de betaallink blijft. Betaalt de klant hem, dan
  legt `registreer_linkbetaling` het geld vast als betaling op de aanvulling (`metadata.bron =
  aanvulling_betaallink`) en telt `Order.outstanding_balance` het mee: aan de kassa staat dan niets meer
  open. Betaalt de klant eerst aan de kassa, dan zet `sluit_gedekte_aanvullingen` (bij de overgang naar
  afgehaald, `order_status.py`) de aanvulling op betaald en trekt de Mollie-link in; is die link intussen
  ook betaald of lukt intrekken niet, dan een melding aan de bakker. Tests:
  `orders/tests_services_aanvullende_factuur_kassa.py`.
- Toerekening in de boekhouding (koude blik 19 dec 2026, MIDDEL 3): `toegerekende_betalingen` verdeelt de
  bijbetalingen van na het origineel over de aanvullingen (oudste eerst; een betaling van precies het
  bedrag gaat voor; een aanvulling met eigen link- of bitcoinbetaling neemt niets). `mollie_candidates`
  gebruikt die lijst; Exact en SnelStart (`invoice_receipts`) boeken bij meer bijbetalingen elk apart.
  Tests: `orders/tests_services_aanvullende_factuur_toerekening.py`.
- Kleine punten koude blik 19 dec (LAAG): de PDF van een aanvulling noemt alleen haar eigen betalingen;
  het kortingsdeel van een regel gaat naar rato van de extra stuks (`credit_promo_fields`); `vrij_bedrag`
  trekt losse terugstortingen af, die via een creditfactuur niet (zoals `factuur_saldo`).
  Tests: `orders/tests_services_aanvullende_factuur_laag.py`.
- Kassabetaling in de boekhouding (koude blik hertest 19 dec, MIDDEL 7): sluit de kassa een aanvulling bij
  afhalen, dan hangt `_boek_kassabetaling` de kassabetaling van precies dat bedrag aan de aanvulling
  (`invoice`, `metadata.bron = kassa_factuur`, zoals "factuur betalen" aan de kassa) en vlagt de boeking;
  `record_receipts` boekt hem dan als kassa-ontvangst. Geen betaling van precies dit bedrag: melding aan
  de bakker om de ontvangst zelf te boeken. Het openstaand saldo telt die betaling via `aanvulling_betaald`
  mee; de orderlijst laadt `invoice__aanvullingen__payments` vooraf (geen query per order, LAAG 8).
- Tenant-scoping: de on_commit-stappen (`na_klantwijziging`, `_trek_link_in`) krijgen naast het id de
  tenant mee en filteren daarop (tenant-scoping-guardrail, 19 dec 2026).
- Verlaging (productowner 1a, 19 dec 2026): verlaagt de klant een bestelling met een betaalde factuur, dan maakt
  `crediteer_verlaging` (`orders/services/verlaging_credit.py`, vanuit `na_klantwijziging`) de creditfactuur
  voor de stuks die eraf gingen (nieuwste aanvulling eerst), met `bij_klantverlaging` (migratie 0139), boekt,
  stort terug (`start_credit_refund`, via Mollie waar de betaling daar liep) en mailt hem. Geen Mollie-route:
  melding `verlaging_zelf_terugbetalen`. Open factuur (een credit verlaagt het openstaande bedrag niet), ruil
  naar goedkoper, terugkomende verzendkosten, niet meer te crediteren, of al eerder geld teruggegeven (eigen
  creditfactuur of losse terugstorting, anders dubbel terug; koude blik H1): alleen melding `verlaging_na_factuur`. De reden noemt het nieuwe
  besteltotaal (anders is een tweede verlaging "dubbel"). Tests: `orders/tests_services_verlaging_credit.py`.
