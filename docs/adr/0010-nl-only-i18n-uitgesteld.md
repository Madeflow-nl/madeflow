# ADR-0010: MadeFlow is NL-only, i18n bewust uitgesteld

- **Status**: Vervangen door [ADR-0016](0016-meertaligheid.md); historische onderbouwing behouden
- **Datum**: 2026-06-16
- **Context**: i18n-recon van de codebase (`/newresearch`, juni 2026); visuele mockup `docs/mockups/i18n_structuur_recon_2026-06.html`. Geen incident, een bewuste richting-keuze.

## Context

De vraag was: bestaat er een i18n-structuur (internationalization, de laag om een app in meerdere talen te tonen) en zijn er hardcoded Nederlandse strings die die structuur schenden. De recon (alle feiten nagetrokken op `file:line`) liet zien dat de aanname onder die vraag niet klopt: er is geen i18n-structuur om tegen te checken.

Concreet: Django's i18n-schakelaar staat aan maar wordt niet gebruikt (`LANGUAGE_CODE = "nl-nl"`, `USE_I18N = True` in `bakery_backoffice/settings/base.py:200,204`). Het mechanisme om een taal te kiezen ontbreekt volledig: geen `LANGUAGES`, geen `LOCALE_PATHS`, geen `LocaleMiddleware`, geen `i18n_patterns`. Er zijn nul `.po`/`.mo`-bestanden en geen `locale/`-map. Van de 291 templates gebruikt er nul een `{% trans %}`/`{% blocktrans %}`-tag. De enige `translation`-import (2 bestanden) formatteert datums in het Nederlands, niet teksten. De 119 losse JS-bestanden plus 4 bundles hebben geen vertaal-laag. Er is geen taal-/locale-veld op Tenant, Customer of BrandKit, dus elke bakkerij draait per definitie Nederlands. Roadmap, backlog en ADRs noemen meertaligheid nergens.

Ruwweg enkele duizenden user-facing Nederlandse strings staan dus hardcoded verspreid over Python (~1000+), templates (honderden, incl. 56 e-mails en facturen/pakbonnen) en JS (~150+), geen enkele via een vertaal-laag. Dat is geen bug. Het is de normale toestand van een bewust Nederlands product. De echte keuze is strategisch: NL-only laten en vastleggen, of een i18n-fundament gaan bouwen.

De overweging die de keuze kantelt: de historische reden om i18n vooraf te bouwen (duizenden strings achteraf met de hand omzetten is een ramp) is door AI grotendeels verdampt. Het mechanische wikkelen van strings plus een eerste vertaling draaien is juist wat een AI snel en goed doet. Daardoor wordt "later in een gerichte ronde" een reeel alternatief voor "nu doorlopend meepakken". En meepakken (boy-scout) heeft hier eigen nadelen: het fundament kun je niet meepakken (dat is een aparte bewuste commit), de echte kost zit in de vertalingen en het in-sync houden (niet meepakbaar), en het botst met de "geen drive-by changes"-regel en het commit-budget.

## Beslissing

### Regel 1: MadeFlow is NL-only, er komt nu geen i18n-laag

Alle user-facing tekst blijft in het Nederlands in de broncode. We voegen geen `LOCALE_PATHS`, `LocaleMiddleware`, `LANGUAGES`, `i18n_patterns` of `.po`-bestanden toe, en we wikkelen bestaande strings niet in `gettext`. De Django-schakelaar (`USE_I18N=True`) blijft staan zoals hij is (die levert NL-getallen/datum-formattering, niet vertaling).

### Regel 2: de toekomstige route bij een niet-NL klant is een gerichte AI-veeg, geen boy-scout meepakken

Wordt een niet-Nederlandse klant (Vlaams/Duits/toeristen) concreet, dan herzien we deze ADR en doen we i18n als een afgebakend project in een gerichte ronde: fundament-commit (taalkeuze-mechanisme) + AI-gestuurd wikkelen van strings + eerste vertaling, met de grote diff als bewuste te-reviewen stap. We sprenkelen tot die tijd geen `gettext` opportunistisch door los werk heen.

Let op het deel dat een AI-veeg niet oplost en dat dus apart begroot moet worden: de eigen content van de bakker (productnamen, omschrijvingen, FAQ, factuurteksten) is data, geen code. Die vraagt een vertaal-veld in de database of invoer-in-de-tweede-taal, los van de UI-strings.

### Regel 3: schrijfnorm voor nieuwe user-facing teksten (hele zin met placeholder)

De enige i18n-gewoonte die we nu wel vasthouden: schrijf nieuwe user-facing teksten (toasts, meldingen, knoplabels, mails) als een hele zin met een invul-plek (`"{aantal}x {naam} toegevoegd"`), niet als aan elkaar geplakte fragmenten (`aantal + "x " + naam + " toegevoegd"`). Aaneengeplakte fragmenten zijn in andere talen onvertaalbaar omdat de woordvolgorde verschilt; hele zinnen met placeholders laten een latere AI-veeg schoon landen.

Dit is een zachte norm: een conventie in dit ADR, in `CLAUDE.md` (Code quality) en in het Claude-geheugen, toegepast door wie de code schrijft (in de praktijk Claude, die `CLAUDE.md` elke sessie leest). Bewust geen pre-commit gate, zie alternatief 3.

## Alternatieven overwogen

1. **i18n-fundament nu leggen + strings opportunistisch meepakken (boy-scout)**. Activeer `LocaleMiddleware`/`LOCALE_PATHS` en wikkel voortaan nieuwe teksten in `gettext`, oude laat je staan. Niet gekozen omdat je dan de doorlopende belasting betaalt (elke aangeraakte file wordt rommeliger, grotere diffs, discipline over ~30 parallelle sessies) terwijl de app jaren half-vertaald blijft - een half-Engelse app is voor een Engelse klant slechter dan een nette volledig-Nederlandse, en de bestaande duizenden strings sluiten zichzelf nooit. Met AI is "later in een keer" bovendien goedkoop genoeg geworden om dit niet nu te hoeven doen.
2. **Alleen het klant-oppervlak meertalig (webshop + bevestigingsmails)**, backoffice en kassa blijven NL. Niet gekozen omdat er geen concrete niet-NL klant is; het is een hoog-maar-afgebakend project zonder huidige aanleiding, en het vraagt een scherpe grens tussen "klant ziet dit" en "bakker ziet dit" die anders lekt. Blijft de eerste kandidaat-scope zodra Regel 2 in werking treedt.
3. **Een pre-commit gate op string-concatenatie van user-facing tekst**. Afgewezen omdat een machine user-facing tekst niet kan onderscheiden van technische concatenatie (`"/api/" + id`, `"order-" + pk`, log-regels, CSS-klassen). Een gate die alle concatenatie flagt is een false-positive-machine die de `--no-verify`-reflex traint en daarmee de echte gates ondermijnt (precedent: de te luide radon-gate, ADR niet maar wel pijnlijk geweest). Een gate die scherp filtert kan alleen filteren op al-gemarkeerde strings, en markeren is precies wat Regel 1 niet doet. Een report-only lint op bekende user-facing sinks (`showToast`, `messages.success`, `alert`) is bouwbaar, maar pas op de dag dat i18n echt aangezet wordt.

## Gevolgen

**Positief**
- De codebase houdt een eerlijke, traceerbare status: NL-only is een bewuste keuze, geen ongeluk. Over een jaar is "waarom is hier niks aan i18n gedaan" beantwoord.
- Geen doorlopende i18n-belasting op elke commit; geen botsing met "geen drive-by changes" en het commit-budget.
- De schrijfnorm maakt een toekomstige AI-veeg goedkoper zonder nu iets te bouwen.

**Negatief / risico**
- Komt er onverwacht snel een niet-NL klant, dan is er een gericht i18n-project nodig met een grote te-reviewen diff (291 templates + JS). Snel met AI, maar niet gratis.
- De content-vertaling (productnamen e.d.) is een aparte, niet door een code-veeg gedekte post.
- De schrijfnorm leunt op discipline/Claude, niet op een gate; afdwaling wordt niet mechanisch gevangen.

**Mitigaties**
- Regel 2 legt de route en de verborgen post (content) nu al vast, zodat een latere herziening niet bij nul begint.
- De schrijfnorm staat op drie plekken (ADR, `CLAUDE.md`, geheugen) zodat hij elke sessie meekomt.

**Open**
- Geen concrete tweede-taal-behoefte op dit moment. Herzie deze ADR zodra een niet-NL klant in de pipeline staat; eerste kandidaat-scope is alternatief 2 (klant-oppervlak eerst).

## Bronnen

- `docs/mockups/i18n_structuur_recon_2026-06.html` - de recon-mockup (i18n-thermometer + 3 keuzes)
- `bakery_backoffice/settings/base.py:200,204` - `LANGUAGE_CODE = "nl-nl"`, `USE_I18N = True` (schakelaar aan, mechanisme afwezig)
- `accounts/services/__init__.py:161`, `notifications/context/_helpers.py:12` - de enige `translation`-import (datum-formattering, geen vertaling)
- `templates/base.html:4` - `<html lang="nl">` hardcoded
- `CLAUDE.md` (Code quality) - de schrijfnorm-pointer
- ADR-0007 (size-budget + krimpende worklist) - precedent dat we gates niet luider maken dan ze scherp kunnen zijn
