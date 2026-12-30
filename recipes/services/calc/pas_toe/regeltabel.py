"""De regeltabel van het plan als code (``docs/plans/PLAN_RECEPT_EEN_REKENBRON.md``, 8 dec 2026).

Per regel-code de omschrijving, de tak die hem uitvoert (``module.functie``) of geen tak, en de
commit die hem afdekt. ``test_pas_toe_regeltabel`` eist dat elke tak een test met de code in de
naam heeft.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Regel:
    omschrijving: str
    tak: str | None
    commit: str


REGELTABEL: dict[str, Regel] = {
    "G1": Regel("gewicht in een deeg met meel wordt % van het meel", "stuk.zet_regel", "R6b"),
    "G2": Regel("een recept openen toont de batch", None, "R5"),
    "G3": Regel(
        "gewicht typen: dat gewicht en de rest blijven, de batch groeit", "stuk.zet_regel", "R6b"
    ),
    "G4": Regel(
        "% typen: de batch blijft, meel en andere regels schuiven", "stuk.zet_regel", "R6b"
    ),
    "G5": Regel("batchgewicht typen: alles naar rato", "stuk.zet_batch", "R6b"),
    "G6": Regel("verlies wijzigt: de batch blijft", "stuk.zet_verlies", "R6b"),
    "G7": Regel("subrecept of basisdeeg wijzigt: werkt door, % blijft %", None, "R6c"),
    "G8": Regel("opslaan zonder wijziging verandert niets", "stuk.zet_regel", "R6b"),
    "G9": Regel("werkvel: per stuk naar rato, per batch hele batches", None, "R8b/R14"),
    "V-gram": Regel("deeg zonder meel: elke regel een gewicht", "stuk.zet_regel", "R6b"),
    "V-batch": Regel("per batch: batch en stuks per batch liggen vast", "batch.zet_aantal", "R6b"),
    "V-variant": Regel(
        "variant: basisdeeg is de rest, extra's % van zijn meel", "variant.zet_regel", "R6c"
    ),
    "V-variant-zm": Regel(
        "variant op basisdeeg zonder meel: % van het hele deeg", "variant.zet_regel", "R6c"
    ),
    "V-variant-basisdeeg": Regel(
        "basisdeegveld van een variant: het basisdeeg wordt wat je typt, eigen regels en "
        "subrecepten houden hun gewicht, de batch groeit (zonder extra's: G5)",
        "variant.zet_basisdeeg",
        "fix-variant-basisdeeg (besluit productowner 10 dec, 2a)",
    ),
    "V-variant-batch": Regel("een variant per batch kan niet", "variant.weiger_per_batch", "R6c"),
    "V-variant-op-variant": Regel(
        "een variant als basisdeeg kan niet", "variant.weiger_variant_op_variant", "R6c"
    ),
    "V-sub": Regel(
        "subrecept: koppel % van het meel of een gewicht", "subrecept.zet_koppel", "R6c"
    ),
    "V-kindregel": Regel(
        "regel van een subrecept met één ouder in de ouder", "subrecept.zet_kindregel", "R6c"
    ),
    "V-meelregel": Regel(
        "gewicht op een meelregel: andere regels op gram, % opnieuw; een voordeeg in % schuift mee",
        "stuk.zet_regel",
        "R6b",
    ),
    "V-rest0": Regel("eigen regels zwaarder dan de batch: weigeren", "stuk.zet_regel", "R6b"),
    "V-gevolg": Regel("meer recepten erachter: het scherm meldt wie meeschuift", None, "R12b"),
    "V-product": Regel("productblok: uit deze batch N stuks", None, "R16"),
    "Tolerantie": Regel("0,01 g per regel tot 20 kg meel", "stuk.zet_regel", "R6b"),
    "Volg standaard": Regel(
        "terug naar het standaardverlies", "invoer.wijzigingen_uit_productie", "R12a"
    ),
    "Koppel aan bestaand deeg": Regel(
        "extra's blijven % van het basisdeegmeel", "variant.koppel_aan", "R13a"
    ),
    "Meelvinkje": Regel("een regel tot meel maken of niet", None, "R13b"),
    "Weekwater": Regel("weekwater aan of uit: geen getal verandert", "kenmerk.zet_weekwater", "O1"),
    "Volgorde": Regel("een regel slepen: geen getal verandert", "kenmerk.zet_volgorde", "O1"),
    "Ingredient": Regel(
        "ander ingrediënt op een regel: het getal blijft", "kenmerk.zet_ingredient", "O2a"
    ),
    "Leeg vel": Regel(
        "leeg recept tot de eerste opslag: de lijst als eindstand, een % op een niet-meelregel "
        "houdt het meel vast; met meel wordt het een procentdeeg; productievelden en wat erna komt "
        "in klikvolgorde (een regel na de batch blijft zijn gewicht)",
        "stuk.naar_procent",
        "nieuw recept één weg (recept_leeg_vel.als_eindstand; besluit productowner 10 dec, 1a)",
    ),
    "Herstel": Regel(
        "versie terugzetten: de vorm van de versie wordt de vorm van het recept",
        "herstel.zet_vorm",
        "R6g",
    ),
}
