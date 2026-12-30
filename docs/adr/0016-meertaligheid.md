# ADR-0016: MadeFlow bruikbaar in Nederlands, Engels, Duits en Frans

- **Status**: Geaccepteerd voor gerichte implementatie; nog niet vrijgegeven
- **Datum**: 2026-11-05
- **Vervangt**: ADR-0010, uitsluitend het uitstel van meertaligheid
- **Context**: De productowner heeft het aangescherpte taalplan en de lokale uitvoering goedgekeurd.

## Context

Klanten en medewerkers moeten de bestaande webshop, backoffice, kassa en bijbehorende
communicatie zelfstandig in EN/DE/FR kunnen gebruiken. Alleen knoppen vertalen is onvoldoende:
ook uitleg, fouten, eigen productinhoud, mails en documenten bepalen of een taak lukt.
Nederlands blijft beschikbaar en blijft de brontaal. Dit besluit is geen claim dat de
ondersteuning al gebouwd, taalkundig beoordeeld of publiek beschikbaar is.

## Beslissing

### Eén gerichte uitvoering met gezamenlijke vrijgave

Gebruik Django/gettext voor Python/templates (`django`) en JavaScript (`djangojs`).
Gebruik hele zinnen, benoemde placeholders, context en passende meervouden. Taalcodes zijn
`nl`, `en`, `de`, `fr`; technische codes, IDs en statuswaarden worden niet vertaald.

Geïnstalleerde catalogi en toegestane nieuwe taalkeuze zijn aparte zaken. Een tenant begint
met NL. EN/DE/FR komen samen beschikbaar nadat alle drie complete taakdekking en beoordeling
hebben. Een browserheader, cookie of profiel mag deze vrijgave niet omzeilen. Historische
communicatie behoudt de vastgelegde ondersteunde taal, ook na intrekken van nieuwe taalkeuze.

Statische JS-catalogi worden tijdens de imagebuild voorbereid, vóór afhankelijke scripts
geladen en via bestaande static-opslag gehasht. Geen dynamisch catalogusendpoint of bredere
auth-uitzondering. Requesttaal respecteert hosttenant en gecontroleerde sessie-identiteit.

### Klanttaal, werktaal en historie gescheiden

De klant heeft een eigen voorkeur; de medewerker een voorkeur op de actieve tenantrelatie.
Een order bewaart klanttaal. Een vaste bestelling bewaart de taal voor toekomstige orders.
Facturen bewaren documenttaal en historische regeltekst; deelcredits behouden oorspronkelijke
tekstmetadata met de bestaande correctiehoeveelheden en afronding.

Orderregels bewaren de getoonde product-, variant- en optietekst met echte taal en bronversie.
Checkout controleert de weergaveversie; gewijzigde uitleg vraagt opnieuw bevestigen voordat
een order, betaling of mail ontstaat. Oude regels zonder bewijs blijven expliciet legacy.

Mail legt vóór verzending een duurzame context per bestaand logisch event en ontvanger vast.
Queue, directe mail, providertracking en herstelpaden hergebruiken die identiteit en taal.
Taal is geen nieuwe deduplicatiesleutel. Oude payloads zonder taal blijven NL.

### Inhoud vooraf leveren, geen vertaalproduct

Benodigde eigen teksten krijgen gecontroleerde vertalingen met echte objectkoppelingen,
veldallowlist, tenant, bronhash en versie. Een beperkte import biedt dry-run en controleert
de bron opnieuw bij toepassen. Het Nederlandse bronveld blijft bestaan. Ontbrekende of
verouderde vertaling valt herkenbaar op NL terug; essentiële onbegrijpelijke uitleg blokkeert
vrijgave. Voorbereide inhoud mag vóór vrijgave in ondersteunde talen worden aangeleverd.

Geen vertaalknop, AI-provider, vertaaljobs, quota of vertaalbeheerinterface. Geen verandering
aan valuta, BTW, afronding, tijdzone, URL-slugs, technische exports of bestaande rollen.

## Alternatieven overwogen

- NL-only behouden: past niet bij de bevestigde behoefte aan zelfstandig gebruik.
- Alleen webshopteksten vertalen: laat medewerkers, mails en documenten onvoldoende bruikbaar.
- Talen los publiceren: afgewezen; de gebruiker koos gezamenlijke EN/DE/FR-vrijgave.
- Vertaalbeheer als productfunctie: expliciet buiten de bevestigde scope.
- Eén grote vertaalwijziging: moeilijk te beoordelen; catalogi tellen mee in kleine commits.

## Gevolgen

De eerdere conventie die gettext verbood vervalt voor dit gerichte project. De bestaande
schrijfnorm blijft. Nieuwe of gewijzigde gebruikerstekst krijgt binnen de afgesproken
taalbatches alle benodigde vertalingen en controle, zonder opportunistische brede refactors.
De afzonderlijke specs begrenzen techniek, bronmarkering en catalogusdelta per commit.

Vrijgave vraagt naast tests ook volledige taakproeven en taalvaardige beoordeling in EN/DE/FR.
Gevoelige inhoud en historische documenten worden niet achteraf herschreven. Lokale uitvoering
geeft geen toestemming voor merge, deploy, echte mail, betaling of productie-import.

## Bronnen

- [Voorgaand besluit](0010-nl-only-i18n-uitgesteld.md)
- [Featurecontract](../features/meertaligheid.md)
- Goedgekeurd plan
- Uitvoerspecificaties
