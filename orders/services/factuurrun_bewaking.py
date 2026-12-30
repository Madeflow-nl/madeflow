"""Bewaking van de verzamelfactuur-run: een run die halverwege sterft, valt altijd op.

Aanleiding (21 dec 2026): de kernel schoot ``generate_invoices`` om 06:00 UTC af omdat de
cron-container vol liep (SIGKILL, geen traceback, geen eindregel). KRS-2026-0189 bleef
zonder pdf en zonder verzending staan en tien klanten werden niet gefactureerd, zonder
dat iemand het zag.

De toets is zonder eigen administratie: een afgemaakte run schuift ``next_invoice_date``
van elke klant op die aan de beurt was (ook zonder orders). Staat er na de run nog een
actieve klant met een factuurdatum van vandaag of eerder, dan is de run niet afgemaakt
(of struikelde die klant). Daarnaast: een factuur van vandaag zonder pdf en zonder
``sent_at`` is een factuur die de run maakte maar niet meer kon afmaken.

Twee aanroepers: ``meld_cron_afgebroken`` (de wrapper roept hem direct na een afgebroken
run aan) en ``controleer_factuurrun`` (vaste controle na de run, vangt ook een kill
waarbij de wrapper zelf niet meer aan de beurt kwam).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING

import sentry_sdk
from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from core.logging import get_logger

if TYPE_CHECKING:
    from core.models import Tenant

logger = get_logger(__name__)

ALERT_TYPE = "invoice_run_incomplete"
# Het uur (UTC) waarin generate_invoices draait; zie scripts/crontab.
RUN_UUR_UTC = 6


@dataclass
class Achterstand:
    tenant_slug: str
    klanten: list[str] = field(default_factory=list)
    facturen: list[str] = field(default_factory=list)

    @property
    def leeg(self) -> bool:
        return not self.klanten and not self.facturen


def achterstand(tenant: Tenant, vandaag: date) -> Achterstand:
    """Wat de run van ``vandaag`` voor deze tenant liet liggen."""
    from accounts.models import CustomerAccount
    from orders.models import Invoice

    klanten = CustomerAccount.objects.filter(
        tenant=tenant,
        is_active=True,
        invoice_frequency__in=["weekly", "biweekly", "monthly"],
        next_invoice_date__lte=vandaag,
    ).select_related("customer")
    # Alleen het uur van de run (06:00-07:00 UTC): een concept dat de bakker later op de dag
    # met de hand maakt, heeft ook nog geen pdf en is geen achterstand.
    begin = datetime.combine(vandaag, time(RUN_UUR_UTC), tzinfo=UTC)
    facturen = Invoice.objects.filter(
        tenant=tenant,
        created_at__gte=begin,
        created_at__lt=begin + timedelta(hours=1),
        sent_at__isnull=True,
        is_credit_note=False,
        via_dagomzet=False,
    ).filter(Q(pdf_file="") | Q(pdf_file__isnull=True))
    return Achterstand(
        tenant_slug=tenant.slug,
        klanten=[str(a.customer) for a in klanten],
        facturen=list(facturen.values_list("invoice_number", flat=True)),
    )


def _tekst(a: Achterstand, oorzaak: str) -> tuple[str, str]:
    delen = []
    if a.klanten:
        delen.append(f"{len(a.klanten)} klant(en) niet gefactureerd: {', '.join(a.klanten[:10])}")
    if a.facturen:
        delen.append(
            f"{len(a.facturen)} factuur/facturen gemaakt maar niet afgemaakt (geen pdf, niet "
            f"verstuurd): {', '.join(a.facturen)}"
        )
    titel = "Factuurrun niet afgemaakt"
    bericht = (
        f"{oorzaak} {'; '.join(delen)}. Controleer de facturen en verstuur ze handmatig, "
        "of laat de run opnieuw draaien."
    )
    return titel, bericht


def meld_achterstand(oorzaak: str, vandaag: date | None = None) -> list[Achterstand]:
    """Toets alle echte tenants; meld elke achterstand in de backoffice, Sentry en log.

    Eén melding per tenant per dag (geen herhaling als de controle later nog eens draait).
    """
    from alerts.models import Alert
    from alerts.services import AlertService
    from core.utils import get_non_demo_tenants

    vandaag = vandaag or timezone.localdate()
    gevonden: list[Achterstand] = []
    for tenant in get_non_demo_tenants():
        a = achterstand(tenant, vandaag)
        if a.leeg:
            continue
        gevonden.append(a)
        titel, bericht = _tekst(a, oorzaak)
        logger.error(
            "factuurrun_niet_afgemaakt",
            tenant=a.tenant_slug,
            klanten=len(a.klanten),
            facturen=a.facturen,
            oorzaak=oorzaak,
        )
        al_gemeld = Alert.objects.filter(
            tenant=tenant, alert_type=ALERT_TYPE, created_at__date=vandaag
        ).exists()
        if not al_gemeld:
            AlertService.create(
                tenant=tenant,
                alert_type=ALERT_TYPE,
                title=titel,
                message=bericht,
                link="/orders/facturen/",
            )
    if gevonden:
        sentry_sdk.capture_message(
            "Factuurrun niet afgemaakt: "
            + ", ".join(f"{a.tenant_slug} ({len(a.klanten)}/{len(a.facturen)})" for a in gevonden),
            level="error",
        )
        stuur_platformmail(
            "[MadeFlow] Factuurrun niet afgemaakt",
            [_tekst(a, oorzaak)[1] for a in gevonden],
        )
    return gevonden


def stuur_platformmail(onderwerp: str, regels: list[str]) -> None:
    """Best effort naar PLATFORM_DIGEST_EMAIL; een stuk mailpad laat de melding niet vallen."""
    from notifications.services import send_email

    ontvanger = getattr(settings, "PLATFORM_DIGEST_EMAIL", "") or ""
    if not ontvanger:
        logger.error("platform_ontvanger_ontbreekt", email_type="platform_cron_alert")
        return
    try:
        send_email(
            template_name="emails/cron_alert.html",
            context={"subject": onderwerp, "regels": regels},
            recipient_email=ontvanger,
            email_type="platform_cron_alert",
        )
    except Exception:
        logger.exception("cron_alert_mail_mislukt")
