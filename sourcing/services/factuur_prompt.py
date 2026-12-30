"""Bevroren lees-instructie + output-schema voor de inkoopfactuur-extractie.

Zusje van ``pakbon_prompt``: zelfde vorm, andere bron. Een factuur draagt wél prijzen en
een totaal, en dekt vaak meerdere leveringen over een periode. Wijzig de instructie niet
zonder de extractie-tests bij te werken.
"""

from __future__ import annotations

from typing import Any

PROMPT_VERSION = "2026-09-08a"

FACTUUR_PROMPT = """\
Je bent een nauwkeurige extractie-assistent voor een Nederlandse bakkerij. Je krijgt een
foto of scan van een INKOOPFACTUUR van een leverancier (soms een verzamelfactuur over een
hele maand). Lees UITSLUITEND wat er staat. Verzin NIETS: kun je iets niet lezen, laat het
veld leeg of markeer de regel als onzeker.

Haal eruit:
- leverancier: de naam van de partij die de factuur stuurt (of null als onleesbaar).
- factuurdatum: de datum op de factuur in ISO-formaat JJJJ-MM-DD (of null).
- factuurnummer: het factuur-/documentnummer (of null).
- totaal: het te betalen eindtotaal als getal (of null als onleesbaar).
- totaal_incl_btw: true als dat eindtotaal inclusief btw is, anders false.
- leesbaar: false als het document onleesbaar/onbruikbaar is (wazig, leeg, geen factuur);
  zet dan regels op een lege lijst.
- regels: per echte productregel:
  - ruwe_naam: de productnaam, ZONDER aantallen, eenheden of verpakkingsmaten erin.
    Dus "Tarwebloem BIO 25kg" -> ruwe_naam "Tarwebloem".
  - hoeveelheid: het aantal op de regel (bijv. 4), of null. Reken niets om.
  - eenheid: de eenheid zoals op de factuur (zak, stuks, kg, doos, ...), of "".
  - leverdatum: staat er per regel een leverdatum/bondatum bij, die in ISO-formaat
    JJJJ-MM-DD; anders null. Alleen overnemen, nooit afleiden uit de factuurdatum.
  - prijs: het bedrag dat op de regel staat, of null. Verzin geen prijs.
  - prijs_soort: wat dat bedrag is - "per_stuk", "per_kg", "regel_totaal", of "" als
    het onduidelijk is.
  - prijs_incl_btw: true als het regelbedrag inclusief btw is, anders false.
  - zeker: false bij een vaag, handgeschreven of dubbelzinnig getal of naam.

Lees alleen echte productregels. Sla subtotalen, btw-regels, kortingsregels, statiegeld,
verzendkosten, adresgegevens en betalingsvoorwaarden over.
"""

_NULLABLE_STRING: dict[str, Any] = {"anyOf": [{"type": "string"}, {"type": "null"}]}
_NULLABLE_NUMBER: dict[str, Any] = {"anyOf": [{"type": "number"}, {"type": "null"}]}

FACTUUR_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "leverancier": _NULLABLE_STRING,
        "factuurdatum": _NULLABLE_STRING,
        "factuurnummer": _NULLABLE_STRING,
        "totaal": _NULLABLE_NUMBER,
        "totaal_incl_btw": {"type": "boolean"},
        "leesbaar": {"type": "boolean"},
        "regels": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "ruwe_naam": {"type": "string"},
                    "hoeveelheid": _NULLABLE_NUMBER,
                    "eenheid": {"type": "string"},
                    "leverdatum": _NULLABLE_STRING,
                    "prijs": _NULLABLE_NUMBER,
                    "prijs_soort": {"type": "string"},
                    "prijs_incl_btw": {"type": "boolean"},
                    "zeker": {"type": "boolean"},
                },
                "required": [
                    "ruwe_naam",
                    "hoeveelheid",
                    "eenheid",
                    "leverdatum",
                    "prijs",
                    "prijs_soort",
                    "prijs_incl_btw",
                    "zeker",
                ],
                "additionalProperties": False,
            },
        },
    },
    "required": [
        "leverancier",
        "factuurdatum",
        "factuurnummer",
        "totaal",
        "totaal_incl_btw",
        "leesbaar",
        "regels",
    ],
    "additionalProperties": False,
}
