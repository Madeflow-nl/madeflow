# Kassa: tafel annuleren, rustige tafelkleur, open tafels als schuifpaneel

Plan: `docs/plans/archive/PLAN_KASSA_TAFELS_QV.md`. Mockup: `docs/mockups/kassa_tafels_voorstel.html`.

## Waarom

Op de Korenschoof-kassa stonden twee tafels wekenlang open (Tafel 1 sinds 20 september, Tafel 2 sinds
24 september) omdat de verkoop anders was aangeslagen. De kassa liet ze niet los: "Tafel vrijgeven"
werkt alleen als de bestelling niet meer open staat, en een tafel zonder regels kan niet bestaan.
Afrekenen zou omzet boeken die er nooit was.

## Tafel annuleren

**Wie:** alleen de eigenaar (`TenantStaff.ROLE_OWNER`). Een medewerker ziet de knop niet en krijgt 403
op het endpoint.

**Wat er gebeurt:**
- de bestelling gaat naar `cancelled`, met de reden als `cancellation_reason`;
- de tafel is daarna vrij (`current_order` leeg, `at_open_table` uit);
- een regel in het activiteitenlog: `tafel_geannuleerd`, met reden, bedrag en ordernummer.
- een opzijgezette pinpoging (nog pending) gaat lokaal op geannuleerd, net als bij annuleren in de backoffice; een betaalde betaling wordt nooit geraakt.

Tafel en bestelling gaan allebei op slot (`select_for_update`), zodat een ronde die tegelijk op een ander apparaat wordt bijbesteld niet stil meevervalt: de check op het bedrag ziet hem dan wel. Bekend open venster: een QR-betaling starten neemt geen tafel-lock, dus annuleren precies tijdens het starten van een QR is niet volledig afgedekt.

**Wat er niet gebeurt:**
- geen mail: annuleren is een handeling van de bediening, geen bericht aan een gast (zelfde keuze als samenvoegen);
- geen dagomzet- of boekhoudcorrectie: een lopende tafel is `not_paid` en staat in geen enkele dagomzet.

**Wanneer het geweigerd wordt** (niets gewijzigd):
- lege reden;
- de tafel is vrij;
- de bestelling staat niet meer open (dan is "Tafel vrijgeven" de weg);
- er is al iets betaald (een deelbetaling): dan moet er geld terug, en dat pad bestaat hier niet;
- er loopt een betaling (pin, QR, bitcoin);
- de tafel heeft intussen een andere bestelling of een ander bedrag dan in het venster stond;
- de bestelling mag niet naar geannuleerd (bv. `failed` na een mislukte betaling).

**Endpoint:** `POST /api/tables/cancel/` met `{"table_id": <id>, "order_id": <id>, "bedrag": "<openstaand>", "reden": "<tekst>"}`. `order_id` en `bedrag` zijn wat in het venster stond (het venster haalt eerst een verse stand op): is de tafel intussen afgerekend en opnieuw geopend, of is er bijbesteld, dan volgt een 409 in plaats van dat er meer vervalt dan de eigenaar zag. Het venster sluit bij elke tafelwissel. Antwoorden:
200 `{table_id, naam}`, 400 bij een lege reden of ongeldige invoer, 403 voor niet-eigenaars, 409 met
een leesbare melding bij een weigering.

Code: `kassa/services/tafel_annuleren.py` (`cancel_table`), `kassa/serializers.py`
(`TableCancelSerializer`), `kassa/views_tafelplan.py` (`table_cancel`).

## Tafelkleur

Het tafelpaneel is wit zoals het gewone mandje, met een kopbalk in de accentkleur
(`--color-accent` met `--color-text-button`) en een accentrand links. Eerder was het hele paneel
`--color-text-accent` met `--color-text-button`: bij Korenschoof donker op donker (3,4:1). Gemeten met Korenschoof-kleuren
in WebKit: paneel 12,4:1, kopbalk 9,2:1, afrekenknop 9,2:1, knop "Tafel annuleren" 4,46 tot 4,50:1, daarom op 19px vet (grote tekst volgens WCAG, eis 3:1).
Code: `static/css/kassa/tafel_paneel.css`.

## Open tafels: rand aan de zijkant en schuifpaneel (tablet)

- Rechts een rand van 56 px die tegen de schermrand ligt, even hoog als assortiment en mandje (geen los blok;
  keuze van de productowner 11 okt 2026, mockup `docs/mockups/kassa_tafels_rand_voorstel.html`). Bovenaan een klembord-icoon,
  daaronder per open tafel de korte naam en onderaan het aantal (ook "0").
- Korte naam (`kort` in `/api/tables/`), uniek over alle tafels van de zaal: "Tafel 2" wordt "2",
  "Terras 1" wordt "T1"; botsen ze, dan twee letters ("Te1", "Tu1"); botst dat nog, dan de volle naam;
  zonder nummer de eerste drie tekens. Code: `kassa/services/tafel_kortenaam.py`.
- Een tik op het icoon of ergens op de rand opent of sluit het paneel "Open tafels" (320 px); een tik op een nummer opent het. Het paneel
  schuift van rechts naar links naar binnen, op dezelfde hoogte als de kolommen (de kop met Kassa/Orders/Zaal blijft
  vrij), en de rand schuift mee als handvat. Sluiten: icoon, kruisje, tik op de backdrop of Escape. Een tik op een
  tegel opent die tafel en sluit het paneel. Direct openen vanuit de rand komt later (keuze van de productowner: voor nu eerst het paneel).
- In de rand: de tafel die nu open staat is gevuld in de accentkleur; lang stil krijgt een oranje rand.
- Telefoon: ongewijzigd (pil-rij). Zaal-tab: geen rand, en de kolom Open tafels daar blijft zoals hij was (alleen de Kassa-tab krijgt het schuifpaneel, `schuifpaneel=True` in `verkoop.html`).
- Code: `templates/kassa/_open_tafels_balk.html`, `templates/kassa/_open_tafels.html`,
  `static/css/kassa/open_tafels.css`, `tafelsPaneelOpen` in `static/js/kassa/tafel_paneel.js`.
