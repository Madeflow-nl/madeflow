"""Bevroren lees-instructie + output-schema voor de pakbon-extractie.

Anders dan de recepten-import (te groot schema -> daar zelf-parsen) is een pakbon
simpel genoeg voor een afgedwongen output-schema (``output_config.format``). Wijzig
de instructie niet zonder de extractie-tests bij te werken.

v2 (18 sep 2026): elke kolom van de bon heeft een eigen veld. De inhoud staat op
leveranciersbonnen als "A x B eenheid" (``6x1 ltr``), dus vraagt de prompt die A apart op;
en het regelbedrag plus het bontotaal worden meegelezen, want alleen die maken een prijs
eenduidig (1 x 90 x 0,58 = 52,20). Het model **leest**; controleren gebeurt server-side.

v2b (18 sep 2026): een handgeschreven correctie op de bon is de waarheid. Op de afleverbon
van 15 september is het gedrukte "14 Zakken" doorgestreept en staat er met de hand "10" met
initialen ernaast: aan de deur is geteld en de bon is bijgewerkt. Dat gedrukte getal is dan
de bestelling, het handschrift de levering. Regel van (18 sep): staat er iets met de
hand bij, dan geldt dat.

v3 (23 nov 2026): ook de factuurdatum, en of de gelezen datum een besteldatum is. Sommige
leveranciers drukken de besteldatum als leverdatum ("Order/Leverdatum"); de leverancier-instelling
``leverdatum_bron`` beslist, deze vlag levert alleen een melding bij de controle.
"""

from __future__ import annotations

from typing import Any

PROMPT_VERSION = "2026-11-23"

PAKBON_PROMPT = """\
Je bent een nauwkeurige extractie-assistent voor een Nederlandse bakkerij. Je krijgt
een foto of scan van een pakbon (leverbon) van een leverancier. Lees UITSLUITEND wat
er staat. Verzin NIETS: kun je iets niet lezen, laat het veld leeg of markeer de regel
als onzeker. Reken niets om en reken niets na; alleen overnemen wat er staat.

Haal eruit:
- leverancier: de naam van de leverende partij (of null als onleesbaar).
- leveringsdatum: de datum op de pakbon in ISO-formaat JJJJ-MM-DD (of null).
- factuurdatum: staat er ook een factuurdatum op het document, die datum in JJJJ-MM-DD,
  anders null.
- datum_is_besteldatum: true als het label bij de gelezen leveringsdatum zegt dat het een
  besteldatum of orderdatum is, of een gecombineerd label als "Order/Leverdatum"; anders false.
- leesbaar: false als de pakbon onleesbaar/onbruikbaar is (wazig, geen pakbon, leeg);
  zet dan regels op een lege lijst.
- document_bio: true als de pakbon-kop/het document als geheel biologisch is
  (een bio/SKAL/EKO/Demeter-keurmerk of -tekst bovenaan), anders false.
- totaalbedrag: het eindtotaal onderaan de bon (exclusief btw als beide er staan), of
  null als de bon geen totaal vermeldt. Tel zelf niets op.
- regels: per regel op de bon (ook de niet-product-regels, zie regel_soort):
  - ruwe_naam: de productnaam, ZONDER aantallen, eenheden of verpakkingsmaten erin.
    Zet getallen en eenheden in de juiste velden hieronder, niet in de naam. Dus
    "Tarwebloem BIO 25kg" -> ruwe_naam "Tarwebloem"; "Eieren 30 st" -> ruwe_naam "Eieren".
  - hoeveelheid: het aantal geleverde colli (dozen, zakken, kratten) of de hoeveelheid
    zoals die in de aantal-kolom staat, of null als onleesbaar. Is een gedrukt aantal
    doorgestreept of met de hand gecorrigeerd, neem dan het HANDGESCHREVEN getal: dat is
    aan de deur geteld en is wat er werkelijk geleverd is. Het gedrukte getal was de
    bestelling.
  - eenheid: de eenheid daarbij zoals op de bon (doos, zak, krat, kg, g, l, stuks, ...),
    of "".
  - stuks_per_colli: veel bonnen zetten de inhoud als "A x B eenheid" (1x10 kg, 6x1 ltr,
    12x120 gr). A is het aantal stuks in een colli: vul die A hier in (de 6 van 6x1 ltr).
    Staat er geen A-deel, dan null. Zet A NOOIT in hoeveelheid.
  - inhoud_per_stuk: de B uit "A x B eenheid", dus de inhoud van EEN stuk (de 1 van
    6x1 ltr, de 10 van 1x10 kg, de 120 van 12x120 gr), of het getal uit de naam
    ("Tarwebloem 25kg" -> 25). Anders null.
  - inhoud_eenheid: de eenheid bij inhoud_per_stuk. Gebruik alleen: kg, g, l, ml of
    stuks. Schrijf "ltr" en "lt" als "l", en "gr" als "g". Afwezig -> "".
  - is_organic: true ALLEEN als de regel of pakbon biologisch/BIO/SKAL/EKO aangeeft.
  - prijs: de prijs die in de prijs-kolom van de regel staat, of null als er geen prijs
    op de bon staat. Verzin geen prijs, en neem NOOIT de prijs van een andere regel over:
    staat er niets, dan is het null.
  - prijs_soort: wat die prijs is:
    - "per_stuk" = per binnenste stuk: per ei, per liter-pak, per stuk van de inhoud;
    - "per_kg" = per kilo (ook bij fruit en groente die op gewicht gaan);
    - "per_colli" = per geleverde doos, zak of krat;
    - "regel_totaal" = het getal is het bedrag van de hele regel;
    - "" als er geen prijs staat of het onduidelijk is.
  - bedrag: het getal in de Bedrag-kolom van die regel (het regeltotaal in euro), of null
    als de bon geen bedrag-kolom heeft. Reken het niet zelf uit.
  - regel_soort: wat voor regel dit is:
    - "product" = een echt geleverd artikel;
    - "kosten" = bezorgbijdrage, verzendkosten, orderkosten, brandstoftoeslag;
    - "emballage" = rolcontainer, krat, fust, pallet, statiegeld;
    - "niet_geleverd" = artikelen onder een kop als "Niet geleverde artikelen" of
      met aantal 0 en een opmerking dat ze ontbreken.
  - zeker: false bij een vaag, onleesbaar of dubbelzinnig getal of naam. Een duidelijk
    leesbare handgeschreven correctie is juist wel zeker: die geldt.

Voorbeeld van een regel zoals leveranciers hem drukken, en de velden die erbij horen:

  Haverdrank Barista B   10   6x1 ltr   2,03   121,80
  -> ruwe_naam "Haverdrank Barista B", hoeveelheid 10, eenheid "doos",
     stuks_per_colli 6, inhoud_per_stuk 1, inhoud_eenheid "l", prijs 2.03,
     prijs_soort "per_stuk", bedrag 121.80, regel_soort "product".

Neem alle regels van de artikellijst mee, ook kosten- en emballageregels: die hebben
hun eigen regel_soort. Sla wel over wat geen regel is: adresgegevens, btw-uitsplitsing,
subtotalen tussendoor en leveringsvoorwaarden.
"""

_NULLABLE_STRING: dict[str, Any] = {"anyOf": [{"type": "string"}, {"type": "null"}]}
_NULLABLE_NUMBER: dict[str, Any] = {"anyOf": [{"type": "number"}, {"type": "null"}]}

# Klein schema -> de strict-output-grammar blijft binnen de perken (anders dan het
# rijke recept-schema, dat de recepten-import bewust zelf parst).
PAKBON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "leverancier": _NULLABLE_STRING,
        "leveringsdatum": _NULLABLE_STRING,
        "factuurdatum": _NULLABLE_STRING,
        "datum_is_besteldatum": {"type": "boolean"},
        "leesbaar": {"type": "boolean"},
        "document_bio": {"type": "boolean"},
        "totaalbedrag": _NULLABLE_NUMBER,
        "regels": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "ruwe_naam": {"type": "string"},
                    "hoeveelheid": _NULLABLE_NUMBER,
                    "eenheid": {"type": "string"},
                    "is_organic": {"type": "boolean"},
                    "stuks_per_colli": _NULLABLE_NUMBER,
                    "inhoud_per_stuk": _NULLABLE_NUMBER,
                    "inhoud_eenheid": {"type": "string"},
                    "prijs": _NULLABLE_NUMBER,
                    "prijs_soort": {"type": "string"},
                    "bedrag": _NULLABLE_NUMBER,
                    "regel_soort": {"type": "string"},
                    "zeker": {"type": "boolean"},
                },
                "required": [
                    "ruwe_naam",
                    "hoeveelheid",
                    "eenheid",
                    "is_organic",
                    "stuks_per_colli",
                    "inhoud_per_stuk",
                    "inhoud_eenheid",
                    "prijs",
                    "prijs_soort",
                    "bedrag",
                    "regel_soort",
                    "zeker",
                ],
                "additionalProperties": False,
            },
        },
    },
    "required": [
        "leverancier",
        "leveringsdatum",
        "factuurdatum",
        "datum_is_besteldatum",
        "leesbaar",
        "document_bio",
        "totaalbedrag",
        "regels",
    ],
    "additionalProperties": False,
}
