"""Registratie en bewaking van ophaalrondes van de pakbon-print-agent.

Elke geslaagde call op het dag-endpoint wordt hier vastgelegd, ook een lege
dag. De bewaking (``check_pakbon_print_runs``) leest deze rijen en mailt de
bakker een keer per dag als een tenant met actieve agent geen ronde had.
"""

from __future__ import annotations

from datetime import date, datetime, time
from typing import TYPE_CHECKING, Literal

from django.conf import settings
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone
from django.utils.formats import date_format

from core.logging import get_logger
from core.models import Tenant
from core.services.activity_log import log_activity
from orders.models import PakbonPrintAgent, PakbonPrintAlarm, PakbonPrintRun

if TYPE_CHECKING:
    from django.db.models import QuerySet

logger = get_logger(__name__)

MeldUitkomst = Literal["gemeld", "al_gemeld", "geen_ontvanger", "mail_mislukt"]


@transaction.atomic
def registreer_print_run(
    *,
    tenant: Tenant | None,
    agent: PakbonPrintAgent,
    datum: date,
    aantal: int,
) -> PakbonPrintRun:
    """Leg een ophaalronde vast en schrijf een ActivityLog-regel.

    Contract: fail-closed met ``ValueError`` als ``tenant`` ontbreekt, als
    ``agent`` bij een andere tenant hoort, of als ``aantal`` negatief is.
    Meerdere runs per dag zijn toegestaan (retry van de agent): elke call is
    een eigen rij. De log heeft ``actor=None`` (machine) en bevat alleen datum
    en aantal, nooit klantdata.
    """
    if tenant is None:
        raise ValueError("Een ophaalronde vereist een tenant.")
    if agent.tenant_id != tenant.pk:
        raise ValueError("De print-agent hoort niet bij deze tenant.")
    if aantal < 0:
        raise ValueError("Het aantal pakbonnen kan niet negatief zijn.")

    run = PakbonPrintRun.objects.create(
        tenant=tenant,
        agent=agent,
        datum=datum,
        aantal_pakbonnen=aantal,
    )
    log_activity(
        tenant=tenant,
        actor=None,
        action="pakbon_print_opgehaald",
        target_type="pakbon_print_run",
        target_id=run.pk,
        target_label=f"Pakbonnen van {datum.isoformat()}",
        changes={"datum": datum.isoformat(), "aantal": aantal},
    )
    return run


def tenants_met_actieve_agent() -> QuerySet[Tenant]:
    """Alle tenants met de koppeling aan en minstens een niet-ingetrokken print-agent, op id.

    Contract: platformbreed (cron); bewust ongescoopt op tenant-niveau omdat
    de bewaking over alle tenants loopt. Een bakkerij die ``pakbon_print_enabled``
    uitzet, valt uit de bewaking en krijgt geen mail over een gemiste ronde. Leest alleen.
    """
    actieve_agent = PakbonPrintAgent.objects.filter(  # tenant-unscoped
        tenant=OuterRef("pk"), revoked_at__isnull=True
    )
    tenants: QuerySet[Tenant] = (
        Tenant.objects.filter(pakbon_print_enabled=True)
        .filter(Exists(actieve_agent))
        .order_by("id")
    )
    return tenants


def heeft_run_voor_dag(tenant: Tenant | None, datum: date) -> bool:
    """True als ``tenant`` op ``datum`` minstens een ophaalronde heeft gehad.

    Contract: fail-closed, ``tenant=None`` geeft ``False`` zonder query. Een
    run met aantal 0 telt mee: de agent was er. Een run telt alleen als hij op
    of na de dag zelf is opgehaald: een handmatige run met ``--datum morgen``
    (bewijs bij token-rotatie) mag de bewaking van morgen niet blind maken
    (koude blik 18 sep 2026).
    """
    if tenant is None:
        return False
    begin_van_de_dag = timezone.make_aware(datetime.combine(datum, time.min))
    return bool(
        PakbonPrintRun.objects.for_tenant(tenant)
        .filter(datum=datum, opgehaald_op__gte=begin_van_de_dag)
        .exists()
    )


def meld_gemiste_ophaalronde(*, tenant: Tenant, datum: date) -> MeldUitkomst:
    """Mail de bakker een keer per dag dat de pakbonnen niet zijn opgehaald.

    Contract: dedupe via ``PakbonPrintAlarm.get_or_create`` (race-veilig);
    ``al_gemeld`` zonder mail bij een bestaande marker. Ontvanger is
    ``tenant.notification_email``, anders ``settings.BAKERY_NOTIFICATION_EMAIL``;
    ontbreken beide, dan ``geen_ontvanger`` en de marker gaat weer weg. Faalt de
    mail, dan gaat de marker weg (``mail_mislukt``) zodat een volgende run
    opnieuw probeert. Bij ``gemeld`` een ActivityLog-regel met ``actor=None``.
    """
    marker, created = PakbonPrintAlarm.objects.get_or_create(tenant=tenant, datum=datum)
    if not created:
        return "al_gemeld"

    ontvanger = tenant.notification_email or settings.BAKERY_NOTIFICATION_EMAIL
    if not ontvanger:
        marker.delete()
        logger.warning("pakbon_print_gemist_geen_ontvanger", extra={"tenant_id": tenant.pk})
        return "geen_ontvanger"

    try:
        verzonden = _mail_gemiste_ophaalronde(tenant=tenant, datum=datum, ontvanger=ontvanger)
    except Exception:
        # Template-, brand- of providerfout (send_email raist die vóór zijn eigen
        # try-blok): marker weg, zodat de volgende run opnieuw mailt en de
        # overige tenants in de loop gewoon aan de beurt komen.
        marker.delete()
        logger.exception("pakbon_print_gemist_mail_exception", extra={"tenant_id": tenant.pk})
        return "mail_mislukt"
    if not verzonden:
        marker.delete()
        logger.warning("pakbon_print_gemist_mail_mislukt", extra={"tenant_id": tenant.pk})
        return "mail_mislukt"

    log_activity(
        tenant=tenant,
        actor=None,
        action="pakbon_print_gemist_gemeld",
        target_type="pakbon_print_alarm",
        target_id=marker.pk,
        target_label=f"Pakbonnen van {datum.isoformat()}",
        changes={"datum": datum.isoformat()},
    )
    return "gemeld"


def _mail_gemiste_ophaalronde(*, tenant: Tenant, datum: date, ontvanger: str) -> bool:
    """Render en verstuur de gemist-mail; ``True`` als de provider hem aannam."""
    from branding.models import BrandKit
    from notifications.context._brand import _build_brand_context
    from notifications.services import send_email

    datum_label = date_format(datum, "l j F Y")
    context = _build_brand_context(tenant, BrandKit.load(tenant))
    context.update(
        {
            "datum": datum,
            "datum_label": datum_label,
            "cta_url": (
                f"{tenant.get_backoffice_url()}/orders/"
                f"?from={datum.isoformat()}&to={datum.isoformat()}"
            ),
            "cta_text": "Bekijk de bestellingen van deze dag",
        }
    )
    return bool(
        send_email(
            template_name="emails/pakbon_print_gemist.html",
            context=context,
            recipient_email=ontvanger,
            subject=f"Pakbonnen van {datum_label} niet opgehaald door de printer",
            tenant=tenant,
            email_type="pakbon_print_gemist",
        )
    )
