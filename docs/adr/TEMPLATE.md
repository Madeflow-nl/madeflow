# ADR-NNNN: [Korte titel]

- **Status**: Voorgesteld | Geaccepteerd | Vervangen door ADR-NNNN | Afgewezen
- **Datum**: YYYY-MM-DD
- **Context**: [Een zin. Welk doc, welk plan, welke dry-run, of welke gebeurtenis triggerde deze beslissing.]

## Context

[Het probleem of de vraag die tot deze beslissing leidde. Beschrijf de huidige situatie en wat er knelt of een keuze vereist. Specifieke code-verwijzingen (bestandsnamen en regelnummers) zijn welkom. 2 tot 6 alinea's.]

## Beslissing

[Wat is er besloten. Expliciet, ondubbelzinnig. Als er meerdere regels zijn, nummer ze. Geen ruimte voor interpretatie.]

### Regel 1: [Korte naam van de regel]

[Uitleg van de regel. Wat geldt wel, wat geldt niet. Hoe toepassen.]

### Regel 2: [...]

## Alternatieven overwogen

1. **[Optie A]**. [Uitleg]. Afgewezen omdat [reden].
2. **[Optie B]**. [Uitleg]. Afgewezen omdat [reden].
3. **[Optie C]**. [Uitleg]. Niet gekozen omdat [reden].

Elke afwijzing bevat een reden die over een jaar nog begrijpelijk is. Geen "te complex", wel "[concrete reden zoals 'breekt de partial-save semantiek die 14 tests valideren' of 'vereist een release cycle wat we voor tooling willen vermijden']".

## Gevolgen

**Positief**
- [Wat wordt er beter]
- [Welke problemen worden opgelost]

**Negatief / risico**
- [Welke nieuwe complexiteit of trade-off ontstaat]
- [Wat kan er nu fout gaan dat voorheen niet kon]

**Mitigaties**
- [Hoe beperk je de negatieve gevolgen]

**Open**
- [Welke vragen zijn nog niet beantwoord]
- [Wat moet in een volgende ADR of iteratie worden opgepakt]

## Bronnen

- `docs/...` - gerelateerde documenten
- `app/file.py:123` - concrete code-verwijzingen
- Externe bronnen (bijv. artikelen, RFC's) als die de beslissing hebben beïnvloed
- Eventuele eerdere ADRs die deze aanvult, vervangt, of waar deze op voortbouwt
