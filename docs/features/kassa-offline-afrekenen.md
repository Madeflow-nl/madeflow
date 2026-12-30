# Kassa offline afrekenen

**Status:** live, per bakkerij aan te zetten (`offline_kassa_enabled`). Aan voor Korenschoof sinds 19 nov 2026.
Getoetst op de featureserver in Chromium en WebKit (orders 4179 pin en 4189 contant, elk precies één keer).
Niet getoetst op een echte iPad.

| Versie | Wat erbij kwam |
|---|---|
| v2.156.0 | Offline afrekenen met contant en pin zonder terminal, wachtrij op het apparaat |
| v2.162.3 | Een uitgelogde kassa telt niet meer als offline; de wachtrij zegt waarom hij wacht |
| v2.163.0 | Eerste tik na een verlopen sessie gaat meteen naar het pin-scherm |
| v2.164.1 | Een offline verkoop telt op de dag van afrekenen; de nachtrun pakt nakomers op |

Samenhang: [backoffice offline lezen](backoffice-offline-lezen.md) (bestellingen en bakplanning),
[kassa pincode-login](kassa-pincode-login.md) (sessie en pin-scherm),
[dagomzet robuust](dagomzet-robuust.md) (nakomers), [volledige backoffice offline](backoffice-offline.md) (plan, nog niet gebouwd).

## Wat het doet

Valt internet of de MadeFlow-server weg, dan blijft de kassa afrekenen met **contant** en
**Pin zonder terminal** (het bedrag toets je zelf in op het pinapparaat). De kassa bewaart de
verkoop op het apparaat, toont "Verkoop bewaard" en bovenaan "N verkopen wachten op
verbinding met MadeFlow". Zodra MadeFlow weer bereikbaar is gaan de verkopen vanzelf door,
in volgorde, en verdwijnt de melding. Herladen zonder verbinding werkt ook: de kassa-shell en
de productkiezer zijn bewaard.

Per bakkerij aan of uit: `Tenant.offline_kassa_enabled` (Django admin > Offline werken).
Standaard uit. Los van `offline_lezen_enabled` (backoffice lezen), omdat dit over geld gaat.

## Voor de winkel: wat je ziet en wat je doet

| Je ziet | Wat er aan de hand is | Wat je doet |
|---|---|---|
| Balk bovenaan "Offline." of "Geen verbinding met MadeFlow.", met "Afrekenen met contant of pin zonder terminal kan gewoon" | Internet of MadeFlow is weg | Gewoon doorverkopen met **Contant** of **Pin zonder terminal** |
| Na afrekenen "Verkoop bewaard" | De verkoop staat op dit apparaat | Niets; hij gaat vanzelf door |
| "N verkopen wachten op verbinding met MadeFlow." | Nog geen verbinding | Niets; de kassa probeert elke 20 seconden |
| Rood: "N verkopen wachten: de kassa is uitgelogd. Herlaad de kassa en voer je PIN in" | Wel verbinding, maar de kassasessie is verlopen | Kassa herladen, PIN invoeren; de verkopen gaan daarna vanzelf door |
| "De kassa is uitgelogd. Voer je PIN opnieuw in; het mandje blijft bewaard." | Afrekenen op een uitgelogde kassa | PIN invoeren en opnieuw afrekenen; het mandje staat er nog |
| "… MadeFlow geeft even een fout. Ze gaan vanzelf door; blijft dit staan, bel MadeFlow." | De server antwoordt met een fout | Even wachten; blijft het staan, MadeFlow bellen |
| Rood: "N offline verkopen zijn geweigerd, kijk in Geschiedenis of bel MadeFlow." | De server weigerde de verkoop (bijv. ouder dan zeven dagen) | In Geschiedenis kijken of MadeFlow bellen; de verkoop staat niet in de omzet |

Pinnen bij een storing: tik het bedrag zelf in op de pinterminal en kies op de kassa
**Pin zonder terminal**. De gewone **Pin**-knop werkt offline niet.

Niet doen zolang er verkopen wachten: de browsergegevens wissen, de kassa-app verwijderen
of op een ander apparaat verder willen. De wachtrij staat alleen op dit apparaat.

## Hoe het werkt

- `static/js/kassa/verkoop.js` → `finalizeSale` (contant / pin zonder terminal). Bij een
  netwerkfout (geen antwoord) zet `_bewaarOffline` de verkoop in de wachtrij met het tijdstip
  van afrekenen (`offline_afgerekend_op`). Een weigering van de server (400) blijft een gewone
  foutmelding. Is de kassa uitgelogd (doorverwijzing naar de login, 401/403), dan is er wél
  verbinding: niet in de wachtrij, maar "De kassa is uitgelogd. Voer je PIN opnieuw in"
  (`sessie.js` stuurt naar het pin-scherm). Zo ging het mis bij Korenschoof op 21 nov 2026: verkopen
  stonden als "wacht op verbinding" terwijl internet werkte.
- `static/js/kassa/wachtrij.js` → wachtrij in `localStorage` van dit apparaat. Doorsturen via
  het gewone `/api/checkout/` met **dezelfde idempotency-key**: een verkoop waarvan alleen het
  antwoord kwijt was, wordt niet dubbel geboekt. Probeert opnieuw bij `online`, bij het laden
  en elke 20 seconden. 400 = "probleem" (blijft staan, rode melding), 403/redirect/5xx of geen
  verbinding = later opnieuw. De melding zegt waarom ze wachten: geen verbinding, "de kassa is
  uitgelogd, herlaad en voer je PIN in" (rood) of "MadeFlow geeft even een fout".
- Server: `kassa/serializers.py` `CheckoutSerializer.offline_afgerekend_op` (buitendeur) en
  `kassa/services/offline_kassa.py` (regel + vangnet in `checkout_counter_sale`): gate aan,
  niet ouder dan zeven dagen, hooguit tien minuten in de toekomst. De order krijgt de notitie
  "Offline afgerekend op <tijd> (pin op los pinapparaat), doorgekomen op <tijd>."
- `static/js/kassa/sessie.js` controleert bij de eerste tik (hooguit eens per 3 seconden) en bij
  terugkeer naar het tabblad `GET /api/sessie/`. Verlopen sessie = meteen het pin-scherm, niet
  pas bij afrekenen. Zonder verbinding doet die controle niets. Zie [kassa-pincode-login.md](kassa-pincode-login.md).
- `static/js/kassa/autolock.js` vergrendelt niet zonder verbinding: het pin-scherm laadt dan
  niet en de kassa zou onbruikbaar worden.
- Service worker: dezelfde `/offline-sw.js` (`core/views_offline.py`), op de kassa-host met de
  kassa-paden (shell, productkiezer, brandkit). Nooit: login, pin, `/api/`.

## Grenzen (bewust)

- Pinnen met de pinterminal kan wel, maar niet via het kassascherm: de **Pin**-knop start
  de terminal via Mollie en dat lukt offline niet. Tik het bedrag zelf in op de terminal en
  kies op de kassa "Pin zonder terminal". QR en Bitcoin werken offline niet.
- Een offline verkoop telt op de dag van **afrekenen**, ook als hij dagen later doorkomt:
  `zet_offline_tijdstip` (`kassa/services/offline_kassa.py`) zet `completed_at` (dagomzet),
  `order_date` (rapportage) en `paid_at` (kassatelling) op het moment van afrekenen. Is die
  dag al gegenereerd, dan pakt de nachtrun hem op als nakomer
  (`orders/services/daily_revenue.py` `genereer_nakomers`, 7 dagen terug): samenvoegen als
  de dagomzet nog niet gepusht is, anders een plus-correctie op die dag. Een kassatelling die
  al gedaan is wordt niet herrekend (bevroren); daar kan dan een verschil staan.
- De prijs wordt bij het doorkomen door de server berekend. Is een prijs tussentijds
  gewijzigd, dan wijkt het bedrag af van wat de klant betaalde.
- De wachtrij staat onversleuteld in de browser van dat apparaat. Leeg de browseropslag
  niet zolang er verkopen wachten.
- Afhalen, nieuwe bestelling en tafels werken offline niet.
- Offline kan alleen een handmatige korting; een actiecode toetst alleen de server
  (`kortingMagOffline` in `verkoop.js`).
- Ontgrendelen met PIN kan niet zonder verbinding. Een kassa die al ontgrendeld is blijft
  offline werken (de autolock wacht).
- Safari/iPad niet op een echt apparaat getoetst.

## Testen

- `kassa/tests_services_offline_kassa.py`: tijdstipregels, gate-vangnet, notitie, drie keer dezelfde
  sleutel = één order en één betaling, view 200/400, `zet_offline_tijdstip`.
- `orders/tests_services_nakomers.py`: dag van afrekenen, samenvoegen, plus-correctie, de
  nachtrun pakt een nakomer op, niets dubbel.
- `kassa/tests_services_sessie.py`: `/api/sessie/` geeft 204 en verlengt niet; verlopen = naar login.
- Handmatig (lokaal, 18 nov 2026, Chromium, kassa-host `kassa.volle.localhost`): server
  gestopt, pin zonder terminal en contant afgerekend ("Verkoop bewaard", "2 verkopen wachten"),
  kassa herladen zonder server (shell blijft), server gestart: wachtrij leeg, twee orders met
  notitie in de database.
