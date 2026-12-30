"""Omzetting van het oude Skal-nummer naar het keurmerk per bakkerij (migratie 0046).

Los van de migratie zodat hij testbaar is; de migratie geeft de historische modellen mee.
Elke huisstijl met ``skal_nummer`` en nog leeg keurmerk krijgt het beeld van vóór de
omzetting: orgaan "Skal", dat nummer, code "NL-BIO-01". De link wordt de TRACES-link van het
eigen certificaat dat op ``op`` geldt (zonder leverancier, zelfde tenant); zonder zo'n
certificaat blijft de link leeg. Er wordt nooit een link verzonnen.
"""

from __future__ import annotations

from datetime import date
from typing import Any


def zet_skal_om(brandkit_model: Any, certificaat_model: Any, op: date) -> int:
    """Vul het keurmerk uit ``skal_nummer``; geeft het aantal omgezette huisstijlen."""
    # audit: geen gebruikersactie - eenmalige datamigratie, zelfde zichtbare tekst als ervoor.
    aantal = 0
    for kit in brandkit_model.objects.exclude(skal_nummer="").filter(keurmerk_nummer=""):
        certificaat = (
            certificaat_model.objects.filter(
                tenant_id=kit.tenant_id,
                supplier__isnull=True,
                geldig_van__lte=op,
                geldig_tot__gte=op,
            )
            .exclude(traces_url="")
            .order_by("-geldig_tot")
            .first()
        )
        brandkit_model.objects.filter(pk=kit.pk).update(
            keurmerk_orgaan="Skal",
            keurmerk_nummer=kit.skal_nummer,
            keurmerk_code="NL-BIO-01",
            keurmerk_link=certificaat.traces_url if certificaat else "",
        )
        aantal += 1
    return aantal


def maak_keurmerk_leeg(brandkit_model: Any) -> None:
    """Terugweg van de migratie: het keurmerk leeg, ``skal_nummer`` is nooit aangeraakt."""
    # audit: geen gebruikersactie - terugweg van een datamigratie.
    brandkit_model.objects.update(
        keurmerk_orgaan="", keurmerk_nummer="", keurmerk_code="", keurmerk_link=""
    )
