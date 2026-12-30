# Inrichtkaart boekhouding

Status: in aanbouw (plan `docs/plans/archive/PLAN_EXACT_KOPPELING.md`). Af: de regels, de opslag en het scherm voor Exact Online (visueel anker: `docs/plans/archive/PLAN_EXACT_KOPPELING_MOCKUP.html`). De opgemaakte schermcontrole in de browser en het smaak-akkoord van de eigenaar staan nog open.

## Wat

Eén kaart met vaste stappen waarin de eigenaar of de boekhouder vastlegt waar MadeFlow in het boekhoudpakket mag boeken. De stappen zijn voor elk pakket dezelfde; het pakket levert de keuzelijsten en zegt welke stappen het nodig heeft (`Capabilities.setup_steps`, ADR-0022):

1. Administratie
2. Startdatum
3. Dagboeken: het dagboek voor de dagomzet en het verkoopboek voor facturen
4. Btw-code en omzetrekening per tarief
5. Rekening per betaalmethode (waar het geld staat tot het op de bank of in de kas is)

## De regel

**Onvolledig is niets boeken.** Zolang er een keuze ontbreekt of een gekozen rekening, dagboek of btw-code niet meer in het pakket bestaat, boekt MadeFlow niets. De factuur of dagomzet blijft wachten: geen poging, geen fout op het record, geen oplopende pogingenteller. De koppeling toont wat er ontbreekt.

Wat wachtte komt alsnog mee: na het opslaan van een volledige inrichting biedt MadeFlow de wachtende facturen en dagomzet aan (hooguit 25 per keer, oudste eerst, vanwege de limiet van het pakket), en de rest elke nacht via `retry_accounting_syncs`. Wat vóór de startdatum valt wordt daarbij "buiten koppeling".

## Regels voor Exact Online

`orders/services/providers/exact_setup.py`. Uit de proef tegen een echte administratie:

| Keuze | Regel | Waarom |
|---|---|---|
| Dagboek dagomzet | Type memoriaal met "btw toegestaan" | Het standaard-memoriaal weigert een btw-code. MadeFlow kan het dagboek "MadeFlow dagomzet" zelf aanmaken (`create_revenue_journal`, idempotent, vrije code 91 tot en met 99). |
| Verkoopboek | Type verkoop | Facturen zijn verkoopboekingen. |
| Btw-code 9% en 21% | Verkoopcode die inclusief rekent (type I) met het percentage van de rij | MadeFlow stuurt het bedrag inclusief btw en Exact rekent de btw (ADR-0021). Een exclusief-code, een inkoopcode, een verlegd-code of de code van een ander percentage zou stil verkeerde btw geven en wordt geweigerd. Percentage en soort komen mee bij het verversen van de lijsten; een lijst zonder die gegevens vraagt om verversen. |
| Btw-code 0% | Type B; verplicht zodra de zaak iets op 0% verkoopt (een actief product of een vrije-verkoopknop op 0% die niet de fooi-knop is) | "Geen btw" (type N) komt in geen enkel aangiftevak en wordt geweigerd. |
| Fooi | Verplicht zodra de kassa een actieve fooi-knop op 0% heeft: een rekening (geen kas of bank) en een btw-keuze ("geen code", type N of 0%) | Fooi is geen omzet. De inrichting bewaart het paar "rubriek van de fooi-knop gaat naar deze rekening"; de rubriek komt bij het opslaan van de knop, niet uit het formulier. Krijgt de knop later een andere rubriek, of deelt hij zijn rubriek met een productcategorie of een andere knop, dan is de inrichting onvolledig. |
| Pin via de CCV-terminal | Verplicht zodra de zaak een CCV-sleutel heeft; niet van type kas of bank | Eigen boekgroep naast pin en online. De stekker gebruikt de rekening pas als het CCV-plan de boekgroep levert. |
| Rekening per betaalmethode | Niet van type kas of bank | Een memoriaal mag daar niet op boeken; contant gaat naar een tussenrekening ("kassalade"). |
| Bitcoin | Alleen verplicht als de zaak bitcoin aanbiedt | Anders een dode keuze. |
| Elke keuze | Moet in de opgehaalde lijst van deze koppeling staan | Geen id van buiten of van een andere tenant. |

Opslaan is alles of niets: één ongeldige keuze blokkeert de hele opslag (`save_setup`). Verversen van de lijsten haalt alle pagina's op; komt er een lege lijst terug, dan blijven de bestaande lijsten staan.

## Het scherm

Instellingen, tab Boekhouding, kaart Boekhoudkoppeling. Sinds 10c (2 dec 2026) toont de kaart alleen de stand; kiezen gaat via de boekhoudwizard (`boekhoudwizard.md`), ook startdatum, dagboek aanmaken, fooi en kassalades.

- **Bovenaan één zin over de stand**: "MadeFlow boekt nog niets in ... Er ontbreken nog N keuzes" of "MadeFlow boekt elke nacht de dagomzet en je facturen in ...", met de administratie.
- **Dagen van tussendoor** na opnieuw koppelen, met de keuze sturen of zelf boeken (`boekhoudpakket-wisselen.md`).
- **De knop "Inrichting bekijken of wijzigen"** naar de wizard.

- **Verlopen of geweigerde koppeling**: de fout staat bovenaan de kaart met de link "Opnieuw koppelen"; de badge wordt "Fout" en de groene balk verdwijnt. Opnieuw koppelen met dezelfde administratie behoudt de inrichting.
- Na het koppelen komt de eigenaar terug op de tab Boekhouding.

## Waar de code leeft

- Regels en opslag: `orders/services/providers/exact_setup.py`
- Wat de kaart over de zaak weet (fooi-knop, verkoop op 0%, CCV): `orders/services/accounting_setup_facts.py`
- Kaartgegevens: `orders/services/accounting_setup_card.py`. Sinds 10c4a (2 dec 2026) geen formulier meer: de kaart toont de stand, inrichten gaat via de boekhoudwizard (`docs/features/boekhoudwizard.md`); `AccountingSetupForm`, `accounting_setup_save` en `accounting_setup_create_journal` zijn weg
- Views: `orders/views/accounting_setup.py`; scherm: `templates/settings/_tab_boekhouding_inrichtkaart.html`
- Via de afspraak: `ExactProvider.setup_lists`, `validate_setup`, `setup_missing` in `exact_provider.py`
- Poort in de sync: `_setup_incomplete` in `orders/services/accounting_sync.py`
- Opslag: `AccountingConfig.credentials["exact_setup"]`; lijsten in `exact_journals`, `exact_vat_codes` en `ledger_accounts`

## Hoe testen

```bash
python manage.py test orders.tests_exact_setup orders.tests_services_accounting_setup_card orders.tests_views_accounting_setup orders.tests_forms_exact --keepdb -v1
```

## Niet doen

- Geen aanroep naar het pakket bij het openen van de tab; de lijsten komen uit de cache.
- Geen standaardrekening invullen als een keuze ontbreekt.
