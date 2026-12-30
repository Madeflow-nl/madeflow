# Stekkerdozen

Een stekkerdoos is de naad tussen MadeFlow en iets wat verwisselbaar moet zijn: een betaalaanbieder, een boekhoudpakket, een printer of een websiteontwerp. MadeFlow beslist boven de naad, één keer, voor alle stekkers. Een stekker vertaalt alleen en beslist niets.

## De vier stekkerdozen

| Stekkerdoos | Wat erin past | Afspraak in code | ADR | Feature-doc |
|---|---|---|---|---|
| Pinterminal | Mollie, CCV, Pin Vandaag | `payments/terminal_providers.py`; beslissingen in `payments/pin_attempt.py` | 0020 | `mollie-pinterminal.md`, `ccv-pinterminal.md`, `pinvandaag-pinterminal.md` |
| Boekhoudpakket | Exact Online (Moneybird en SnelStart verhuizen later) | `orders/services/providers/contract.py` (`AccountingProvider`, `Capabilities`) | 0022 | `exact-koppeling.md`, `boekhoudpakket-wisselen.md` (de Exact-bouw zelf staat nog op `feature-exact-koppeling`) |
| Kassa-apparatuur | bonprinters en kassalade via de printbrug | `api/views/printbrug.py`, `api/serializers/printbrug.py`, `api/authentication/printbrug.py` | 0024 | `bonprinters.md` |
| Website | ontwerpen (Atelier) en maatwerk per klant | `shop/services/site.py` (`site_gegevens`, contract v1) | 0026 | `website-stekkerdoos.md` |

Verwant maar geen stekkerdoos in deze zin: ADR-0025 (keuzelijsten) is één bouwsteen voor klantwensen binnen MadeFlow, geen naad naar iets verwisselbaars buiten MadeFlow.

## De vaste regels

1. **Beslissen boven de naad, vertalen eronder.** Geldregels, boekregels, printerkeuze en wat publiek mag staan één keer in MadeFlow. Een stekker leest, vertaalt of voert uit.
2. **Eén afspraak, geen takken per merk.** De gedeelde laag praat met een protocol of contract zonder nieuwe takken per merk (`if provider == ...`; ADR-0022 bevriest het aantal in een test). Wat een stekker niet kan, meldt hij zelf (`Capabilities` of een eigen uitspraak). "Niet ondersteund" is nooit hetzelfde als "klopt".
3. **Fail-closed.** Een onbekende stekker is een configuratiefout. Er wordt nooit stil teruggevallen op een andere stekker en niets gaat stil verloren.
4. **Het contract groeit alleen.** Velden en uitspraken komen erbij; weghalen of de betekenis veranderen is een nieuwe versie. Een test bewaakt het contract.
5. **Alleen bouwen wat een klant gebruikt.** Een volgende stekker komt pas als er een klant voor is. De naad ligt klaar, de stekker niet.
6. **Wat al een stekkerdoos heeft, blijft daar.** Pinnen blijft ADR-0020, ook als het via kassa-apparatuur loopt.

## Een vijfde stekkerdoos

Komt er een nieuw soort verwisselbaar onderdeel (bezorgdienst, mailaanbieder, weegschaal), dan:

1. eerst een ADR met de afspraak en wat boven de naad blijft;
2. een feature-doc per stekker;
3. een regel in de tabel hierboven.
