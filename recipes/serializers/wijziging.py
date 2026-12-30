"""De getypte wijzigingen van het receptscherm (COMMIT_R9b1, ADR-0002): een gesloten lijst velden.

Eén wijziging per getypt veld: ``{"veld", "sleutel", "waarde", "eenheid"}``; een nieuwe regel
ook ``"ingredient"`` (het ingrediënt-id), een regel van een subrecept (``kindregel``, R9c) ook
``"kind"`` (het subrecept-id), net als een nieuw subrecept (``nieuw_koppel``, R9d). Sleutel = het
regel-id (een koppel: het koppel-id) of een tijdelijke sleutel ``nieuw-<n>`` voor een regel of
koppel die eerder in dezelfde lijst is toegevoegd; in een proef ook ``-<n>`` voor een regel die
alleen in de proef bestaat (zoals het detail van de proef hem toont). Dat de sleutel bij dit
recept hoort, controleert de service (``recept_getypt``) opnieuw.

``"keer"`` (besluit productowner 9 dec: het receptscherm gaat alleen over het recept): typte de bakker
een gewicht terwijl het scherm N keer het recept toont, dan stuurt het scherm het getypte getal
met N mee en deelt de server het hier door N. Wat in het recept komt is één keer het recept; het
scherm rekent niets terug. Alleen gram en kilo van een regel of koppel; een percentage, de batch
en de productievelden gaan zoals ze getypt zijn.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from django.utils.translation import gettext as _
from rest_framework import serializers

from recipes.serializers.recept_proef import ProefProductSerializer

MAX_WIJZIGINGEN = 200
MAX_WAARDE = Decimal("10000000")
_ID = re.compile(r"^[1-9]\d{0,11}$")
_NIEUW = re.compile(r"^nieuw-[1-9]\d{0,3}$")
_PROEFREGEL = re.compile(r"^-[1-9]\d{0,3}$")
# Een koppel dat alleen in de proef bestaat: min het subrecept-id (``versie_lezen._componenten``).
_PROEFKOPPEL = re.compile(r"^-[1-9]\d{0,11}$")

# Per veld: de eenheden die mogen, of de sleutel een regel of koppel noemt, en of er een waarde
# moet zijn (een leeg verlies = volgt de standaard van de bakkerij).
VELDEN: dict[str, tuple[frozenset[str], str, bool]] = {
    "regel": (frozenset({"g", "kg", "pct"}), "regel", True),
    "kindregel": (frozenset({"g", "kg", "pct"}), "kindregel", True),
    # O3a: een regel erbij of eraf in een subrecept (met ``kind``).
    "nieuwe_kindregel": (frozenset({"g", "kg", "pct"}), "nieuw", True),
    "verwijder_kindregel": (frozenset({""}), "kindregel", False),
    "nieuwe_regel": (frozenset({"g", "kg", "pct"}), "nieuw", True),
    "verwijder_regel": (frozenset({""}), "regel", False),
    "koppel": (frozenset({"g", "kg", "pct"}), "koppel", True),
    "nieuw_koppel": (frozenset({"g", "kg", "pct"}), "nieuw", True),
    "verwijder_koppel": (frozenset({""}), "koppel", False),
    "batch": (frozenset({"g", "kg"}), "", True),
    # Het basisdeegveld van een variant (V-variant-basisdeeg): het basisdeeg wordt dit gewicht.
    "basisdeeg": (frozenset({"g", "kg"}), "", True),
    "aantal": (frozenset({""}), "", True),
    "productieverlies": (frozenset({"pct"}), "", False),
    "bakverlies": (frozenset({"pct"}), "", False),
    "per_batch": (frozenset({""}), "", True),
    # Plan oude invoer weg (O1): wat niets rekent. Sleutel = een regel (met ``kind`` een regel van
    # dat subrecept); waarde: weekwater 0 of 1, volgorde de nieuwe plek vanaf 0.
    "weekwater": (frozenset({""}), "regel", True),
    "volgorde": (frozenset({""}), "regel", True),
    # O2a: een ander ingrediënt op een regel (``ingredient``), het getal blijft; geen waarde.
    "wissel": (frozenset({""}), "regel", False),
}
# Velden waar ``kind`` mag (kindregel en nieuw_koppel: moet).
KIND_MAG = frozenset({"weekwater", "volgorde", "wissel"})
# Velden met een ingrediënt-id.
MET_INGREDIENT = frozenset({"nieuwe_regel", "wissel", "nieuwe_kindregel"})
KIND_MOET = frozenset({"kindregel", "nieuw_koppel", "nieuwe_kindregel", "verwijder_kindregel"})
MAX_PLEK = 999
_TOEGESTAAN = frozenset({"veld", "sleutel", "waarde", "eenheid", "ingredient", "kind", "keer"})
# De velden met een gewicht dat het scherm bij N keer het recept toont (en dus door N deelt).
KEER_VELDEN = frozenset(
    {"regel", "kindregel", "nieuwe_kindregel", "nieuwe_regel", "koppel", "nieuw_koppel"}
)
KEER_MAX = 9999


def _ongeldig() -> serializers.ValidationError:
    return serializers.ValidationError(_("Ongeldige invoer."))


def _sleutel_klopt(soort: str, sleutel: str) -> bool:
    if soort == "regel":
        return bool(_ID.match(sleutel) or _NIEUW.match(sleutel) or _PROEFREGEL.match(sleutel))
    if soort == "kindregel":
        # Ook een regel die eerder in deze lijst in het subrecept is toegevoegd (O3a), en een
        # regel die alleen in de kindproef bestaat (koude blik 69e148947, H1).
        return bool(_ID.match(sleutel) or _NIEUW.match(sleutel) or _PROEFREGEL.match(sleutel))
    if soort == "koppel":
        # Ook een koppel dat alleen in de proef bestaat; de service vertaalt of weigert hem.
        return bool(_ID.match(sleutel) or _PROEFKOPPEL.match(sleutel))
    if soort == "nieuw":
        return bool(_NIEUW.match(sleutel))
    return sleutel == ""


class WijzigingSerializer(serializers.Serializer):  # type: ignore[misc]
    """Eén getypt veld."""

    veld = serializers.ChoiceField(choices=sorted(VELDEN))
    sleutel = serializers.CharField(required=False, allow_blank=True, default="", max_length=20)
    waarde = serializers.DecimalField(
        max_digits=14,
        decimal_places=4,
        min_value=Decimal(0),
        max_value=MAX_WAARDE,
        required=False,
        allow_null=True,
        default=None,
    )
    eenheid = serializers.ChoiceField(
        choices=["", "g", "kg", "pct"], required=False, allow_blank=True, default=""
    )
    ingredient = serializers.IntegerField(required=False, min_value=1, default=None)
    kind = serializers.IntegerField(required=False, min_value=1, default=None)
    keer = serializers.IntegerField(required=False, min_value=1, max_value=KEER_MAX, default=1)

    def to_internal_value(self, data: Any) -> Any:
        if isinstance(data, dict) and set(data) - _TOEGESTAAN:
            raise _ongeldig()
        if isinstance(data, dict) and isinstance(data.get("sleutel"), int):
            data = {**data, "sleutel": str(data["sleutel"])}
        return super().to_internal_value(data)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        eenheden, soort, waarde_nodig = VELDEN[attrs["veld"]]
        if attrs["eenheid"] not in eenheden:
            raise serializers.ValidationError(_("Kies gram of kilo."))
        if not _sleutel_klopt(soort, attrs["sleutel"]):
            raise _ongeldig()
        if (attrs["ingredient"] is not None) != (attrs["veld"] in MET_INGREDIENT):
            raise _ongeldig()
        if not _kind_klopt(attrs) or not _waarde_klopt(attrs, waarde_nodig):
            raise _ongeldig()
        waarde = attrs["waarde"]
        if attrs["veld"] == "aantal" and (waarde < 1 or waarde != waarde.to_integral_value()):
            raise serializers.ValidationError(_("Vul een heel getal in."))
        return _een_keer(attrs)


def _kind_klopt(attrs: dict[str, Any]) -> bool:
    """``kind`` moet bij kindregel en nieuw_koppel, mag bij weekwater, volgorde en wissel (dan met
    een regelsleutel zoals bij ``kindregel``: ook ``nieuw-<n>`` en een regel van de kindproef,
    koude blik 69e148947 H1), en hoort nergens anders."""
    veld, kind = attrs["veld"], attrs["kind"]
    if kind is None:
        return veld not in KIND_MOET
    if veld in KIND_MAG:
        return _sleutel_klopt("kindregel", attrs["sleutel"])
    return veld in KIND_MOET


def _waarde_klopt(attrs: dict[str, Any], waarde_nodig: bool) -> bool:
    """Een waarde waar die moet; 0 of 1 voor een vlag; een hele plek voor de volgorde."""
    veld, waarde = attrs["veld"], attrs["waarde"]
    if waarde is None:
        return not waarde_nodig
    if veld in ("per_batch", "weekwater"):
        return waarde in (0, 1)
    if veld == "volgorde":
        return bool(waarde <= MAX_PLEK and waarde == waarde.to_integral_value())
    return True


def _een_keer(attrs: dict[str, Any]) -> dict[str, Any]:
    """Een gewicht getypt bij N keer het recept, terug naar één keer (N valt weg)."""
    keer = attrs.pop("keer", 1)
    if keer == 1:
        return attrs
    if attrs["veld"] not in KEER_VELDEN or attrs["eenheid"] not in ("g", "kg"):
        raise _ongeldig()
    attrs["waarde"] = attrs["waarde"] / keer
    # Niet afronden: het recept bewaart de gram op 0,0001 g (productowner 9 dec, VOOR_PO 15), anders
    # is N keer het bewaarde getal niet meer het getypte (10,9 g bij 37x werd 10,7 g).
    attrs["fijn"] = True
    return attrs


class StapSerializer(serializers.Serializer):  # type: ignore[misc]
    """Eén bereidingsstap van de kop (zoals ``preparation_steps`` van de oude invoer)."""

    instruction = serializers.CharField(max_length=2000, allow_blank=True)
    duration_minutes = serializers.IntegerField(
        required=False, allow_null=True, min_value=0, max_value=100000, default=None
    )
    temperature = serializers.IntegerField(
        required=False, allow_null=True, min_value=-50, max_value=500, default=None
    )


class KopSerializer(serializers.Serializer):  # type: ignore[misc]
    """Wat het scherm naast de lijst stuurt en niet rekent (plan oude invoer weg, O1): naam,
    categorie, bereiding, voorraad en uitgang. Alleen wat er staat, verandert."""

    naam = serializers.CharField(required=False, max_length=200)
    categorie = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    bereiding = StapSerializer(many=True, required=False, max_length=100)
    houd_voorraad = serializers.BooleanField(required=False)
    uitgang = serializers.ChoiceField(choices=["verkoop", "verbruik"], required=False)

    def to_internal_value(self, data: Any) -> Any:
        _alleen(data, {"naam", "categorie", "bereiding", "houd_voorraad", "uitgang"})
        return super().to_internal_value(data)

    def validate_naam(self, value: str) -> str:
        if not value.strip():
            raise _ongeldig()  # het scherm meldt een lege naam al vóór opslaan
        return value.strip()


class WijzigingenSerializer(serializers.Serializer):  # type: ignore[misc]
    """De body met getypte wijzigingen (voorbeeld en opslaan); niet samen met de oude invoer."""

    wijzigingen = WijzigingSerializer(many=True, allow_empty=True, max_length=MAX_WIJZIGINGEN)
    loaded_updated_at = serializers.DateTimeField(required=False, default=None)
    kop = KopSerializer(required=False, default=dict)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if isinstance(self.initial_data, dict) and set(self.initial_data) - {
            "wijzigingen",
            "loaded_updated_at",
            "kop",
        }:
            # Eén van beide: de getypte wijzigingen of de oude invoer (structuur, productie,
            # producten, versie), niet allebei.
            raise _ongeldig()
        return attrs


def _alleen(initial: Any, sleutels: set[str]) -> None:
    """Alleen deze sleutels in de body (gesloten, zoals ``WijzigingenSerializer``)."""
    if isinstance(initial, dict) and set(initial) - sleutels:
        raise serializers.ValidationError({"non_field_errors": [_("Ongeldige invoer.")]})


class ProefWijzigingenSerializer(serializers.Serializer):  # type: ignore[misc]
    """Proef opslaan met getypte wijzigingen (R9c): de lijst op de stand van de proef, met de
    getypte productgetallen en de keuze per gedeeld subrecept zoals de oude proefopslag."""

    wijzigingen = WijzigingSerializer(many=True, allow_empty=True, max_length=MAX_WIJZIGINGEN)
    producten = ProefProductSerializer(many=True, required=False, default=list)
    geladen_bijgewerkt = serializers.DateTimeField()
    subrecept_keuzes = serializers.DictField(
        child=serializers.ChoiceField(choices=["alle", "eigen"]), required=False, default=dict
    )
    kop = KopSerializer(required=False, default=dict)

    def to_internal_value(self, data: Any) -> Any:
        _alleen(data, {"wijzigingen", "geladen_bijgewerkt", "subrecept_keuzes", "producten", "kop"})
        return super().to_internal_value(data)

    def validate_subrecept_keuzes(self, value: dict[str, str]) -> dict[int, str]:
        try:
            return {int(k): v for k, v in value.items()}
        except ValueError as exc:
            raise _ongeldig() from exc


class ProefWijzigingenVoorbeeldSerializer(serializers.Serializer):  # type: ignore[misc]
    """Het voorbeeld van een open proef met getypte wijzigingen (R9c); zonder guard."""

    versie = serializers.IntegerField(min_value=1)
    wijzigingen = WijzigingSerializer(many=True, allow_empty=True, max_length=MAX_WIJZIGINGEN)
    producten = ProefProductSerializer(many=True, required=False, default=list)

    def to_internal_value(self, data: Any) -> Any:
        _alleen(data, {"versie", "wijzigingen", "producten"})
        return super().to_internal_value(data)


class WijzigingenVoorbeeldSerializer(serializers.Serializer):  # type: ignore[misc]
    """Het voorbeeld met getypte wijzigingen op live (R9d): ook de getypte productgetallen van
    een nieuwe proef die nog niet is opgeslagen (zoals het voorbeeld met de oude invoer)."""

    wijzigingen = WijzigingSerializer(many=True, allow_empty=True, max_length=MAX_WIJZIGINGEN)
    producten = ProefProductSerializer(many=True, required=False, default=list)
    # Een nieuwe proef die nog niet is opgeslagen (receptversies aan): een gedeeld subrecept mag
    # dan gewijzigd worden, zoals in een open proef (koude blik 7f7b4953d, M5).
    nieuwe_proef = serializers.BooleanField(required=False, default=False)

    def to_internal_value(self, data: Any) -> Any:
        _alleen(data, {"wijzigingen", "producten", "nieuwe_proef"})
        return super().to_internal_value(data)
