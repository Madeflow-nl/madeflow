# MyParcel koppelen voor een bakker

## Wanneer

Een bakker verstuurt per post (pakket of brievenbuspakje) en wil labels maken vanuit MadeFlow, met de statusupdates van PostNL terug in de bestelling. De bakker heeft een eigen MyParcel-account en betaalt de labels zelf aan MyParcel.

## Vereisten

- [ ] De server heeft `VERVOERDER_MYPARCEL_ZICHTBAAR=True` (anders staat MyParcel niet in de keuzelijst). Staat standaard uit tot de echte test (zie `docs/features/verzendkoppeling.md`).
- [ ] De bakker heeft een MyParcel-account met een contract voor PostNL (pakket en, als hij dat gebruikt, brievenbuspakje).
- [ ] De bakker heeft in MadeFlow de rol eigenaar of beheerder (de kaart staat onder Instellingen, tab Koppelingen).
- [ ] Het afzenderadres in MyParcel klopt (MadeFlow stuurt geen afzender mee; MyParcel gebruikt dat van het account).

Check deze eerst. Als een vereiste niet klopt, stop en repareer dat voordat je verder gaat.

## Stappen

### Stap 1: API-key aanmaken in MyParcel

De bakker logt in op backoffice.myparcel.nl en maakt een API-key aan (Instellingen, Algemene instellingen, API). Exacte menunaam kan per MyParcel-versie verschillen; zoek op "API-key".

Verwacht: een lange sleutel. Die kopieert de bakker één keer; MadeFlow toont hem daarna nooit meer.

### Stap 2: MyParcel-mails naar de klant uitzetten

In MyParcel: de track & trace-mail aan de ontvanger uitzetten (Instellingen, Verzendinstellingen, e-mail aan ontvanger). MadeFlow stuurt zelf de mail "onderweg" met de eigen statuspagina. MadeFlow stuurt het e-mailadres van de klant ook niet mee bij een heen-zending, dus MyParcel kan hem niet mailen; deze stap is de tweede zekering.

### Stap 3: Key invullen en testen

In MadeFlow: Instellingen, tab Koppelingen, kaart Vervoerder. Kies MyParcel, plak de key, klik Koppelen.

Verwacht: "Gekoppeld". MadeFlow controleert de key en abonneert zich automatisch op de statusupdates (`shipment_status_change`) met de eigen webhook-URL. Mislukt een van beide, dan blijft de koppeling uit en staat de reden op de kaart.

### Stap 4: Controleren dat de webhook staat

In MyParcel onder de API-instellingen (webhooks) staat één abonnement `shipment_status_change` naar `https://madeflow.nl/webhooks/vervoerder/<id>/<token>/`. Deel die URL nergens: het token erin is de sleutel. Opnieuw koppelen maakt geen tweede abonnement.

### Stap 5: Eerste testzending

Een echte bestelling per post (bijvoorbeeld aan jezelf), in MadeFlow onder Bestellingen (filtermenu: Alleen per post), via het rijmenu label maken en printen. In MyParcel verschijnt de zending met het ordernummer als referentie. Wil je hem niet verzenden: in MyParcel annuleren of laten crediteren (een label waarvan de barcode niet gescand is, kan MyParcel crediteren; zie hun voorwaarden).

## Verificatie

- De zending heeft in MadeFlow een label (PDF) en, zodra MyParcel hem registreert, een barcode.
- Na de eerste scan van PostNL staat de bestelling op "Onderweg" en kreeg de klant de mail met de knop naar de eigen statuspagina.
- In de activiteitenlog: "vervoerder_gekoppeld".

## Rollback

In MadeFlow op de kaart Vervoerder: Loskoppelen. Labels maken stopt direct; bestaande zendingen blijven staan. In MyParcel het webhook-abonnement verwijderen en de API-key opnieuw genereren (dat maakt de oude ongeldig).

## Waarschuwingen

- Een retourlabel (fase retour) stuurt wél het e-mailadres van de klant naar MyParcel, omdat MyParcel dat voor een retour eist. Zie `docs/features/verzendkoppeling.md`.
- Grote batches labels (meer dan 25 tegelijk) laat MyParcel liever asynchroon lopen; MadeFlow haalt per zending één A6-label op en voegt ze zelf samen.

## Bronnen

- developer.myparcel.nl/api-reference (authenticatie, shipments, webhooks, data types), nagelopen 5 okt 2026
- `docs/features/verzendkoppeling.md`, sectie MyParcel
