"""Herroeping vastleggen: de motor achter "Herroepen" en (vanaf COMMIT_07) "Iets terugsturen".

Zie ``docs/features/herroeping.md`` (Vastleggen). Fail-closed: regels en termijn worden
hier opnieuw getoetst onder een row-lock op de order, zodat twee gelijktijdige
herroepingen samen nooit boven het gekochte aantal komen. De herroeping staat er altijd
eerst; retourstappen (label betalen) zijn nooit een voorwaarde.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core import signing
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import get_language, gettext, gettext_noop

from core.logging import get_logger
from core.services.activity_log import log_activity
from orders.models import Herroeping, HerroepingBron, HerroepingRegel, Order
from orders.services.bedenktijd import (
    HERROEPBARE_STATUSSEN,
    VERZONDEN_STATUSSEN,
    bedenktijd_open,
    dekt_hele_bestelling,
    herroepbare_regels,
    is_post_bestelling,
)
from orders.services.retour_aanmelden import maak_retour, via_vervoerder_verstuurd

if TYPE_CHECKING:
    from core.models import Tenant

logger = get_logger(__name__)

# Zinnen voor de klant; vertaald op het moment van weigeren (75T006).
NIET_GEVONDEN = gettext_noop("Geen bestelling gevonden met dit nummer en e-mailadres.")
TERMIJN_VOORBIJ = gettext_noop(
    "De bedenktijd van deze bestelling is voorbij. Neem contact op met de bakkerij."
)
NIET_HERROEPBAAR = gettext_noop(
    "Deze bestelling kun je niet herroepen. Neem contact op met de bakkerij."
)


def weigerzin(order: Order) -> str:
    """Termijn voorbij alleen als dat echt zo is; onbetaald of geannuleerd krijgt een eigen zin."""
    return gettext(TERMIJN_VOORBIJ if order.status in HERROEPBARE_STATUSSEN else NIET_HERROEPBAAR)


class HerroepingGeweigerd(ValueError):
    """Herroeping geweigerd; de tekst is een hele zin voor de klant."""


def zoek_order_voor_herroeping(tenant: Tenant, *, email: str, bestelnummer: str) -> Order:
    """Vind de post-bestelling op bestelnummer plus het e-mailadres van de klant.

    E-mail getrimd en zonder hoofdlettergevoeligheid tegen ``order.customer.email`` (het
    adres van de orderbevestiging); bestelnummer exact (getrimd, zonder ``#``, zonder
    hoofdlettergevoeligheid). Niet gevonden, ander adres, andere bakker of geen
    post-bestelling geven dezelfde zin: niets lekt over het bestaan van een bestelling.
    """
    # audit: geen gebruikersactie - opzoeken; het vastleggen logt
    adres = (email or "").strip()
    nummer = (bestelnummer or "").strip().lstrip("#").strip()
    if not adres or not nummer:
        raise HerroepingGeweigerd(gettext(NIET_GEVONDEN))
    order = (
        Order.objects.for_tenant(tenant)
        .select_related("customer")
        .filter(order_number__iexact=nummer, customer__email__iexact=adres)
        .first()
    )
    if order is None or not is_post_bestelling(order):
        raise HerroepingGeweigerd(gettext(NIET_GEVONDEN))
    return order  # type: ignore[no-any-return]


def _gekozen_regels(
    tenant: Tenant, order: Order, regels: Sequence[tuple[int, int]], hele_bestelling: bool
) -> list[tuple[int, int]]:
    """Toets de keuze tegen ``herroepbare_regels``; hele bestelling = alles wat kiesbaar is."""
    kiesbaar = {r["orderregel_id"]: r for r in herroepbare_regels(tenant, order)}
    if hele_bestelling:
        gekozen = [(rid, r["max"]) for rid, r in kiesbaar.items() if r["kiesbaar"]]
    else:
        gekozen = list(regels)
    if not gekozen:
        raise HerroepingGeweigerd(gettext("Kies minstens één product om te herroepen."))
    gezien: set[int] = set()
    for regel_id, aantal in gekozen:
        regel = kiesbaar.get(regel_id)
        if regel is None or aantal <= 0 or regel_id in gezien:
            raise HerroepingGeweigerd(
                gettext("Een gekozen product hoort niet bij deze bestelling.")
            )
        if not regel["kiesbaar"]:
            raise HerroepingGeweigerd(
                gettext("%(naam)s kun je niet herroepen.") % {"naam": regel["naam"]}
            )
        if aantal > regel["max"]:
            raise HerroepingGeweigerd(
                gettext("Je kunt van %(naam)s niet meer herroepen dan je hebt gekocht.")
                % {"naam": regel["naam"]}
            )
        gezien.add(regel_id)
    return gekozen


def leg_herroeping_vast(
    tenant: Tenant,
    order: Order,
    *,
    naam: str,
    email: str,
    regels: Sequence[tuple[int, int]],
    hele_bestelling: bool,
    toelichting: str = "",
    bron: str = HerroepingBron.HERROEPKNOP,
) -> Herroeping:
    """Leg een herroeping vast voor ``order`` binnen ``tenant`` en geef het record terug.

    Contract: lockt de order, toetst tenant, termijn en regels opnieuw (fail-closed,
    ``HerroepingGeweigerd`` met een zin voor de klant). ``ontvangen_op`` is de server-tijd.
    Na verzending met een actieve vervoerder-koppeling hangt er meteen een ``Retour``
    (status aangemeld) met dezelfde regels aan. Mails gaan ``on_commit``.
    """
    with transaction.atomic():
        gelockt = Order.objects.for_tenant(tenant).select_for_update().filter(pk=order.pk).first()
        if gelockt is None:
            raise HerroepingGeweigerd(gettext(NIET_GEVONDEN))
        return herroep_gelockte_order(
            tenant,
            gelockt,
            naam=naam,
            email=email,
            regels=regels,
            hele_bestelling=hele_bestelling,
            toelichting=toelichting,
            bron=bron,
        )


def herroep_gelockte_order(
    tenant: Tenant,
    order: Order,
    *,
    naam: str,
    email: str,
    regels: Sequence[tuple[int, int]],
    hele_bestelling: bool,
    toelichting: str,
    bron: str,
) -> Herroeping:
    """Kern van ``leg_herroeping_vast`` op een order die de aanroeper al gelockt heeft."""
    if not bedenktijd_open(order):
        raise HerroepingGeweigerd(weigerzin(order))
    gekozen = _gekozen_regels(tenant, order, regels, hele_bestelling)
    aangemeld = via_vervoerder_verstuurd(order)
    herroeping = Herroeping.objects.create(
        tenant=tenant,
        order=order,
        naam=naam.strip()[:200],
        email=email.strip(),
        ontvangen_op=timezone.now(),
        toelichting=toelichting.strip()[:1000],
        voor_verzending=not post_vertrokken(order, aangemeld=aangemeld),
        bron=bron,
    )
    _maak_regels(herroeping, order, gekozen)
    # "Hele bestelling" is wat de herroepingen samen echt dekken, niet het vinkje van de klant.
    herroeping.hele_bestelling = dekt_hele_bestelling(order)
    herroeping.save(update_fields=["hele_bestelling"])
    if not herroeping.voor_verzending and aangemeld:
        _hang_retour_aan(tenant, order, herroeping, gekozen)
    log_herroeping_ontvangen(tenant, order, herroeping, len(gekozen))
    transaction.on_commit(lambda: plan_herroeping_mails(tenant.pk, herroeping.pk))
    return herroeping


def post_vertrokken(order: Order, *, aangemeld: bool | None = None) -> bool:
    """Is het pakket de deur uit? De bron voor "vóór of na verzending" (besluit 8 okt).

    Aangemeld bij de vervoerder (label met extern id) of zelf als Verzonden gemeld: dan is
    het onderweg en loopt de herroeping via een retour. Nog niet aangemeld (ook als het al
    ingepakt is): de bestelling kan nog aangepast worden.
    """
    if order.status in VERZONDEN_STATUSSEN:
        return True
    return via_vervoerder_verstuurd(order) if aangemeld is None else aangemeld


def _maak_regels(herroeping: Herroeping, order: Order, gekozen: list[tuple[int, int]]) -> None:
    """Regels met naam, stukprijs en regeltotaal incl. btw als bewijs (blijft staan als de regel
    weg gaat)."""
    orderregels = {r.pk: r for r in order.lines.select_related("product")}
    HerroepingRegel.objects.bulk_create(
        HerroepingRegel(
            herroeping=herroeping,
            orderregel_id=regel_id,
            aantal=aantal,
            product_naam=_regelnaam(orderregels[regel_id]),
            besteld_aantal=orderregels[regel_id].quantity,
            stukprijs_incl=_stukprijs_incl(orderregels[regel_id]),
            regeltotaal_incl=orderregels[regel_id].line_total_incl_vat,
        )
        for regel_id, aantal in gekozen
    )


def _stukprijs_incl(regel: Any) -> Decimal:
    """Wat de klant per stuk betaalde, incl. btw, opties en tekst (regeltotaal / aantal).

    ``unit_price_incl`` is alleen de basisprijs (koude blik 4: optie "Gesneden" ontbrak).
    """
    if not regel.quantity:
        return Decimal("0.00")
    stuk: Decimal = (Decimal(regel.line_total_incl_vat) / regel.quantity).quantize(Decimal("0.01"))
    return stuk


def _regelnaam(regel: Any) -> str:
    product = regel.product
    if product is None:
        return str(regel.line_description or "product")
    return f"{product.name} ({product.variant_name})" if product.variant_name else product.name


def _hang_retour_aan(
    tenant: Tenant, order: Order, herroeping: Herroeping, gekozen: list[tuple[int, int]]
) -> None:
    from products.services.verzendproduct import ensure_verzendproduct

    herroeping.retour = maak_retour(tenant, order, gekozen, reden=herroeping.toelichting)
    herroeping.save(update_fields=["retour"])
    # Zodat de mail en de betaalknop meteen de labelprijs kennen (idempotent).
    ensure_verzendproduct(tenant, "retourlabel")


def log_herroeping_ontvangen(
    tenant: Tenant, order: Order, herroeping: Herroeping, aantal: int
) -> None:
    changes: dict[str, Any] = {
        "herroeping_id": herroeping.pk,
        "regels": aantal,
        "hele_bestelling": herroeping.hele_bestelling,
        "voor_verzending": herroeping.voor_verzending,
        "bron": herroeping.bron,
        "retour_id": herroeping.retour_id,
    }
    log_activity(
        tenant=tenant,
        actor=None,
        action="herroeping_ontvangen",
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or "",
        changes=changes,
    )


def plan_herroeping_mails(tenant_id: int, herroeping_id: int) -> None:
    """Zet de ontvangstbevestiging en het seintje aan de bakker klaar, direct (countdown 0).

    Klant: naar het adres van de bestelling (``order.customer.email``, hetzelfde als de
    orderbevestiging). Bakker: ``tenant.notification_email`` of de fallback, met
    respect voor de meldingsvoorkeur. Geen adres: geen mail, wel een logregel; de
    herroeping blijft altijd staan.
    """
    # audit: geen gebruikersactie - mail na een actie die zelf gelogd is
    herroeping = (
        Herroeping.objects.filter(pk=herroeping_id, tenant_id=tenant_id)
        .select_related("tenant", "order__customer")
        .first()
    )
    if herroeping is None:
        return
    _plan_mail(herroeping, "herroeping_ontvangen", herroeping.order.customer.email)
    _plan_bakker_mail(herroeping)


def _plan_mail(herroeping: Herroeping, mail_type: str, recipient: str) -> None:
    from notifications.email_queue.enqueue import enqueue

    if not recipient:
        logger.warning(
            "herroeping_mail_geen_email",
            extra={"herroeping_id": herroeping.pk, "mail_type": mail_type},
        )
        return
    try:
        enqueue(
            tenant_id=herroeping.tenant_id,
            mail_type=mail_type,
            recipient=recipient,
            context_ids={"order_id": herroeping.order_id, "herroeping_id": herroeping.pk},
            idempotency_key=f"{mail_type.replace('_', '-')}-{herroeping.pk}",
        )
    except Exception:
        # enqueue bewaarde de mail al in de dead-letter (met alert). De herroeping staat
        # vast; de klant mag geen fout zien en het niet nog eens proberen.
        logger.exception(
            "herroeping_mail_niet_ingepland",
            extra={"herroeping_id": herroeping.pk, "mail_type": mail_type},
        )


def _plan_bakker_mail(herroeping: Herroeping) -> None:
    """Seintje volgens de meldingsvoorkeur: bel (inbox), mail, of beide."""
    from django.conf import settings

    tenant = herroeping.tenant
    voorkeur = tenant.notification_preference
    if voorkeur in ("inbox", "both"):
        _meld_in_bel(herroeping)
    if voorkeur in ("email", "both"):
        adres = tenant.notification_email or settings.BAKERY_NOTIFICATION_EMAIL
        _plan_mail(herroeping, "herroeping_bakker", adres)


def _meld_in_bel(herroeping: Herroeping) -> None:
    """Melding in de bel. Faalt nooit naar de klant: de herroeping staat al vast."""
    try:
        _maak_bel(herroeping)
    except Exception:
        logger.exception("herroeping_bel_mislukt", extra={"herroeping_id": herroeping.pk})


def _maak_bel(herroeping: Herroeping) -> None:
    from django.conf import settings
    from django.urls import reverse

    from alerts.services import AlertService

    nummer = herroeping.order.order_number or str(herroeping.order_id)
    titel = (
        f"Herroeping vóór verzending: {nummer} niet versturen"
        if herroeping.voor_verzending
        else f"Herroeping ontvangen: {nummer}"
    )
    AlertService.create(
        tenant=herroeping.tenant,
        alert_type="herroeping",
        title=titel,
        message=f"{herroeping.naam} heeft op {ontvangen_tekst(herroeping)} herroepen.",
        # Backoffice-adressen, ook als dit binnen een webshop-verzoek draait (koude blik 4).
        link=reverse(
            "orders:detail",
            kwargs={"order_id": herroeping.order_id},
            urlconf=settings.ROOT_URLCONF,
        ),
        related_object_type="herroeping",
        related_object_id=herroeping.pk,
    )


SLEUTEL_SALT = "herroeping"
SLEUTEL_GELDIG_SECONDEN = 30 * 60
SLEUTEL_VERLOPEN = gettext_noop("Zoek je bestelling opnieuw op.")


def maak_sleutel(tenant: Tenant, order: Order, *, naam: str, email: str) -> str:
    """Kortlevende ondertekende sleutel van stap 1 (opzoeken) naar stap 2 (bevestigen).

    Draagt tenant, order en de ingevulde naam en e-mail, zodat stap 2 niets opnieuw vraagt
    en de client de bestelling niet kan wisselen. Geen sessie, geen login.
    """
    payload = {"t": tenant.pk, "o": order.pk, "n": naam.strip()[:200], "e": email.strip()}
    return signing.dumps(payload, salt=SLEUTEL_SALT)


def lees_sleutel(tenant: Tenant, sleutel: str) -> tuple[Order, str, str]:
    """Geef order, naam en e-mail achter de sleutel; fail-closed bij verlopen of andere bakker."""
    try:
        data = signing.loads(sleutel, salt=SLEUTEL_SALT, max_age=SLEUTEL_GELDIG_SECONDEN)
    except signing.BadSignature:
        raise HerroepingGeweigerd(gettext(SLEUTEL_VERLOPEN)) from None
    if not isinstance(data, dict) or data.get("t") != tenant.pk:
        raise HerroepingGeweigerd(gettext(SLEUTEL_VERLOPEN))
    order = Order.objects.for_tenant(tenant).filter(pk=data.get("o")).first()
    if order is None:
        raise HerroepingGeweigerd(gettext(SLEUTEL_VERLOPEN))
    return order, str(data.get("n", "")), str(data.get("e", ""))


#: Datum van het ontvangstmoment per taal; DE met komma en punt ("Donnerstag, 8. Oktober 2026").
_MOMENT_DATUM = {"de": "l, j. F Y"}


def ontvangen_tekst(herroeping: Herroeping) -> str:
    """Het juridische tijdstip voor mens en mail: "woensdag 8 oktober 2026 om 14:32".

    In de actieve taal (76T006): de klant op de herroeppagina, de mailtaal in de mail.
    """
    lokaal = timezone.localtime(herroeping.ontvangen_op)
    formaat = _MOMENT_DATUM.get((get_language() or "nl")[:2], "l j F Y")
    return gettext("%(datum)s om %(tijd)s") % {
        "datum": date_format(lokaal, formaat),
        "tijd": f"{lokaal:%H:%M}",
    }


HERROEPING_OPEN_ZIN = "Bij bestelling {nummer} is een herroeping binnengekomen. Verwerk die eerst."


def open_herroeping_annotatie(tenant: Tenant) -> Exists:
    """``Exists`` voor ``.annotate(herroeping_open=...)`` in lijsten: nul extra queries."""
    return Exists(
        Herroeping.objects.for_tenant(tenant).filter(
            order=OuterRef("pk"), voor_verzending=True, verwerkt_op__isnull=True
        )
    )


def open_herroeping_voor_verzending(order: Order) -> bool:
    """Staat er een herroeping van vóór verzending die de bakker nog niet verwerkte?

    Leest de annotatie ``herroeping_open`` als die er is (lijst), anders één query.
    """
    geannoteerd = getattr(order, "herroeping_open", None)
    if geannoteerd is not None:
        return bool(geannoteerd)
    if order.pk is None:
        return False
    return bool(
        Herroeping.objects.filter(
            tenant_id=order.tenant_id,
            order=order,
            voor_verzending=True,
            verwerkt_op__isnull=True,
        ).exists()
    )


def herroeping_weigerreden(order: Order) -> str | None:
    """De zin voor label en verzonden zolang een herroeping vóór verzending open staat."""
    if open_herroeping_voor_verzending(order):
        return HERROEPING_OPEN_ZIN.format(nummer=order.order_number or order.pk)
    return None
