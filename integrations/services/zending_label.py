"""Label aanvragen en printen (docs/features/verzendkoppeling.md).

Aanvragen is synchroon en snel: een ``Zending`` in ``aangevraagd`` en twee Celery-
taken na de commit (zending maken, label ophalen; elk één externe call). Label maken
verandert de orderstatus niet (besluit 3a): pas de eerste PostNL-scan doet dat.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import timedelta
from io import BytesIO
from typing import Any

from django.db import transaction
from django.utils import timezone
from pypdf import PdfReader, PdfWriter

from core.logging import get_logger
from core.services.activity_log import log_activity
from integrations.models import Zending
from integrations.services.vervoerder_koppeling import actieve_koppeling
from integrations.vervoerders.base import AANGEVRAAGD, FOUT, LABEL_GEMAAKT, ZendingAanvraag
from orders.pdf.labels import labels_op_a4

logger = get_logger(__name__)

ADRESDELEN = ("shipping_street", "shipping_house_number", "shipping_postcode", "shipping_city")


class LabelGeweigerd(ValueError):
    """Deze order kan (nog) geen label krijgen; de reden is voor de bakker."""


def zending_aanvraag(zending: Zending) -> ZendingAanvraag:
    """De aanvraag voor de vervoerder uit de adresdelen van de order."""
    order = zending.order
    return ZendingAanvraag(
        referentie=zending.referentie,
        soort=zending.soort,
        naam=order.shipping_name or (order.customer.name if order.customer else ""),
        straat=order.shipping_street or "",
        huisnummer=order.shipping_house_number or "",
        toevoeging=order.shipping_house_number_suffix or "",
        postcode=order.shipping_postcode or "",
        plaats=order.shipping_city or "",
        land=order.shipping_country or "NL",
        omschrijving=order.order_number or "",
        colli=zending_colli(zending),
    )


def zending_colli(zending: Zending) -> int:
    """Aantal pakketten van een heen-zending: het gewicht van de order (multi collo)."""
    from orders.services.pakket_herrekening import fysieke_pakketten

    if zending.soort != "pakket":
        return 1
    return fysieke_pakketten(zending.order)


# Een aanvraag die zo lang op "aangevraagd" staat, is blijven hangen (worker gestopt,
# soft-limit): dan mag de bakker opnieuw proberen en start de taak opnieuw.
HANG_NA = timedelta(minutes=10)


def zending_hangt(zending: Any, nu: Any = None) -> bool:
    """Staat de label-aanvraag al langer dan ``HANG_NA`` op aangevraagd?"""
    if zending is None or zending.status != AANGEVRAAGD or not zending.updated_at:
        return False
    return bool((nu or timezone.now()) - zending.updated_at > HANG_NA)


def label_ontbreekt(zending: Any) -> bool:
    """Label gemaakt volgens de vervoerder, maar er is geen PDF opgehaald."""
    return bool(zending is not None and zending.status == LABEL_GEMAAKT and not zending.label_pdf)


def weigerreden(tenant: Any, order: Any) -> str | None:
    """Waarom deze order geen label krijgt, of ``None``. Fail-closed."""
    nummer = order.order_number or order.pk
    if order.tenant_id != tenant.pk:
        return "Deze bestelling hoort niet bij jouw bakkerij."
    if order.fulfilment_type != "delivery" or not order.shipping_method:
        return f"Bestelling {nummer} gaat niet per post."
    if order.status != "processing":
        return f"Bestelling {nummer} is nog niet klaar om te versturen."
    if any(not getattr(order, veld) for veld in ADRESDELEN):
        return f"Bij bestelling {nummer} mist een deel van het adres."
    from orders.services.herroeping import herroeping_weigerreden

    return herroeping_weigerreden(order)


def zending_blok(tenant: Any, order: Any) -> dict[str, Any] | None:
    """Context voor de kaart "Verzending" op de orderdetail; ``None`` buiten een betaalde
    post-bestelling (dan blijft het gewone statusblok staan).

    De stap komt uit ``verzendstap()``, zodat lijst en detail nooit iets anders zeggen.
    ``order.status_logs`` is door de view al geprefetcht. Drie queries (zending, koppeling,
    mail-instelling), alleen bij post.
    """
    # audit: geen gebruikersactie - readonly context voor de orderdetail
    from integrations.services.verzendstap import bakkerij_stand, verzendstap

    if order.fulfilment_type != "delivery" or not order.shipping_method:
        return None
    zending = Zending.objects.for_tenant(tenant).filter(order=order, richting="heen").first()
    stand = bakkerij_stand(tenant)
    stap = verzendstap(order, zending, stand)
    if stap is None:
        return None
    stap = _zonder_verzendacties_bij_herroeping(order, stap)
    klant_mail = stand.ingepakt_mail and bool(order.customer_id and order.customer.email)
    return {
        "zending": zending,
        "stap": stap,
        "gekoppeld": stand.gekoppeld,
        "ingepakt_mail": klant_mail,
        **_kaartregels(order, zending, stap, klant_mail=klant_mail),
    }


def _zonder_verzendacties_bij_herroeping(order: Any, stap: Any) -> Any:
    """Open herroeping vóór verzending: geen Ingepakt, Label, Printen of Verzonden op de kaart.

    Zelfde regel als de lijst (``verzendstap._herroepen_weergave``); de server weigert ze al.
    """
    from dataclasses import replace

    from integrations.services.verzendstap import (
        ACTIE_INGEPAKT,
        ACTIE_LABEL,
        ACTIE_PRINTEN,
        ACTIE_VERZONDEN,
    )
    from orders.services.herroeping import open_herroeping_voor_verzending

    if order.status != "processing" or not open_herroeping_voor_verzending(order):
        return stap
    weg = (ACTIE_INGEPAKT, ACTIE_LABEL, ACTIE_PRINTEN, ACTIE_VERZONDEN)
    return replace(stap, acties=tuple(a for a in stap.acties if a not in weg))


def _chip_form(order: Any, chip: str, klant_mail: bool) -> dict[str, Any]:
    """URL, verborgen velden en bevestiging van de doorzet-knop (één formulier in de template)."""
    from django.urls import reverse

    if chip == "ingepakt":
        bevestig = (
            "Bestelling als ingepakt melden? De klant krijgt een mail dat de bestelling is ingepakt."
            if klant_mail
            else "Bestelling als ingepakt melden? De klant krijgt hier geen mail over."
        )
        return {
            "url": reverse("orders:ingepakt"),
            "velden": [("orders", order.pk)],
            "bevestig": bevestig,
        }
    if chip in ("label_maken", "bezorgd"):
        return {
            "url": reverse("orders:verzend_actie"),
            "velden": [("actie", chip), ("orders", order.pk)],
            "bevestig": "Bestelling als bezorgd afronden?" if chip == "bezorgd" else "",
        }
    heeft_mail = bool(order.customer_id and order.customer.email)
    bevestig = (
        "Bestelling als verzonden melden? De klant krijgt nu jullie onderweg-mail."
        if heeft_mail
        else "Bestelling als verzonden melden? De klant heeft geen e-mailadres en krijgt geen mail."
    )
    return {
        "url": reverse("orders:verzend_verzonden"),
        "velden": [("order", order.pk)],
        "bevestig": bevestig,
    }


# Doorzet-knop per stap (zelfde vorm als het statusblok bij afhalen en bezorgen).
_STAP_ACTIE = {
    "Ingepakt": "ingepakt",
    "Label": "label_maken",
    "Onderweg": "verzonden",
    "Bezorgd": "bezorgd",
}
_ACTIE_TEKST = {
    "ingepakt": "Ingepakt melden",
    "label_maken": "Label maken",
    "verzonden": "Verzonden melden",
    "bezorgd": "Bezorgd melden",
}


def _track_staten(staten: list[str]) -> list[str]:
    """Verzendstap-staten naar die van het statusblok: done, current, upcoming, disabled."""
    klaar = [i for i, staat in enumerate(staten) if staat == "klaar"]
    laatste = klaar[-1] if klaar else -1
    alles_klaar = len(klaar) == len(staten)
    uit = []
    for index, staat in enumerate(staten):
        if staat == "klaar":
            uit.append("current" if index == laatste and not alles_klaar else "done")
        elif staat in ("volgende", "bezig"):
            uit.append("upcoming")
        else:
            uit.append("disabled")
    return uit


def _tijden(order: Any, zending: Any) -> dict[str, Any]:
    """Tijd per stap voor de rechterkolom (zoals het statusblok)."""
    from orders.services.status_track import _find_timestamp

    status = zending.status if zending is not None else ""
    scan = zending.laatste_status_at if zending is not None else None
    return {
        "Betaald": _find_timestamp("processing", list(order.status_logs.all())),
        "Op rekening": _find_timestamp("processing", list(order.status_logs.all())),
        "Ingepakt": order.ingepakt_op,
        "Onderweg": scan if status in ("onderweg", "bezorgd") else None,
        "Bezorgd": scan if status == "bezorgd" else None,
    }


def _chip_stap(stap: Any) -> str:
    """De eerste open stap waar nu echt iets kan; daar komt de doorzet-knop."""
    for naam, staat in stap.stappen:
        if staat in ("volgende", "") and _STAP_ACTIE.get(naam, "") in stap.acties:
            return str(naam)
    return ""


def _regel(
    naam: str, staat: str, track: str, *, chip_naam: str, stap: Any, extra: str
) -> dict[str, Any]:
    actie = _STAP_ACTIE.get(naam, "") if naam == chip_naam else ""
    if actie:
        track = "upcoming"
    elif track == "upcoming" and staat != "bezig":
        track = "disabled"  # open stap zonder actie: grijs
    tekst = _ACTIE_TEKST.get(actie, "")
    if actie == "label_maken" and stap.stap in ("label_fout", "label_bezig", "label_klaar"):
        tekst = "Label opnieuw proberen"
    return {
        "naam": naam,
        "klasse": f"status-track__step--{track}" + (" status-track__step--bar" if actie else ""),
        "track": track,
        "bezig": staat == "bezig",
        "extra": extra if naam == "Label" else "",
        "actie": actie,
        "actie_tekst": tekst,
    }


def _kaartregels(order: Any, zending: Any, stap: Any, *, klant_mail: bool) -> dict[str, Any]:
    """Regels in de vorm van het statusblok plus hoogstens één doorzet-knop.

    Acties die geen doorzet-knop zijn (Label maken vóór Ingepakt) komen als ``overige`` onder
    de stappen; printen en adres apart in de template.
    """
    tijden = _tijden(order, zending)
    chip_naam = _chip_stap(stap)
    chip = _STAP_ACTIE.get(chip_naam, "")
    barcode = zending.barcode if zending is not None else ""
    staten = [staat for _, staat in stap.stappen]
    regels = []
    for (naam, staat), track in zip(stap.stappen, _track_staten(staten), strict=True):
        regel = _regel(naam, staat, track, chip_naam=chip_naam, stap=stap, extra=barcode)
        regel["tijd"] = tijden.get(naam)
        regels.append(regel)
    # Alleen wat verzend_actie kan (ingepakt, label_maken); Verzonden is altijd de doorzet-knop.
    overige = [a for a in stap.acties if a in ("ingepakt", "label_maken") and a != chip]
    return {
        "regels": regels,
        "chip": chip,
        "chip_form": _chip_form(order, chip, klant_mail) if chip else None,
        "overige": [(a, _ACTIE_TEKST[a]) for a in overige],
        "klant_mail": klant_mail,
    }


def vraag_label_aan(*, tenant: Any, order: Any, actor: Any, request: Any = None) -> Zending:
    """Maak of hergebruik de heen-zending en zet de taken klaar na de commit."""
    from integrations.tasks import maak_zending_taak

    koppeling = actieve_koppeling(tenant)
    reden = "Er is geen vervoerder gekoppeld." if koppeling is None else weigerreden(tenant, order)
    if reden:
        raise LabelGeweigerd(reden)
    assert koppeling is not None
    with transaction.atomic():
        zending = (
            Zending.objects.for_tenant(tenant)
            .select_for_update()
            .filter(order=order, richting="heen")
            .first()
        )
        opnieuw = zending is not None and (zending_hangt(zending) or label_ontbreekt(zending))
        if zending is not None and zending.status != FOUT and not opnieuw:
            return zending  # type: ignore[no-any-return]
        if zending is None:
            zending = Zending.objects.create(
                tenant=tenant,
                order=order,
                koppeling=koppeling,
                soort=order.shipping_method,
                referentie=f"{order.order_number or order.pk}-heen",
            )
        else:
            zending.status, zending.fout_melding = AANGEVRAAGD, ""
            zending.save(update_fields=["status", "fout_melding", "updated_at"])
        tenant_id, zending_id = tenant.pk, zending.pk
        transaction.on_commit(lambda: maak_zending_taak.delay(tenant_id, zending_id))
    log_activity(
        tenant=tenant,
        actor=actor,
        action="label_aangevraagd",
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or "",
        request=request,
    )
    return zending  # type: ignore[no-any-return]


def vraag_labels_aan(
    *, tenant: Any, orders: Iterable[Any], actor: Any, request: Any = None
) -> tuple[list[Zending], list[str]]:
    """Per order hetzelfde als ``vraag_label_aan``; overgeslagen orders met reden terug."""
    gelukt: list[Zending] = []
    overgeslagen: list[str] = []
    for order in orders:
        try:
            gelukt.append(vraag_label_aan(tenant=tenant, order=order, actor=actor, request=request))
        except LabelGeweigerd as exc:
            overgeslagen.append(str(exc))
    return gelukt, overgeslagen


def printbatch_pdf(*, tenant: Any, orders: list[Any]) -> bytes:
    """Eerst de labels, dan de pakbonnen, in één PDF.

    Standaard het gewone label, 4 per A4. Met het huisstijllabel aan (``LabelHuisstijl``) per
    label een A5-vel met eigen blok en versiering (``label_huisstijlvel``).

    Alleen opgeslagen labels; geen externe call. ``orders`` is tenant-gescoped en
    geprefetcht met ``lines__product`` (contract van ``verzamel_pakbonnen``).
    """
    # audit: geen gebruikersactie - leest alleen opgeslagen labels en pakbonnen
    from branding.services_packbon import get_packbon_paper_size
    from orders.pdf.pdf_service import batch_packing_slip_bytes
    from orders.services.pakbon_batch import verzamel_pakbonnen

    zendingen = (
        Zending.objects.for_tenant(tenant)
        .filter(order__in=orders, richting="heen", label_pdf__isnull=False)
        .exclude(label_pdf="")
        .select_related("order__customer", "tenant")
    )
    labels = []
    for zending in zendingen:
        with zending.label_pdf.open("rb") as bestand:
            labels.append((zending, bestand.read()))
    delen = _labelvellen(tenant, labels) if labels else []
    pakbonnen, _overgeslagen = verzamel_pakbonnen(tenant, orders)
    if pakbonnen:
        delen.append(batch_packing_slip_bytes(pakbonnen, get_packbon_paper_size(tenant)))
    if not delen:
        raise LabelGeweigerd("Er is niets om te printen.")
    writer = PdfWriter()
    for deel in delen:
        for pagina in PdfReader(BytesIO(deel)).pages:
            writer.add_page(pagina)
    uit = BytesIO()
    writer.write(uit)
    return uit.getvalue()


def _labelvellen(tenant: Any, labels: list[tuple[Any, bytes]]) -> list[bytes]:
    """Gewoon label 4 per A4, of met het huisstijllabel aan een A5-vel per label."""
    from integrations.models import LabelHuisstijl
    from integrations.services.label_huisstijlvel import huisstijlvel_voor

    huisstijl = LabelHuisstijl.objects.for_tenant(tenant).first()
    if huisstijl is None or not huisstijl.aan:
        return [labels_op_a4([pdf for _zending, pdf in labels])]
    versiering = _lees_versiering(huisstijl)
    return [huisstijlvel_voor(pdf, zending, versiering) for zending, pdf in labels]


def _lees_versiering(huisstijl: Any) -> bytes | None:
    """Eén keer per batch; onleesbaar of weg = A5 zonder versiering, de batch gaat door."""
    if not huisstijl.versiering:
        return None
    try:
        with huisstijl.versiering.open("rb") as bestand:
            return bytes(bestand.read())
    except OSError:
        logger.warning("label_versiering_onleesbaar", tenant_id=huisstijl.tenant_id)
        return None
