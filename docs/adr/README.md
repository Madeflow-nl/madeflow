# Architecture Decision Records (ADRs)

Een ADR legt één architecturale beslissing vast: de context, de keuze, de alternatieven die zijn overwogen, en de gevolgen. Het is een historisch document: eenmaal geschreven raak je de tekst niet meer aan, behalve om de status te updaten (Geaccepteerd → Vervangen → etc.).

## Doel

Over een jaar wil je kunnen begrijpen waarom iets in de codebase is zoals het is. Git blame vertelt je wie iets schreef, niet waarom. ADRs vertellen het waarom, expliciet en met alternatieven die NIET zijn gekozen. Dat voorkomt dat iemand over een jaar het wiel opnieuw uitvindt en tegen dezelfde muren aanloopt.

ADRs zijn verplicht voor elke niet-triviale architecturale keuze tijdens de rebuild, conform `docs/plans/PLAN_REBUILD_UITVOERING.md` Tier 1.2.

## Wanneer wel, wanneer niet

**Wel een ADR**:
- Keuze tussen twee of meer plausibele aanpakken (bijv. Django Forms vs DRF Serializers, forward-merge strategie, file-size baseline aanpak)
- Regel of conventie die het hele team bindt (bijv. "geen DRF DEFAULT_PERMISSION_CLASSES")
- Werkwijze-aanpassing die een bestaande regel bijstelt of toevoegt
- Beslissing die over een jaar niet meer uit de code af te leiden is

**Geen ADR**:
- Implementatiekeuze die direct uit de code volgt (bijv. welke function naam, welke helper file)
- Eenvoudige refactor zonder trade-off
- Bugfix of correctie

## Nummering en naamgeving

- Sequentieel nummer met 4 cijfers, beginnend bij 0001
- Bestandsnaam: `NNNN-titel-met-streepjes.md`, bijv. `0001-werkwijze-eerste-bijstelling.md`
- Nummer wordt nooit hergebruikt, ook niet als een ADR wordt afgewezen of vervangen
- Nieuwe ADR? Kijk naar het hoogste bestaande nummer en ga +1

## Status-semantiek

Elke ADR heeft een status in de header:

- **Geaccepteerd** - geldig, in werking
- **Vervangen door ADR-NNNN** - oudere ADR die door een nieuwere is vervangen. De oude blijft bestaan voor historische context
- **Afgewezen** - voorstel dat nooit in werking is gegaan. Zeldzaam, maar bewaar de discussie voor historisch nut
- **Voorgesteld** - in discussie, nog geen akkoord

Een ADR-bestand wordt nooit verwijderd. De status verandert, het bestand blijft.

## Format

Zie `TEMPLATE.md` voor het skelet. Minimaal vereiste secties:

1. **Header** - status, datum, context (één zin per veld)
2. **Context** - wat is er aan de hand, waarom nu een beslissing
3. **Beslissing** - wat is er besloten, expliciet en ondubbelzinnig
4. **Alternatieven overwogen** - andere opties en waarom niet
5. **Gevolgen** - positief en negatief, wat verandert er in de praktijk
6. **Bronnen** - verwijzingen naar gerelateerde documenten en code

## Bestaande ADRs

Per 2026-09-02:

- [`0001-werkwijze-eerste-bijstelling.md`](0001-werkwijze-eerste-bijstelling.md) - DoD regel "geen file >400" herformuleerd naar "geen nieuwe >400, bestaande mogen niet groeien netto" na dry-run 1
- [`0002-drf-serializer-als-form-equivalent.md`](0002-drf-serializer-als-form-equivalent.md) - DRF Serializers tellen als Form-laag voor DRF endpoints, plus business rule validatie in twee lagen (Serializer/Form + Service)
- [`0003-forward-merge-strategie.md`](0003-forward-merge-strategie.md) - Tier 2 commits continu naar main mergen zodra DoD-groen, Tier 3+ blijft op feature tot per-module merge
- [`0007-size-budget-backstop-en-krimpende-worklist.md`](0007-size-budget-backstop-en-krimpende-worklist.md) - per-file size-ledger vervangen door per-extensie backstop + bevroren krimpende worklist; supersedet het mechanisme van ADR-0001
- [`0008-statische-tenant-scoping-check-ipv-runtime-manager.md`](0008-statische-tenant-scoping-check-ipv-runtime-manager.md) - tenant-scoping afgedwongen met een statische test-tijd check i.p.v. de kapotte runtime SafeTenantManager; guardrails-check rapporteert nu de echte violations
- [`0009-determinisme-frozen-time-mixin.md`](0009-determinisme-frozen-time-mixin.md) - tijd-afhankelijke tests deterministisch via `FrozenTimeMixin` (Django-bronniveau, geen freezegun) + weekdag-afleiding-guardrail
- [`0010-nl-only-i18n-uitgesteld.md`](0010-nl-only-i18n-uitgesteld.md) - MadeFlow blijft NL-only, geen i18n-laag nu; toekomstige route = gerichte AI-veeg + content-vertaalveld; schrijfnorm "hele zin met placeholder" als zachte conventie
- [`0011-secret-management-sops-age.md`](0011-secret-management-sops-age.md) - platform-secrets versleuteld in git met SOPS+age (host-decrypt bij deploy, age-key per omgeving, 3 recipients, make-target-interface); Vault/Doppler en webscherm afgewezen
- [`0012-mail-provider-agnostisch.md`](0012-mail-provider-agnostisch.md) - transactionele mail van Mailgun naar Postmark + provider-agnostische ontvangkant via Anymail's tracking-signaal; globale EMAIL_PROVIDER-default + per-tenant override (canary), additieve velden, fail-closed webhook, structured-first bounce-classificatie; dedicated IP en eigen JSON/HMAC-parsing afgewezen
- [`0013-oven-screen-device-auth.md`](0013-oven-screen-device-auth.md) - dedicated `OvenScreen`-credential voor precies één GET-route; eigen principal, tenantgescope hashlookup, generieke 401, revocation en read-only requestpad zonder de globale session-only DRF-default te verbreden
- [`0014-dagomzet-externe-verkoopfactuur.md`](0014-dagomzet-externe-verkoopfactuur.md) - dagomzet vanaf 1 okt 2026 als Moneybird-externe verkoopfactuur met btw-code en grootboek per regel, betaling per methode (Mollie op tussenrekening-grootboek), documenttype per record, Moneybird-afronding leidend, eindtoets btw-rapport == MadeFlow-verwachting; memoriaal met btw-codes, sales_invoice en herboeken afgewezen
- [`0015-winkelpaginas-op-het-hoofddomein-via-proxy.md`](0015-winkelpaginas-op-het-hoofddomein-via-proxy.md) - winkelpagina's van een bestelmodule-winkel op het hoofddomein via reverse proxy met geheime header; 301 en canonical uit de tenant; deels vervangen door ADR-0016
- [`0016-winkelpaginas-in-de-webshop.md`](0016-winkelpaginas-in-de-webshop.md) - winkelpagina's op het bestel-domein in het webshopjasje met één mandje; tenantschakelaar `winkel_op_hoofddomein` via `publiek_domein()`; 301 vanaf de website; terugweg = schakelaar aan
- [`0017-ovenwekker-meldt-afgeronde-bak.md`](0017-ovenwekker-meldt-afgeronde-bak.md) - de ovencredential mag naast de weekroute precies één schrijfroute gebruiken om een afgeronde bak te melden: vier velden, idempotent op bak-id, eigen rem, manifest versie 2 met product-id; vult ADR-0013 aan
- [`0018-agent-ingang-eigen-auth-schema.md`](0018-agent-ingang-eigen-auth-schema.md) - tweede eigen auth-schema `Agent` voor AI-assistenten, alleen op routes onder `/api/v1/agent/`, elk geregistreerd; principal is de sleutel (scopes, verloop max 90 dagen, hash-only, maker moet owner blijven); schrijven alleen in twee stappen zonder mail, geld of status; oproeplog als bewuste afwijking van ADR-0013 Regel 6; noodschakelaar in twee lagen
- [`0019-agent-brede-sleutel-ontgrendeling-logboek.md`](0019-agent-brede-sleutel-ontgrendeling-logboek.md) - scope `beheer` (alles behalve de rode lijst), alleen na dagelijkse TOTP-ontgrendeling met het device van de maker; direct schrijven met terugzetten als uitzondering op ADR-0018 Regel 5, twee stappen blijven voor mail, prijs, status, annuleren en publiceren; klanttekst-rem; logboek alleen-toevoegen met hashketen, nachtelijk anker en controle; app op een databaserol zonder superuser; Regel 8: aparte inkoopsleutel (`inkoop.lezen`/`inkoop.schrijven`, max 30 dagen) zonder TOTP, direct schrijven binnen servergrenzen 1-4, rem 200 per uur, elke schrijfactie in het logboek
- [`0020-pinterminal-aanbieder-neutraal.md`](0020-pinterminal-aanbieder-neutraal.md) - een pinpoging is aanbieder-neutraal: één levensloop, zeven uitspraken, zeven regels over het geld, logboek met één deur voor overgangen; een aanbieder is alleen een stekker (Mollie eerst, CCV volgt); bouwt voort op ADR-0012
- [`0021-boekingenlijst.md`](0021-boekingenlijst.md) - de dagomzet en de dagomzet-correctie staan eerst als onveranderlijke regel in MadeFlow en versturen is een losse stap: gewijzigde inhoud is een nieuwe regel tot de eerste verzendpoging, daarna ligt de bron vast en is elke wijziging een correctie; eerst meeschrijven voor elke bakkerij met een koppeling, dan verstuurt Exact vanaf de lijst; facturen, teruglezen en Moneybird later; bouwt voort op ADR-0014 en ADR-0020
- [`0022-een-afspraak-per-boekhoudpakket.md`](0022-een-afspraak-per-boekhoudpakket.md) - de gedeelde boekhoudlaag praat met één afspraak per pakket (`AccountingProvider` met `Capabilities`) in plaats van met takken per pakket; Exact Online is het eerste pakket op de afspraak, Moneybird en SnelStart verhuizen later; het aantal `provider ==`-takken is bevroren in een test
- [`0023-receptversies-live-is-in-gebruik.md`](0023-receptversies-live-is-in-gebruik.md) - receptversies: de live recepttabellen zijn altijd de versie in gebruik (geen lezer verandert), een proef is een snapshot in `RecipeVersion`; in gebruik nemen schrijft via de bestaande services, met ingangsdatum; elk recept eigen versies; herleidbaarheid via de geldigheid per versie en de bakdatum; schakelaar per bakkerij
- [`0024-kassa-apparatuur-is-een-stekker.md`](0024-kassa-apparatuur-is-een-stekker.md) - kassa-apparatuur is een stekker: de kassa vraagt een handeling (print bon voor soort X, open la), de server kiest de printers en maakt ESC/POS per printerprofiel, een dunne printbrug (eerst in de Android-kassa-app, één per zaak, lease voor reserve) stuurt de bytes over netwerk, USB, Bluetooth of serieel; scherm vervangbaar, geen merkbinding; pinnen blijft ADR-0020; alleen bouwen wat een klant gebruikt
- [`0025-elke-vraag-bij-een-product-is-een-keuzelijst.md`](0025-elke-vraag-bij-een-product-is-een-keuzelijst.md) - elke vraag bij een product is een keuzelijst: één bouwsteen (keuzes met optionele meerprijs en getal), de koppeling met het product bepaalt minimum, maximum en herhaling, geen vaste betekenissen in de code en één generiek rapport, antwoorden met de naam van toen, geen voorwaarden of lijsten in lijsten, de bestaande productopties gaan erin op
- [`0026-website-leest-alleen-de-stekkerdoos.md`](0026-website-leest-alleen-de-stekkerdoos.md) - een website leest alleen de stekkerdoos: `site_gegevens` is één request-vrije, platte bron met contract v1 dat alleen groeit; een ontwerp of maatwerk is een map zonder Python die alleen `site` leest; maatwerk uit de privé-repo; alleen wat al publiek is (consumentenprijs, geen feedbacktekst); zie ook `docs/reference/STEKKERDOZEN.md`
- [`0027-een-rekenbron-rekenwijze-per-deeg.md`](0027-een-rekenbron-rekenwijze-per-deeg.md) - recepten rekenen uit één bron: de opgeslagen vorm; rekenwijze per deeg en per koppel (`pct`, `gram`, `rest`), leeg = de motor raadt zoals voorheen; één schrijver die alleen het verschil wegschrijft; het scherm toont het rekenblad van de server en stuurt alleen wijzigingen; harnas als poort
- [`0028-een-rekenweg.md`](0028-een-rekenweg.md) - één rekenweg: `bereken(recept, vraag)` is de enige ingang naar de motor (gesloten vragen: standaardbatch, bestelling, batch), een recept is een batch, `pas_toe` de enige opslagregel, het scherm rekent niet; vier sloten tegen terugkeer
- [`0029-geplande-taken-via-celery-beat.md`](0029-geplande-taken-via-celery-beat.md) - geplande taken via Celery Beat met één takenlijst in code, eigen begrensde workers, slot per taak in Redis, melding bij een gedode worker en de schakelaar `PLANNING_BRON=cron|beat`

Elk van deze is een bruikbaar template. Kopieer er een en pas hem aan voor een nieuwe beslissing.

## Niet in scope voor ADRs

- **Product-beslissingen** (bijv. welke features gebouwd worden) - die horen in de ROADMAP of plan-documenten, niet in ADRs
- **Incidenten en postmortems** - die horen in `docs/runbooks/` of een apart postmortem-document
- **Feature-specifieke keuzes** - die staan in `docs/features/<naam>.md` als "Wat je hier niet moet doen"

ADRs gaan over het fundament waarop de codebase staat, niet over elke implementatie-keuze.
