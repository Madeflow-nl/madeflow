"""Serializer voor de pakbon-upload (de voordeur).

ADR-0002: de view bindt hieraan en leest nooit zelf ``request.FILES``/``request.POST``.
De tenant komt uit ``request.tenant`` in de view (niet uit de payload), anders dan de
superuser-recepten-import die cross-tenant een ``tenant_id`` meekrijgt.
"""

from __future__ import annotations

import os
from decimal import Decimal
from typing import Any

from django.utils import timezone
from django.utils.translation import gettext as _
from rest_framework import serializers

from core.validators import validate_pakbon_upload
from recipes.services.recipe_import.units import to_grams
from sourcing.models import PrijsSoort, RegelSoort


def _is_gewichtseenheid(eenheid: str) -> bool:
    """True als ``eenheid`` zich naar grammen laat brengen (kg/g/l/ml e.d.).

    Single source of truth = ``to_grams`` (``units.py``); een lege of niet-massa
    eenheid (stuks/doos) levert geen grammen en is dus geen gewichtseenheid.
    """
    eenheid = (eenheid or "").strip()
    return bool(eenheid) and to_grams(Decimal("1"), eenheid).grams is not None


MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB
_FOTO_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
_PDF_EXTS = {".pdf"}
_TOEGESTANE_EXTS = _FOTO_EXTS | _PDF_EXTS


class PakbonUploadSerializer(serializers.Serializer):  # type: ignore[misc]
    """Valideer de pakbon-upload: een foto of PDF, max 25 MB."""

    foto = serializers.FileField()

    def validate_foto(self, value: Any) -> Any:
        ext = os.path.splitext(value.name)[1].lower()
        if ext not in _TOEGESTANE_EXTS:
            raise serializers.ValidationError(
                _("Gebruik een foto (jpg/png) of een PDF van de pakbon.")
            )
        if value.size > MAX_UPLOAD_BYTES:
            raise serializers.ValidationError(_("Bestand te groot (max 25 MB)."))
        # Buitendeur: controleer de werkelijke inhoud (magic bytes), niet de extensie.
        validate_pakbon_upload(value)
        return value


class RegelKoppelSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor het koppelen van een pakbonregel aan een ingredient (de controle)."""

    ingredient_id = serializers.IntegerField(min_value=1)


class RegelInhoudSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor het opslaan van inhoud-per-stuk + prijs op een pakbonregel (de controle).

    De bakker bevestigt wat één stuk weegt (een getal + eenheid) en optioneel de prijs.
    Single-field validatie hier; de service (``set_regel_inhoud``) berekent het canonieke
    ``netto_gewicht_g`` en heeft dezelfde cross-field check als fail-closed vangnet (ADR-0002
    regel 2). ``inhoud_per_stuk`` leeg = puur-stuks (geen gewicht). Een niet-massa
    ``inhoud_eenheid`` (stuks/doos) wordt geaccepteerd -> netto null, geen verzonnen gewicht.
    ``stuks_per_colli`` is het middelste niveau (de 6 in "6x1 ltr"); leeg rekent als 1 en
    0 of negatief wordt hier al geweigerd, want dat zou een levering op nul zetten.
    """

    stuks_per_colli = serializers.DecimalField(
        max_digits=10,
        decimal_places=3,
        min_value=Decimal("1"),
        required=False,
        allow_null=True,
        default=None,
    )
    inhoud_per_stuk = serializers.DecimalField(
        max_digits=10, decimal_places=3, min_value=Decimal("0"), required=False, allow_null=True
    )
    inhoud_eenheid = serializers.CharField(
        max_length=20, required=False, allow_blank=True, default=""
    )
    inkoopprijs = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal("0"), required=False, allow_null=True
    )
    prijs_soort = serializers.ChoiceField(
        choices=PrijsSoort.choices, required=False, allow_blank=True, default=""
    )
    prijs_incl_btw = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        # Cross-field business rule (ook fail-closed in de service): een gewichtseenheid
        # zonder (positief) getal is een incoherente halve staat ("kg per stuk", geen kg).
        per_stuk = attrs.get("inhoud_per_stuk")
        if _is_gewichtseenheid(attrs.get("inhoud_eenheid", "")) and (
            per_stuk is None or per_stuk <= 0
        ):
            raise serializers.ValidationError(
                {"inhoud_per_stuk": _("Vul een inhoud per stuk in bij een gewichtseenheid.")}
            )
        return attrs


class RegelSoortSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor "dit is een kostenregel" (of juist weer een product).

    Elke leveranciersbon heeft regels die geen ingredient zijn: rolcontainer, veilingkrat,
    bezorgbijdrage. Het model classificeert ze, maar mist er een, en dan moet de bakker het
    kunnen zetten. Eén veld, choices uit ``RegelSoort``: een onbekende soort is een nette 400.
    """

    regel_soort = serializers.ChoiceField(choices=RegelSoort.choices)


class RegelBioSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor de bio aan/uit-toggle op een pakbonregel.

    De bakker zet de bio-status van een geleverde regel zelf (bv. Demeter, dat de AI niet
    als bio leest). Eén veld; de service zet het op de regel en leert het op de alias.
    """

    is_organic = serializers.BooleanField()


class RegelCorrectieSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor correctie van AI-gelezen naam, aantal en eenheid op een pakbonregel."""

    ruwe_naam = serializers.CharField(max_length=200, trim_whitespace=True)
    hoeveelheid = serializers.DecimalField(
        max_digits=10, decimal_places=3, min_value=Decimal("0"), required=False, allow_null=True
    )
    eenheid = serializers.CharField(max_length=20, required=False, allow_blank=True, default="")


class VoorraadtellingSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor de tel-actie ('Voorraad invoeren') op het massabalans-scherm.

    De bakker telt in z'n eigen gewichtseenheid (kg/g); de service rekent door naar
    grammen (canonieke basis). Een niet-massa-eenheid (stuks/onbekend) kan niet als
    voorraad-ijkpunt dienen -> hier al een nette 400 (de service heeft dezelfde
    fail-closed check als vangnet). De ``reden`` is vrijwillig (geen verplicht veld).
    """

    ingredient_id = serializers.IntegerField(min_value=1)
    hoeveelheid = serializers.DecimalField(
        max_digits=12, decimal_places=3, min_value=Decimal("0.001")
    )
    eenheid = serializers.CharField(max_length=20, required=False, default="kg")
    teldatum = serializers.DateField(required=False, default=timezone.localdate)
    reden = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if to_grams(attrs["hoeveelheid"], attrs.get("eenheid") or "kg").grams is None:
            raise serializers.ValidationError(
                {"eenheid": _("Tel de voorraad in een gewichtseenheid (kg of g).")}
            )
        if attrs["teldatum"] > timezone.localdate():
            raise serializers.ValidationError(
                {"teldatum": _("De teldatum kan niet in de toekomst liggen.")}
            )
        return attrs


class VoorraadtellingBulkRegelSerializer(serializers.Serializer):  # type: ignore[misc]
    """Een regel binnen de bulk-telstaat."""

    ingredient_id = serializers.IntegerField(min_value=1)
    hoeveelheid = serializers.DecimalField(
        max_digits=12, decimal_places=3, min_value=Decimal("0.001")
    )
    eenheid = serializers.CharField(max_length=20, required=False, default="kg")
    reden = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if to_grams(attrs["hoeveelheid"], attrs.get("eenheid") or "kg").grams is None:
            raise serializers.ValidationError(
                {"eenheid": _("Tel de voorraad in een gewichtseenheid (kg of g).")}
            )
        return attrs


class VoorraadtellingenBulkSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor de bulk-telstaat: een teldatum, meerdere ingevulde regels."""

    teldatum = serializers.DateField(required=False, default=timezone.localdate)
    regels = VoorraadtellingBulkRegelSerializer(many=True, allow_empty=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if attrs["teldatum"] > timezone.localdate():
            raise serializers.ValidationError(
                {"teldatum": _("De teldatum kan niet in de toekomst liggen.")}
            )
        return attrs


class RegelKloptSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor de 'Regel klopt'-actie: bevestig ingredient + bio + inhoud in één keer.

    ``ingredient_id`` is verplicht (de bevestigde koppeling). ``inhoud_per_stuk`` +
    ``inhoud_eenheid`` zijn het optionele stuks-profiel; afwezig = geen inhoud zetten.
    """

    ingredient_id = serializers.IntegerField(min_value=1)
    is_organic = serializers.BooleanField(required=False, default=False)
    inhoud_per_stuk = serializers.DecimalField(
        max_digits=10,
        decimal_places=3,
        min_value=Decimal("0.001"),
        required=False,
        allow_null=True,
        default=None,
    )
    inhoud_eenheid = serializers.CharField(
        max_length=20, required=False, allow_blank=True, default=""
    )


class NieuwIngredientSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor het bewust aanmaken van een nieuw ingredient vanuit de pakbon-review.

    De duplicaat-check (zelfde naam binnen de tenant) loopt in de view, die de tenant kent en
    het bestaande ingredient als suggestie kan teruggeven. ``gewicht_per_stuk_g`` is het
    optionele stuks-voorraadprofiel (bv. 60 g per ei).
    """

    naam = serializers.CharField(max_length=200, trim_whitespace=True)
    is_organic = serializers.BooleanField(required=False, default=False)
    gewicht_per_stuk_g = serializers.DecimalField(
        max_digits=10,
        decimal_places=3,
        min_value=Decimal("0.001"),
        required=False,
        allow_null=True,
        default=None,
    )


class MassabalansArchiveerSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor het handmatig archiveren ('Archiveer nu') van een periode.

    Fail-closed periode-validatie, spiegelt ``MassabalansPeriodeForm``: beide datums verplicht
    (een lege periode -> 400) en de einddatum mag niet vóór de begindatum liggen.
    """

    periode_start = serializers.DateField()
    periode_end = serializers.DateField()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if attrs["periode_start"] > attrs["periode_end"]:
            raise serializers.ValidationError(
                {"periode_end": _("De einddatum ligt vóór de begindatum.")}
            )
        return attrs


class HandmatigeRegelSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor één zelf ingevoerde leveringsregel (geen pakbon, geen AI).

    De bakker kiest een ingredient en telt wat er binnenkwam ("4 zak"), eventueel met wat
    één stuk weegt ("25 kg"). Zelfde cross-field regel als ``RegelInhoudSerializer``: een
    gewichtseenheid zonder positief getal is een halve staat en wordt hier al geweigerd;
    ``bereken_netto`` in de service is het fail-closed vangnet (ADR-0002 regel 2).
    """

    ingredient_id = serializers.IntegerField(min_value=1)
    hoeveelheid = serializers.DecimalField(
        max_digits=10, decimal_places=3, min_value=Decimal("0.001")
    )
    eenheid = serializers.CharField(max_length=20, required=False, allow_blank=True, default="")
    inhoud_per_stuk = serializers.DecimalField(
        max_digits=10,
        decimal_places=3,
        min_value=Decimal("0"),
        required=False,
        allow_null=True,
        default=None,
    )
    inhoud_eenheid = serializers.CharField(
        max_length=20, required=False, allow_blank=True, default=""
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        eenheid = (attrs.get("inhoud_eenheid") or "").strip()
        per_stuk = attrs.get("inhoud_per_stuk")
        if _is_gewichtseenheid(eenheid) and (per_stuk is None or per_stuk <= 0):
            raise serializers.ValidationError(
                {"inhoud_per_stuk": _("Vul een inhoud per stuk in bij een gewichtseenheid.")}
            )
        return attrs


class HandmatigeLeveringSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor het met de hand invoeren van een levering.

    De leverancier komt als id (bestaand) of als naam (nieuwe); precies één van beide, want
    een levering zonder leverancier heeft geen bewijswaarde. De leveringsdatum mag niet in
    de toekomst liggen: je legt vast wat er binnenkwam, niet wat nog moet komen. De tenant
    komt uit ``request.tenant`` in de view, nooit uit de payload.
    """

    supplier_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    supplier_naam = serializers.CharField(
        max_length=200, required=False, allow_blank=True, default=""
    )
    leveringsdatum = serializers.DateField()
    regels = HandmatigeRegelSerializer(many=True, allow_empty=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        supplier_id = attrs.get("supplier_id")
        naam = (attrs.get("supplier_naam") or "").strip()
        if supplier_id is None and not naam:
            raise serializers.ValidationError(
                {"supplier_id": _("Kies een leverancier of vul een naam in.")}
            )
        if supplier_id is not None and naam:
            raise serializers.ValidationError(
                {"supplier_naam": _("Kies een bestaande leverancier óf vul een nieuwe naam in.")}
            )
        if attrs["leveringsdatum"] > timezone.localdate():
            raise serializers.ValidationError(
                {"leveringsdatum": _("De leveringsdatum ligt in de toekomst.")}
            )
        return attrs


class FactuurUploadSerializer(serializers.Serializer):  # type: ignore[misc]
    """Valideer de factuur-upload: een foto of PDF, max 25 MB (zelfde deur als de pakbon)."""

    bestand = serializers.FileField()

    def validate_bestand(self, value: Any) -> Any:
        ext = os.path.splitext(value.name)[1].lower()
        if ext not in _TOEGESTANE_EXTS:
            raise serializers.ValidationError(
                _("Gebruik een foto (jpg/png) of een PDF van de factuur.")
            )
        if value.size > MAX_UPLOAD_BYTES:
            raise serializers.ValidationError(_("Bestand te groot (max 25 MB)."))
        # Buitendeur: controleer de werkelijke inhoud (magic bytes), niet de extensie.
        validate_pakbon_upload(value)
        return value
