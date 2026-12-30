# ADR-0019: Brede agent-sleutel met dagelijkse ontgrendeling en beveiligd logboek

- **Status**: Geaccepteerd (22 nov 2026)
- **Datum**: 2026-11-22 (aangevuld 2026-11-22 met Regel 8, inkoopsleutel)
- **Context**: Plan `docs/plans/PLAN_AGENT_BREDE_SLEUTEL.md` (besluiten 1-8 van de eigenaar, 22 nov
  2026); risicoanalyse in de vault (`security/agent-sleutel-volledige-toegang-risicoanalyse-2026-11.md`).
  Vult ADR-0018 aan en maakt een uitzondering op ADR-0018 Regel 5. Regel 8 volgt besluit 9 van
  dat plan en `docs/plans/PLAN_AGENT_INKOOP.md` (besluiten 1a-3a, grenzen 1-4, vondsten V-I1 t/m V-I6).

## Context

ADR-0018 gaf AI-assistenten een smalle ingang: bestellingen lezen en regels wijzigen, altijd in twee
stappen, zonder mail, geld of status. De eigenaar wil "makkelijker met het systeem praten": ook
recepten, producten, voorraad, inkoop, planning en website-inhoud, zonder voor elke kleine wijziging
te bevestigen.

Het argument van ADR-0018 tegen ruime rechten was vooral diefstal van de sleutel. Op dezelfde
laptop staat echter al een SSH-sleutel waarmee een AI-assistent via `manage.py shell` op productie
alles kan, inclusief mail en betalingen. Een brede sleutel vergroot het diefstalrisico dus niet;
hij is juist smaller dan die shell, met vaste tools, een log per actie en los intrekbaar.

Wat overblijft zijn drie risico's: vergissingen van de AI-assistent, prompt-injectie via klanttekst
(opmerkingen, adressen, geïmporteerde documenten), en goedkeur-moeheid bij de mens. Daarnaast moet
achteraf vast te stellen zijn wat er gebeurde, ook als iemand het log probeert te wijzigen.

De app draait op productie onder de `POSTGRES_USER` van het officiële Postgres-image, en dat is een
superuser (`docker-compose.prod.yml`). Een trigger of `REVOKE` beschermt een tabel dan niet tegen
de app zelf.

## Beslissing

### Regel 1: scope `beheer`, alles behalve de rode lijst

Er komt één nieuwe scope `beheer` naast de drie scopes van ADR-0018. Die dekt alle domeinen die
in het plan groen of oranje-plus zijn. De drie oude scopes blijven voor smalle sleutels en werken
ongewijzigd. Alleen een owner geeft `beheer` uit, met een verse 2FA-code (zoals ADR-0018).

### Regel 2: de rode lijst komt in geen enkele sleutel

Nooit via de agent-ingang: medewerkers, rollen, wachtwoorden, 2FA en sessies; agent-sleutels
uitgeven, verlengen of de scopes wijzigen; API-sleutels en tokens van koppelingen lezen of
wijzigen; uitbetalingen, IBAN, refunds, incasso-mandaten en kassa-afsluiting; bulk-export en
bulk-verwijderen; domein, 2FA-hoofdschakelaar, `agent_api_actief`, de anker-ontvanger en het
logboek zelf; alles van `platform_admin`. De lijst staat in één module (`api/services/rode_lijst.py`)
en wordt op twee lagen afgedwongen: in de service en met een guard-test over alle agent-routes.

### Regel 3: `beheer` werkt alleen na een dagelijkse TOTP-ontgrendeling

Een sleutel met `beheer` doet niets tot hij ontgrendeld is met een TOTP-code van het bevestigde
device van de maker. De ontgrendeling geldt tot 04:00 de volgende ochtend en hooguit 20 uur, en
hoort bij één sleutel. De code komt van de mens (die hem in de chat typt) en wordt nooit gelogd.
Een gestolen sleutel zonder de telefoon van de maker kan dus niets met `beheer`.

### Regel 4: uitzondering op ADR-0018 Regel 5, direct schrijven met terugzetten

Binnen `beheer` wordt een wijziging direct uitgevoerd, met de toestand ervoor en erna in het
logboek en een knop "Zet terug" in de backoffice. Twee stappen (voorstel, dan bevestigd uitvoeren)
blijven verplicht voor de oranje-plus-acties: mail naar een klant, prijzen, status en annuleren,
en publiceren van website-inhoud. Terugzetten wordt geweigerd als een mens het object daarna heeft
gewijzigd; dan toont het scherm het verschil.

Elke brede schrijfactie loopt door één wrapper (`agent_actie`) die de rode lijst toetst, de
klanttekst-rem toepast, het logboek schrijft en de domeinservice van de backoffice aanroept. Geen
eigen businesslogica in `api/`.

### Regel 5: klanttekst-rem

Heeft een sleutel in de huidige ontgrendeling klanttekst uitgeleverd gekregen, dan gaat elke
schrijfactie de 30 minuten daarna via een voorstel, ook als hij anders direct zou gaan. De server
houdt dit bij, niet de AI-assistent.

### Regel 6: beveiligd logboek

Naast het oproeplog van ADR-0018 komt `api.AgentLogboek`: één regel per actie (ook weigeringen,
ontgrendelen, pauzeren en controleren), zonder geheimen, TOTP-codes, telefoonnummers of
mailadressen. Beveiliging in lagen:

1. De app draait op een eigen databaserol zonder superuser (Regel 7) en heeft op het logboek
   alleen `SELECT` en `INSERT`; een trigger weigert ook voor de eigenaarsrol `UPDATE` en `DELETE`.
2. Een hashketen per tenant met een volgnummer zonder gaten, onder een advisory lock.
3. Elke nacht een anker (datum, aantal regels, laatste hash) per mail aan een per tenant ingestelde
   ontvanger, standaard leeg, en in de versleutelde offsite-backup.
4. Elke nacht een controle van de keten tegen de ankers. Bij een breuk volgen een alarmmail
   (onderwerp `[MadeFlow-alarm]`) en een pauze van alle sleutels van die tenant (ook inkoop en
   bestellingen: bij een beschadigd logboek schrijft geen enkele sleutel meer), tot een owner
   vrijgeeft. Vrijgeven legt de gesignaleerde breuk vast; daarna rekent de controle verder vanaf
   de vrijgave, zodat een nieuwe breuk weer alarm geeft en de oude niet elke nacht opnieuw.

Het logboek blijft 2 jaar staan; ruwe IP-adressen staan apart en worden na 180 dagen gewist
(`agent_oproeplog_opruimen`).

Aanvulling na de koude blik van 22 nov 2026: drie foute ontgrendelcodes in 24 uur zetten de sleutel
op pauze met een alarm, omdat de code langs hetzelfde TOTP-device gaat als de login van de eigenaar.
Klanttekst die een sleutel leest terwijl hij op slot zit, telt 30 minuten mee voor de rem van een
ontgrendeling daarna (Regel 5).

### Regel 7: aparte databaserol voor de app

De app, celery en cron verbinden met een rol zonder superuser, `CREATEDB` en `CREATEROLE`.
Migraties en de backup draaien onder de eigenaarsrol. Een check-command meldt het als de app toch
als superuser verbindt. Deze regel geldt voor de hele app, niet alleen voor de agent-ingang.

### Regel 8: inkoopsleutel, smal en zonder TOTP

Inkoop (pakbonnen en facturen als levering invoeren, koppelen en bevestigen) moet onbewaakt kunnen
draaien vanuit een geplande taak op de Mac van de eigenaar. Een dagelijkse TOTP-code past daar niet
bij. Daarom krijgt inkoop een eigen smalle sleutel, los van `beheer`:

- **Scopes** `inkoop.lezen` en `inkoop.schrijven`. Alleen een owner geeft ze uit, met een verse
  2FA-code zoals bij ADR-0018.
- **Aparte sleutel (V-I6).** Een sleutel met een inkoopscope kan niet ook `beheer` of een
  bestellingen-scope hebben (`bestellingen.lezen`, `bestellingen.regels`, `capaciteit.overrulen`).
  De server weigert die combinatie bij het uitgeven.
- **Looptijd hooguit 30 dagen (V-I6)**, in plaats van de 90 dagen van ADR-0018 Regel 4.
- **Geen TOTP-ontgrendeling**, een uitzondering op Regel 3. De brede sleutel blijft op slot.
- **Direct schrijven zonder voorstel.** Dat is een uitzondering op ADR-0018 Regel 5 en, omdat er
  geen "Zet terug" is, ook op Regel 4. Een bevestigde levering is in de backoffice niet meer te
  wijzigen, dus de server moet een foute bevestiging tegenhouden.
- **Klanttekst-rem geldt niet.** Regel 5 hangt aan een ontgrendeling, en die heeft de
  inkoopsleutel niet. De tekst in een aangeboden PDF komt van buiten. Een vervalste bon die
  instructies of verkeerde getallen bevat (V-I5) wordt opgevangen door grenzen 2 en 3 en door de
  melding aan de eigenaar na elke run.
- **Eigen rem van 200 schrijfacties per uur per sleutel**, apart van de 30 per uur van de
  bestellingen-scopes. Een inhaalronde had 51 leveringen met elk meerdere schrijfacties.
- **Elke schrijfactie een logboekregel** (Regel 6), ook een weigering op een grens, met levering-
  en regel-id's en nooit bestandsinhoud. In het activiteitenlog staan bon, herlezen, annuleren,
  koppelen en handmatig als "via agent <label>"; een bevestiging staat er als gewone bevestiging
  door de uitgever van de sleutel, en het logboek zegt dat de agent het deed.
- **Rode lijst (Regel 2) blijft gelden.** Buiten de scope vallen ook voorraadtelling, ingrediënten
  en recepten wijzigen, een bevestigde levering wijzigen en prijsakkoord op een inkoopfactuur.

**Servergrenzen.** Bevestigen gaat door één service `bevestig_levering`, die het scherm en de agent
allebei gebruiken (V-I1, geen tweede pad). Bevestigen weigert met 409 en een reden als:

1. `controle_status` niet `rond` is, tenzij de bon geen prijzen heeft;
2. een productregel meer weegt dan 400 kg (`MAX_REGEL_KG`, nog geen tenantinstelling);
3. van een gekoppelde regel het gewicht onbekend is: geen `netto_gewicht_g` en een bonhoeveelheid
   die niet in kg of g staat (besluit productowner 22 nov 2026; "250 kg" op de bon gaat door, zoals de
   massabalans hem telt);
4. het meegestuurde verwachte netto per gekoppelde regel meer dan 1% afwijkt van de server.

**Slimme controle en kostprijs (besluit productowner, 3 dec 2026).** Bevestigen zet de inkoopprijs door naar
`Ingredient.cost_per_kg`, ook via de inkoopsleutel. Dat is een uitzondering op "ingrediënten
wijzigen" hierboven, alleen voor dit ene veld en alleen via `bevestig_levering`. Is een prijs of
gewicht onlogisch (`sourcing/services/vragen.py`), dan weigert de server, noemt alleen de regel (geen prijzen) en
blijft de levering een concept tot de bakker in het scherm antwoordt. De agent geeft nooit
antwoorden mee. De herkomst staat in `IngredientChangeLog`.

Grens 1-3 zitten in `bevestig_levering`, grens 4 in de agent-service
(`api/services/agent_inkoop_schrijven.py`), die bij een weigering grens 1-4 samen noemt.

Grenzen 1-3 gelden ook in het scherm. Daar kan de bakker toch bevestigen, met een reden die in het
log komt; de agent kan dat niet. Grens 4 geldt alleen voor de agent. Een handmatige levering wordt
via de agent een concept en gaat langs dezelfde grenzen (V-I2). Uploaden gaat door een service
(V-I3) met dezelfde controles als het scherm: alleen PDF, hooguit 25 MB.

Per grens bewijst een negatieve test dat de bevestiging geweigerd wordt en de levering een concept
blijft: niet rond, te zwaar, geen netto-gewicht, en een afwijking van meer dan 1%. Daarnaast komen
er een test dat het scherm alleen met een reden toch bevestigt, een test dat een inkoopsleutel met
`beheer` of een bestellingen-scope niet uit te geven is, en een tenant-isolatietest per tool.

Aanleiding: op 18 nov 2026 zijn vier leveringen van één leverancier bevestigd met 62.500 kg per
regel. Het aantal stond al in kilo's en werd nog eens met de zakinhoud vermenigvuldigd. De
rekenfout is in de code hersteld, maar de bevestiging had het zelf moeten tegenhouden.

## Alternatieven overwogen

1. **Echt alles in de sleutel, zoals de SSH-shell.** Afgewezen omdat een vergissing of
   prompt-injectie dan ook medewerkers, koppelingssleutels of uitbetalingen kan raken, en die zijn
   niet terug te draaien.
2. **Eén generieke route die elk backoffice-formulier namens de owner uitvoert.** Afgewezen omdat
   daarmee de rode lijst en de registratie per route (ADR-0018 Regel 3) vervallen.
3. **Elke wijziging in twee stappen houden.** Niet gekozen omdat de eigenaar voorstellen niet
   naleest; bevestigen wordt dan een automatisme dat niets tegenhoudt. Terugzetten plus een
   leesbaar logboek beschermt beter.
4. **Een controle van de keten op de Mac van de eigenaar.** Niet gekozen (besluit eigenaar);
   de aparte databaserol en het mail-anker zijn de gekozen lagen.
5. **Alleen een trigger, zonder aparte rol.** Afgewezen omdat de app als superuser de trigger zelf
   kan weghalen.

## Gevolgen

**Positief**
- De AI-assistent hoeft niet meer via Chrome of de productie-shell; wat hij doet staat per actie
  in bakkerstaal in de backoffice en is terug te zetten.
- Een gestolen sleutel is zonder de telefoon van de maker waardeloos.
- De hele app draait niet langer als database-superuser.

**Negatief / risico**
- Directe wijzigingen zonder bevestiging: een fout recept of voorraad staat live tot iemand hem
  terugzet.
- Iemand met root op de server kan superuser worden en het logboek met keten en al herschrijven;
  alleen ankers die al in de mailbox van de ontvanger staan, verraden dat.
- De databaserol raakt deploy, migraties en backup op alle omgevingen.

- Een gestolen inkoopsleutel kan zonder telefoon leveringen bevestigen die de massabalans en de
  bio-trace raken (V-I6). Die schade blijft binnen grenzen 1-4, de rem en de 30 dagen looptijd.

**Mitigaties**
- Allergenen en EU-declaratie staan bij receptwijzigingen voor en na in het logboek.
- Alarmmail bij ontgrendelen vanaf een nieuw IP, een poging op de rode lijst, meer dan 30
  wijzigingen per uur, een mail naar een klant en een breuk in de keten.
- De databaserol wordt met een terugvalweg uitgerold (alleen env, geen code).

**Open**
- OAuth in plaats van een sleutel blijft buiten scope (ADR-0018).

## Bronnen

- `docs/plans/PLAN_AGENT_BREDE_SLEUTEL.md` - besluiten, rode lijst, logboek-lagen, UI-anker
- `docs/adr/0018-agent-ingang-eigen-auth-schema.md` - Regel 5 (twee stappen) en Regel 6 (oproeplog)
- `docs/features/agent-ingang.md` - dreigingsmodel D1-D12 en runbook
- `docker-compose.prod.yml` - de app gebruikt `POSTGRES_USER` (superuser)
- `accounts/services/hercontrole.py` - TOTP-controle via het device van de gebruiker
