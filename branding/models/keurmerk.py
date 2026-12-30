"""Biologisch keurmerk van de bakkerij (docs/plans/PLAN_KEURMERK_LANDNEUTRAAL.md).

Eigen bestand omdat ``brandkit.py`` op het regelplafond zit; ``BrandKit`` erft deze velden.
Abstract: de kolommen blijven in de tabel van ``BrandKit``.

Het keurmerk is van de bakker: orgaan, nummer, code en link worden letterlijk getoond, in elk
land met de eigen controle-instantie. Alleen "Biologisch gecertificeerd" is MadeFlow-tekst.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.utils.translation import gettext


def valideer_https_link(waarde: str) -> None:
    """Vangnet naast het formulier: alleen een volledige https-link met host."""
    delen = urlsplit(waarde or "")
    if waarde and (delen.scheme != "https" or not delen.hostname):
        raise ValidationError(gettext("Alleen een https-link."))


class KeurmerkVelden(models.Model):
    """Velden van het biologisch keurmerk op de huisstijl."""

    # Oud veld (alleen Skal, alleen cijfers). Vervalt een release na de omzetting naar de velden
    # hieronder (migratie 0046); tot dan niet meer schrijven of tonen.
    skal_nummer = models.CharField(
        max_length=10,
        blank=True,
        default="",
        validators=[RegexValidator(r"^\d{4,10}$", "Een Skal-nummer bestaat alleen uit cijfers.")],
        help_text="Skal-nummer van het biologisch certificaat (bijv. 117746). Leeg = niet tonen.",
    )
    keurmerk_orgaan = models.CharField(
        max_length=80,
        blank=True,
        default="",
        help_text="Controle-instantie, zoals op je certificaat (bijv. Skal).",
    )
    keurmerk_nummer = models.CharField(
        max_length=60,
        blank=True,
        default="",
        help_text="Je eigen nummer bij die instantie. Leeg = geen keurmerk op de website.",
    )
    keurmerk_code = models.CharField(
        max_length=20,
        blank=True,
        default="",
        help_text="Code van de controle-instantie (bijv. NL-BIO-01). Verplicht bij een nummer.",
    )
    keurmerk_link = models.URLField(
        max_length=300,
        blank=True,
        default="",
        validators=[valideer_https_link],
        help_text="Waar een klant het certificaat kan nakijken (bijv. TRACES). Mag leeg.",
    )

    class Meta:
        abstract = True

    def clean(self) -> None:
        """Vangnet naast het formulier: een nummer zonder code mag niet (EU 2018/848, art. 32)."""
        super().clean()
        if self.keurmerk_nummer.strip() and not self.keurmerk_code.strip():
            raise ValidationError(
                {
                    "keurmerk_code": gettext(
                        "Vul ook de code van de controle-instantie in (bijv. NL-BIO-01); "
                        "zonder code mag het EU-biologo niet op je website."
                    )
                }
            )

    @property
    def keurmerk_aan(self) -> bool:
        """EU-biologo en bio-regel alleen met nummer én code van de controle-instantie.

        Fail-closed: de EU-biovermelding vraagt de code; zonder code geen logo.
        """
        return bool(self.keurmerk_nummer.strip() and self.keurmerk_code.strip())

    @property
    def keurmerk_houder(self) -> str:
        """Orgaan en nummer letterlijk, bijv. "Skal 117746"; leeg als het keurmerk uit staat."""
        if not self.keurmerk_aan:
            return ""
        return " ".join(
            d for d in (self.keurmerk_orgaan.strip(), self.keurmerk_nummer.strip()) if d
        )

    @property
    def keurmerk_regel(self) -> str:
        """Orgaan, nummer en code met een middenpunt (welkomblok); leeg als het keurmerk uit staat."""
        if not self.keurmerk_aan:
            return ""
        return f"{self.keurmerk_houder} · {self.keurmerk_code.strip()}"
