"""Waarschuwing voor bio-certificaten die verlopen (docs/features/winkelpaginas.md, "Keuring").

Een certificaat telt als "verloopt" als het binnen ``WAARSCHUW_DAGEN`` dagen afloopt (of al
verlopen is) en er voor dezelfde leverancier (of voor de bakkerij zelf) geen certificaat is
dat langer doorloopt. De melding is systeemgestuurd: ze sluit vanzelf zodra er een nieuw
certificaat is ingevoerd.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from django.utils import timezone
from django.utils.translation import gettext, ngettext

from alerts.models import Alert
from core.models import Tenant
from sourcing.models_certificaat import BioCertificaat

WAARSCHUW_DAGEN = 60
ALERT_TYPE = "biocertificaat_verloopt"
LINK = "/leveringen/certificaten/"


@dataclass(frozen=True)
class Verloop:
    certificaat: BioCertificaat
    dagen: int

    @property
    def houder(self) -> str:
        supplier = self.certificaat.supplier
        return supplier.name if supplier is not None else "je eigen bakkerij"

    @property
    def verlopen(self) -> bool:
        return self.dagen < 0


def verlopende_certificaten(tenant: Tenant, op: date | None = None) -> list[Verloop]:
    """Per houder het laatst aflopende certificaat, als dat binnen de termijn afloopt."""
    dag = op or timezone.localdate()
    laatste: dict[int | None, BioCertificaat] = {}
    for cert in BioCertificaat.objects.for_tenant(tenant).select_related("supplier"):
        huidig = laatste.get(cert.supplier_id)
        if huidig is None or cert.geldig_tot > huidig.geldig_tot:
            laatste[cert.supplier_id] = cert
    grens = dag + timedelta(days=WAARSCHUW_DAGEN)
    uitkomst = [
        Verloop(cert, (cert.geldig_tot - dag).days)
        for cert in laatste.values()
        if cert.geldig_tot <= grens
    ]
    return sorted(uitkomst, key=lambda v: v.dagen)


def _tekst(verlopen: list[Verloop]) -> tuple[str, str]:
    if len(verlopen) == 1:
        v = verlopen[0]
        if v.verlopen:
            titel = f"Bio-certificaat van {v.houder} is verlopen"
        else:
            titel = f"Bio-certificaat van {v.houder} verloopt over {v.dagen} dagen"
    else:
        titel = f"{len(verlopen)} bio-certificaten verlopen binnenkort"
    regels = [
        f"{v.houder}: {v.certificaat.nummer}, geldig tot {v.certificaat.geldig_tot:%d-%m-%Y}"
        for v in verlopen
    ]
    bericht = (
        "Zonder geldig certificaat toont de webshop geen bio-claim meer. "
        "Vraag een nieuw certificaat op en voer het in. " + "; ".join(regels) + "."
    )
    return titel, bericht


def meld_verlopende_certificaten(tenant: Tenant, op: date | None = None) -> int:
    """Zet, werk bij of sluit de melding; geeft het aantal verlopende certificaten terug."""
    # audit: geen gebruikersactie - dagelijkse cron (check_biocertificaten) zet een systeemmelding
    verlopen = verlopende_certificaten(tenant, op)
    bestaand = Alert.objects.filter(tenant=tenant, alert_type=ALERT_TYPE, is_read=False).first()
    if not verlopen:
        if bestaand:
            bestaand.is_read = True
            bestaand.save(update_fields=["is_read"])
        return 0
    titel, bericht = _tekst(verlopen)
    if bestaand:
        bestaand.title = titel
        bestaand.message = bericht
        bestaand.link = LINK
        bestaand.save(update_fields=["title", "message", "link"])
    else:
        Alert.objects.create(
            tenant=tenant, alert_type=ALERT_TYPE, title=titel, message=bericht, link=LINK
        )
    return len(verlopen)


def status_van(cert: BioCertificaat, dag: date, verloop: Verloop | None) -> tuple[str, str]:
    """Label en kleur voor de lijst: (tekst, "rood" | "oranje" | "groen" | "")."""
    if cert.geldig_tot < dag:
        return gettext("Verlopen"), "rood"
    if cert.geldig_van > dag:
        return gettext("Nog niet geldig"), ""
    if verloop is not None:
        label = ngettext(
            "Verloopt over %(dagen)s dag", "Verloopt over %(dagen)s dagen", verloop.dagen
        ) % {"dagen": verloop.dagen}
        return label, "oranje"
    return gettext("Geldig"), "groen"
