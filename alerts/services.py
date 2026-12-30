from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db.models import QuerySet
from django.utils import translation

from alerts.models import Alert
from core.models import Tenant

#: Waarschuwen zodra er minder dan dit bedrag aan Lightning-ontvangstruimte over
#: is. Ruim genoeg om nog een handvol bestellingen aan te nemen voordat het
#: kanaal vol zit; lager wordt een loos alarm, hoger gaat zeuren.
BITCOIN_INBOUND_THRESHOLD_EUR = Decimal("250")

if TYPE_CHECKING:
    from orders.models import Order


def _status_nl(order: Order) -> str:
    """Het statuswoord voor een opgeslagen melding: altijd Nederlands, ook bij een Frans verzoek."""
    with translation.override("nl"):
        return str(order.get_status_display())


# Systeem-gestuurde alerts: hun lifecycle (aanmaken EN sluiten) hoort bij een
# create_or_update_*-service die op een live teller/toestand draait. Ze sluiten
# alleen via de count==0-tak van die service, nooit via een gebruiker-dismiss:
# wegklikken zou de melding verbergen terwijl de onderliggende toestand (mail in
# dead-letter, factuur buiten de queue, mislukte sync) nog onopgelost is. Het
# directe-verzendpad-alarm (HTTP 401/403/5xx, commit abaec753) hangt hieraan, dus
# fail-closed: deze types zijn niet dismissbaar. Eenmalige alerts (email_failed,
# bounces, recept-sync) staan hier bewust NIET in en blijven gewoon wegklikbaar.
SYSTEM_MANAGED_ALERT_TYPES = frozenset(
    {
        "mail_dead_letter",
        # Sluit vanzelf zodra de pin een uitkomst heeft of de eigenaar hem afhandelt.
        "pin_unconfirmed",
        "accounting_sync_failed",
        "accounting_payment_failed",
        "daily_revenue_sync_failed",
        "daily_revenue_correction_pending",
        "cod_pickup_overdue",
        "billable_stranded",
        "accounting_connection_broken",
        "accounting_home_missing",
        "accounting_home_check_failed",
        "accounting_drift_detected",
        "invoice_paid_at_mollie",
        "payout_mismatch",
        "bitcoin_node_down",
        "biocertificaat_verloopt",
        # Teruglezen uit het boekhoudpakket (koude blik 26 nov 2026): wegklikken zette de bel
        # (en bij te verwerken en inrichting ook de mail) de volgende nacht opnieuw aan. Ze
        # sluiten als Exact weer gelijk is, de bakker "klopt zo" zegt of het verwerkt is.
        "accounting_readback_gone",
        "accounting_readback_changed",
        "accounting_unprocessed",
        "accounting_setup_incomplete",
    }
)


class AlertService:
    """Stateless service for creating and querying alerts."""

    @staticmethod
    def is_dismissible(alert_type: str) -> bool:
        """Mag een gebruiker deze alert met een klik als gelezen markeren?

        False voor systeem-gestuurde types: die sluiten alleen wanneer hun
        create_or_update_*-service de toestand op 0 ziet. Zie
        ``SYSTEM_MANAGED_ALERT_TYPES``.
        """
        return alert_type not in SYSTEM_MANAGED_ALERT_TYPES

    @staticmethod
    def create(
        tenant: Tenant,
        alert_type: str,
        title: str,
        message: str,
        link: str = "",
        related_object_type: str = "",
        related_object_id: int | None = None,
        event_code: str = "",
        event_params: dict[str, str | int] | None = None,
    ) -> Alert:
        """Sla een melding op; title/message blijven altijd de NL-tekst.

        Met `event_code` is de melding later per werktaal te renderen (COMMIT_86). Code en
        parameters worden fail-closed gecontroleerd tegen `alerts.language.ALERT_EVENTS`.
        """
        params: dict[str, str | int] = {}
        if event_code:
            from alerts.language import validate_event

            params = validate_event(event_code, event_params or {})
        return Alert.objects.create(
            tenant=tenant,
            alert_type=alert_type,
            title=title,
            message=message,
            link=link,
            related_object_type=related_object_type,
            related_object_id=related_object_id,
            event_code=event_code,
            event_params=params,
        )

    @staticmethod
    def mark_read(alert_id: int, tenant: Tenant) -> None:
        # Systeem-gestuurde types overslaan (fail-closed): ook een directe
        # API-call mag een onopgeloste actie-melding niet wegdrukken.
        Alert.objects.filter(id=alert_id, tenant=tenant).exclude(
            alert_type__in=SYSTEM_MANAGED_ALERT_TYPES
        ).update(is_read=True)

    @staticmethod
    def mark_all_read(tenant: Tenant) -> int:
        return (
            Alert.objects.filter(tenant=tenant, is_read=False)
            .exclude(alert_type__in=SYSTEM_MANAGED_ALERT_TYPES)
            .update(is_read=True)
        )

    @staticmethod
    def mark_related_read(tenant: Tenant, related_object_type: str, related_object_id: int) -> int:
        return Alert.objects.filter(
            tenant=tenant,
            related_object_type=related_object_type,
            related_object_id=related_object_id,
            is_read=False,
        ).update(is_read=True)

    @staticmethod
    def unread_count(tenant: Tenant) -> int:
        return Alert.objects.filter(tenant=tenant, is_read=False).count()

    @staticmethod
    def unread_list(tenant: Tenant, limit: int = 20) -> QuerySet[Alert]:
        # -id tiebreaker: deterministische volgorde bij gelijke created_at (auto_now_add).
        return Alert.objects.filter(tenant=tenant, is_read=False).order_by("-created_at", "-id")[
            :limit
        ]

    @staticmethod
    def create_or_update_sync_alert(tenant: Tenant) -> None:
        """Create or dismiss accounting sync failed alert based on current state.

        Telt zowel `failed` als `failed_permanent`: een definitief mislukte sync
        (na 5 pogingen) herstelt niet vanzelf en moet zichtbaar blijven, net als
        bij de betaal-variant.
        """
        from orders.models import FAILED_SYNC_STATUSES, Invoice

        failed_count = Invoice.objects.filter(
            tenant=tenant, accounting_sync_status__in=FAILED_SYNC_STATUSES
        ).count()

        existing = Alert.objects.filter(
            tenant=tenant, alert_type="accounting_sync_failed", is_read=False
        ).first()

        if failed_count > 0:
            title = f"{failed_count} {'facturen' if failed_count != 1 else 'factuur'} niet gesyncet met boekhouding"
            message = f"{failed_count} facturen wachten op sync naar boekhoudpakket."
            # Link naar de gefilterde lijst (alle gefaalde), gelijk aan de doorklik
            # vanuit de instellingen-tab, zodat beide ingangen op dezelfde lijst landen.
            link = "/orders/facturen/?accounting_sync_status=failed"
            if existing:
                existing.title = title
                existing.message = message
                existing.link = link
                existing.save(update_fields=["title", "message", "link"])
            else:
                Alert.objects.create(
                    tenant=tenant,
                    alert_type="accounting_sync_failed",
                    title=title,
                    message=message,
                    link=link,
                )
        elif existing:
            existing.is_read = True
            existing.save(update_fields=["is_read"])

    @staticmethod
    def create_or_update_payment_alert(tenant: Tenant) -> None:
        """Create or dismiss accounting payment-registratie failed alert.

        Telt zowel `failed` als `failed_permanent`: een definitief mislukte betaling
        herstelt niet vanzelf en moet juist zichtbaar blijven voor de bakker.
        """
        from orders.models import Invoice

        failed_count = Invoice.objects.filter(
            tenant=tenant, accounting_payment_status__in=["failed", "failed_permanent"]
        ).count()

        existing = Alert.objects.filter(
            tenant=tenant, alert_type="accounting_payment_failed", is_read=False
        ).first()

        if failed_count > 0:
            title = (
                f"{failed_count} {'betalingen' if failed_count != 1 else 'betaling'} "
                "niet geboekt in de boekhouding"
            )
            message = f"{failed_count} betaalde facturen zijn nog niet als betaald geboekt."
            if existing:
                existing.title = title
                existing.message = message
                existing.save(update_fields=["title", "message"])
            else:
                Alert.objects.create(
                    tenant=tenant,
                    alert_type="accounting_payment_failed",
                    title=title,
                    message=message,
                    link="/orders/facturen/",
                )
        elif existing:
            existing.is_read = True
            existing.save(update_fields=["is_read"])

    @staticmethod
    def create_or_update_daily_revenue_sync_alert(tenant: Tenant) -> None:
        """Create or dismiss de melding bij gefaalde dagomzet-syncs.

        Telt zowel `failed` als `failed_permanent` (FAILED_SYNC_STATUSES): een
        definitief mislukte dagomzet-boeking herstelt niet vanzelf en moet
        zichtbaar blijven, net als bij de factuur- en betaal-variant.
        """
        from orders.models import FAILED_SYNC_STATUSES, DailyRevenue

        failed_count = DailyRevenue.objects.filter(
            tenant=tenant, accounting_sync_status__in=FAILED_SYNC_STATUSES
        ).count()
        # Betalingen op een al geboekte externe dagomzet-factuur (eigen spoor, ADR-0014).
        payment_failed_count = DailyRevenue.objects.filter(
            tenant=tenant, accounting_payment_status__in=FAILED_SYNC_STATUSES
        ).count()

        existing = Alert.objects.filter(
            tenant=tenant, alert_type="daily_revenue_sync_failed", is_read=False
        ).first()

        if failed_count > 0 or payment_failed_count > 0:
            title = "Dagomzet-sync mislukt"
            if failed_count and payment_failed_count:
                message = (
                    f"{failed_count} dagomzet-boekingen niet gesynct en {payment_failed_count} "
                    "dagomzet-betalingen niet geregistreerd in de boekhouding"
                )
            elif payment_failed_count:
                message = f"{payment_failed_count} dagomzet-betalingen niet geregistreerd in de boekhouding"
            else:
                message = f"{failed_count} dagomzet-boekingen niet gesynct met boekhouding"
            if existing:
                existing.title = title
                existing.message = message
                existing.save(update_fields=["title", "message"])
            else:
                Alert.objects.create(
                    tenant=tenant,
                    alert_type="daily_revenue_sync_failed",
                    title=title,
                    message=message,
                    link="/orders/rapportage/",
                )
        elif existing:
            existing.is_read = True
            existing.save(update_fields=["is_read"])

    @staticmethod
    def create_or_update_daily_revenue_correction_alert(tenant: Tenant) -> None:
        """Create or dismiss de melding bij dagomzet-correcties die op sync wachten."""
        from orders.models import DailyRevenue

        pending_corrections = DailyRevenue.objects.filter(
            tenant=tenant, is_correction=True, accounting_sync_status="pending"
        ).count()

        existing = Alert.objects.filter(
            tenant=tenant, alert_type="daily_revenue_correction_pending", is_read=False
        ).first()

        if pending_corrections > 0:
            title = "Correctie-boekingen wachten op sync"
            message = f"{pending_corrections} correcties moeten nog naar boekhouding"
            if existing:
                existing.title = title
                existing.message = message
                existing.save(update_fields=["title", "message"])
            else:
                Alert.objects.create(
                    tenant=tenant,
                    alert_type="daily_revenue_correction_pending",
                    title=title,
                    message=message,
                    link="/orders/rapportage/",
                )
        elif existing:
            existing.is_read = True
            existing.save(update_fields=["is_read"])

    @staticmethod
    def create_or_update_pickup_overdue_alert(tenant: Tenant) -> None:
        """Create or dismiss de voltooi-herinnering-alert (de bel).

        Telt bestellingen die op "klaar voor afhaal" of "klaar voor verzending" staan
        terwijl hun dag voorbij is: contante omzet en de factuur op rekening komen pas
        bij afgerond.
        Gevoed door dezelfde gedeelde count-service als de bestellijst-balk en de
        sidebar-teller (geen drift).
        """
        from orders.services.pickup_reminder import count_for_tenant

        overdue_count = count_for_tenant(tenant)

        existing = Alert.objects.filter(
            tenant=tenant, alert_type="cod_pickup_overdue", is_read=False
        ).first()

        if overdue_count > 0:
            noun = "bestelling" if overdue_count == 1 else "bestellingen"
            verb = "staat" if overdue_count == 1 else "staan"
            title = f"{overdue_count} {noun} {verb} nog op klaar"
            message = (
                "De afhaal- of verzenddag is voorbij. Rond ze af: pas dan komt de omzet "
                "in de boeken en gaat een bestelling op rekening mee op de factuur."
            )
            link = "/orders/?filter=cod_ready_overdue"
            if existing:
                existing.title = title
                existing.message = message
                existing.link = link
                existing.save(update_fields=["title", "message", "link"])
            else:
                Alert.objects.create(
                    tenant=tenant,
                    alert_type="cod_pickup_overdue",
                    title=title,
                    message=message,
                    link=link,
                )
        elif existing:
            existing.is_read = True
            existing.save(update_fields=["is_read"])

    @staticmethod
    def create_or_update_billable_stranded_alert(tenant: Tenant, *, count: int) -> None:
        """Create of dismiss de 'factureerbare orders buiten de facturatie'-alert (de bel).

        Telt voltooide op-rekening-orders die wel factureerbaar zijn (``billable()``) maar
        buiten de automatische run blijven hangen: geen actief facturatie-account of te lang
        onverfactureerd. Gevoed door ``invoice_reconciliation`` (single source = billable()).
        Idempotent: één alert per tenant, bijgewerkt of opgeruimd per run.
        """
        existing = Alert.objects.filter(
            tenant=tenant, alert_type="billable_stranded", is_read=False
        ).first()

        if count > 0:
            noun = "order" if count == 1 else "orders"
            verb = "wacht" if count == 1 else "wachten"
            title = f"{count} factureerbare {noun} buiten de facturatie"
            message = (
                f"{count} voltooide op-rekening-{noun} {verb} op een factuur maar "
                "vallen buiten de automatische run (geen actief facturatie-account of "
                "te lang blijven hangen). Controleer en factureer handmatig."
            )
            link = "/orders/facturen/"
            if existing:
                existing.title = title
                existing.message = message
                existing.link = link
                existing.save(update_fields=["title", "message", "link"])
            else:
                Alert.objects.create(
                    tenant=tenant,
                    alert_type="billable_stranded",
                    title=title,
                    message=message,
                    link=link,
                )
        elif existing:
            existing.is_read = True
            existing.save(update_fields=["is_read"])

    @staticmethod
    def create_or_update_accounting_drift_alert(
        tenant: Tenant, *, problem_count: int, message: str, unchecked_count: int = 0
    ) -> None:
        """Create or dismiss de melding bij afwijkende boekhoud-boekingen (drift).

        Gevoed door de nachtelijke ``check_accounting_drift``-run (de enige
        schrijver): ``problem_count`` = alle problemen, waarvan ``unchecked_count``
        eindtoetsen die niet konden draaien; ``message`` in bakker-taal. De titel
        noemt beide apart, zodat een gemiste controle niet als afwijking leest.
        Dedup op ``(tenant, type, is_read=False)``: blijvende drift werkt de open
        alert bij (geen stapel nieuwe), opgeloste drift sluit hem.
        """
        existing = Alert.objects.filter(
            tenant=tenant, alert_type="accounting_drift_detected", is_read=False
        ).first()

        if problem_count > 0:
            title = _accounting_drift_title(problem_count - unchecked_count, unchecked_count)
            if existing:
                existing.title = title
                existing.message = message
                existing.save(update_fields=["title", "message"])
            else:
                Alert.objects.create(
                    tenant=tenant,
                    alert_type="accounting_drift_detected",
                    title=title,
                    message=message,
                    link="/orders/rapportage/boekhouding-controle/",
                )
        elif existing:
            existing.is_read = True
            existing.save(update_fields=["is_read"])

    @staticmethod
    def create_or_update_payout_mismatch_alert(
        tenant: Tenant, *, count: int, total: Decimal, escalated: bool = False
    ) -> None:
        """Create or dismiss de melding bij payouts met een onverklaard verschil.

        Gevoed door de nachtelijke payout-classificatie (de enige schrijver): één
        open alert per tenant, ``count`` uitbetalingen en ``total`` euro onverklaard.
        ``escalated`` (2 op rij óf >25 euro/jaar) markeert een patroon zodat de
        operator-digest het uitlicht. Dedup op ``(tenant, type, is_read=False)``;
        sluit bij 0 onverklaard. Blijft staan tot een her-run aantoonbaar sluit.
        """
        existing = Alert.objects.filter(
            tenant=tenant, alert_type="payout_mismatch", is_read=False
        ).first()

        if count > 0:
            noun = "uitbetaling" if count == 1 else "uitbetalingen"
            verb = "sluit" if count == 1 else "sluiten"
            euro = f"{total:.2f}".replace(".", ",")
            prefix = "Patroon: " if escalated else ""
            title = f"{prefix}{count} {noun} met onverklaard verschil"
            escalatie = " Dit loopt op - graag bekijken." if escalated else ""
            message = (
                f"{count} Mollie-{noun} {verb} niet (samen EUR {euro} onverklaard)."
                f"{escalatie} Zie Uitbetalingen."
            )
            if existing:
                existing.title = title
                existing.message = message
                existing.save(update_fields=["title", "message"])
            else:
                Alert.objects.create(
                    tenant=tenant,
                    alert_type="payout_mismatch",
                    title=title,
                    message=message,
                    link="/orders/rapportage/uitbetalingen/",
                )
        elif existing:
            existing.is_read = True
            existing.save(update_fields=["is_read"])

    @staticmethod
    def create_or_update_bitcoin_node_alert(tenant: Tenant, *, node_ok: bool) -> None:
        """Create or dismiss de melding bij een onbereikbare bitcoin-node.

        Gevoed door de ``reconcile_btcpay_invoices``-cron (de enige schrijver,
        elke 30 min). De checkout verbergt bitcoin al fail-closed bij een zieke
        node; deze alert maakt die stille degradatie zichtbaar voor de bakker.
        Dedup op ``(tenant, type, is_read=False)``; sluit vanzelf zodra de node
        weer gezond is. Systeem-gestuurd (niet wegklikbaar): wegklikken zou de
        uitval verbergen terwijl klanten niet met bitcoin kunnen afrekenen.
        """
        existing = Alert.objects.filter(
            tenant=tenant, alert_type="bitcoin_node_down", is_read=False
        ).first()

        if not node_ok:
            title = "Bitcoin-betalingen staan uit"
            message = (
                "De bitcoin-node is niet bereikbaar; klanten kunnen nu niet met "
                "bitcoin afrekenen. De optie verschijnt vanzelf weer in de "
                "webshop zodra de node terug is."
            )
            link = "/settings/betalingen/"
            if existing:
                existing.title = title
                existing.message = message
                existing.link = link
                existing.save(update_fields=["title", "message", "link"])
            else:
                Alert.objects.create(
                    tenant=tenant,
                    alert_type="bitcoin_node_down",
                    title=title,
                    message=message,
                    link=link,
                )
        elif existing:
            existing.is_read = True
            existing.save(update_fields=["is_read"])

    @staticmethod
    def create_or_update_bitcoin_inbound_alert(
        tenant: Tenant, *, remaining_eur: Decimal | None
    ) -> None:
        """Create or dismiss de melding dat de Lightning-ontvangstruimte opraakt.

        Gevoed door de ``reconcile_btcpay_invoices``-cron (de enige schrijver, elke
        30 min). Een Lightning-kanaal kan maar zoveel ontvangen; zit het vol, dan
        valt de bitcoin-knop stil met een klant aan de toonbank. Deze melding komt
        vóór dat moment, zodat de bakker een deel kan doorbetalen en er weer ruimte
        is.

        ``remaining_eur`` is de resterende ruimte in euro, of ``None`` als er geen
        meting is (geen node-sleutel, geen rechten, node onbereikbaar). Zonder
        meting gebeurt er niets: geen melding, en een bestaande melding blijft
        staan tot er wél weer gemeten kan worden. Anders zou een node-storing de
        waarschuwing stilletjes opruimen.

        Dedup op ``(tenant, type, is_read=False)``; sluit vanzelf zodra er weer
        ruimte is. Systeem-gestuurd (niet wegklikbaar): wegklikken zou het
        stilvallen verbergen.
        """
        if remaining_eur is None:
            return

        existing = Alert.objects.filter(
            tenant=tenant, alert_type="bitcoin_inbound_low", is_read=False
        ).first()

        if remaining_eur < BITCOIN_INBOUND_THRESHOLD_EUR:
            title = "Bitcoin-ruimte raakt op"
            message = (
                f"Er kan nog ongeveer EUR {remaining_eur:.0f} aan bitcoin-betalingen "
                "binnenkomen. Daarna werkt de bitcoin-knop niet meer tot je een deel "
                "doorbetaalt naar je eigen wallet of on-chain."
            )
            link = "/settings/betalingen/"
            if existing:
                existing.title = title
                existing.message = message
                existing.link = link
                existing.save(update_fields=["title", "message", "link"])
            else:
                Alert.objects.create(
                    tenant=tenant,
                    alert_type="bitcoin_inbound_low",
                    title=title,
                    message=message,
                    link=link,
                )
        elif existing:
            existing.is_read = True
            existing.save(update_fields=["is_read"])

    @staticmethod
    def create_or_update_mail_dead_letter_alert(tenant: Tenant, *, count: int) -> None:
        """Create or dismiss de melding bij mails die niet verstuurd zijn (dead-letter).

        Gevoed door het terminale-fout-vangnet van de mail-task (de enige schrijver):
        ``count`` = aantal onopgeloste dead-letter-mails van de tenant. Dedup op
        ``(tenant, type, is_read=False)``: een nieuwe gefaalde mail werkt de open
        alert bij (geen stapel), 0 onopgelost sluit hem. Stil alarm (keuze 3a):
        in-app, geen directe push.
        """
        existing = Alert.objects.filter(
            tenant=tenant, alert_type="mail_dead_letter", is_read=False
        ).first()

        if count > 0:
            noun = "mail" if count == 1 else "mails"
            is_zijn = "is" if count == 1 else "zijn"
            wachten = "wacht" if count == 1 else "wachten"
            title = f"{count} {noun} niet verstuurd"
            message = (
                f"{count} uitgaande {noun} {is_zijn} niet bij de klant aangekomen "
                f"en {wachten} op opnieuw versturen."
            )
            # Klik door naar het cross-klant overzicht (COMMIT_5b).
            link = "/notifications/niet-verzonden/"
            if existing:
                existing.title = title
                existing.message = message
                existing.link = link
                existing.save(update_fields=["title", "message", "link"])
            else:
                Alert.objects.create(
                    tenant=tenant,
                    alert_type="mail_dead_letter",
                    title=title,
                    message=message,
                    link=link,
                )
        elif existing:
            existing.is_read = True
            existing.save(update_fields=["is_read"])

    @staticmethod
    def create_payment_without_activation_alert(order: Order, *, amount: Decimal) -> None:
        """Meld dat er geld binnenkwam op een bestelling die niet geactiveerd kon worden.

        Ontstaat als de betaal-webhook de order niet naar ``processing`` mag zetten,
        bijvoorbeeld omdat hij al geannuleerd is. Zonder deze melding blijft dat
        stil in de logs staan en staat er betaald geld zonder bestelling tegenover
        (prod-aanleiding: een betaalde order die al geannuleerd was). De bakker beslist wat er moet gebeuren -
        alsnog leveren of terugbetalen - dus deze alert is wegklikbaar en heeft geen
        automatische sluiter. Eén open alert per order (dedup), zodat een herhaalde
        webhook geen stapel maakt.
        """
        bedrag = f"{amount:.2f}".replace(".", ",")
        existing = Alert.objects.filter(
            tenant=order.tenant,
            alert_type="payment_without_order_activation",
            related_object_type="order",
            related_object_id=order.pk,
            is_read=False,
        ).first()
        if existing:
            return

        Alert.objects.create(
            tenant=order.tenant,
            alert_type="payment_without_order_activation",
            title=f"Betaling ontvangen zonder actieve bestelling ({order.order_number})",
            message=(
                f"Er is EUR {bedrag} betaald voor bestelling {order.order_number}, maar die "
                f"kon niet in behandeling worden genomen (status: {_status_nl(order)}). "
                "Controleer of de klant de bestelling alsnog krijgt of zijn geld terug."
            ),
            link=f"/orders/{order.pk}/",
            related_object_type="order",
            related_object_id=order.pk,
        )

    @staticmethod
    def create_double_payment_alert(order: Order, *, amount: Decimal) -> None:
        """Meld dat een bestelling dubbel betaald is: terugbetalen.

        Ontstaat als de klant een betaallink betaalt terwijl de bestelling al op een
        andere manier betaald was (bv. eerst aan de balie). De tweede betaling is niet
        geboekt; de bakker stort hem terug. Eén open alert per order (dedup).
        """
        bedrag = f"{amount:.2f}".replace(".", ",")
        if Alert.objects.filter(
            tenant=order.tenant,
            alert_type="payment_double_paid",
            related_object_type="order",
            related_object_id=order.pk,
            is_read=False,
        ).exists():
            return
        Alert.objects.create(
            tenant=order.tenant,
            alert_type="payment_double_paid",
            title=f"Dubbel betaald: terugbetalen ({order.order_number})",
            message=(
                f"Bestelling {order.order_number} was al betaald, en de klant heeft daarna ook "
                f"de betaallink betaald (EUR {bedrag}). Die tweede betaling is niet geboekt. "
                f"Stort EUR {bedrag} terug aan de klant."
            ),
            link=f"/orders/{order.pk}/",
            related_object_type="order",
            related_object_id=order.pk,
        )

    @staticmethod
    def create_modification_not_applied_alert(order: Order, *, amount: Decimal) -> None:
        """Meld een betaalde bijbetaling waarvan de wijziging niet meer doorgevoerd kon worden.

        Ontstaat als de klant een wijziging betaalt terwijl de bestelling intussen is
        afgehaald, geannuleerd of de dag vol zat. De wijziging is teruggedraaid, het
        geld staat er wel. De bakker beslist: de extra's alsnog leveren of het verschil
        terugbetalen (BakteamROOD okt 2026, koude blik). Eén open melding per order.
        """
        bedrag = f"{amount:.2f}".replace(".", ",")
        if Alert.objects.filter(
            tenant=order.tenant,
            alert_type="modification_not_applied",
            related_object_type="order",
            related_object_id=order.pk,
            is_read=False,
        ).exists():
            return

        Alert.objects.create(
            tenant=order.tenant,
            alert_type="modification_not_applied",
            title=f"Bijbetaling ontvangen, wijziging niet doorgevoerd ({order.order_number})",
            message=(
                f"De klant betaalde EUR {bedrag} bij voor een wijziging van bestelling "
                f"{order.order_number}, maar die wijziging kon niet meer worden doorgevoerd "
                f"(status: {_status_nl(order)}). Lever de extra's alsnog of betaal "
                "het bedrag terug."
            ),
            link=f"/orders/{order.pk}/",
            related_object_type="order",
            related_object_id=order.pk,
        )

    @staticmethod
    def create_or_update_invoice_paid_at_mollie_alert(
        tenant: Tenant, *, invoice_numbers: list[str]
    ) -> None:
        """Meld facturen die bij Mollie betaald zijn maar in MadeFlow nog openstaan.

        Gevoed door de nachtelijke ``reconcile_invoice_payments``-dry-run (de enige
        schrijver). Zonder deze melding staat de vondst alleen in de cron- of workerlog, en
        dan blijft zo'n factuur onbetaald in de herinneringsladder staan met een
        onterechte aanmaning aan een klant die al betaald heeft als gevolg.

        Melden is bewust géén boeken: het rechtzetten blijft een aparte, menselijke stap
        (``--apply``, na de dubbel-boek-check in Moneybird). Dedup op
        ``(tenant, type, is_read=False)``; de melding sluit vanzelf zodra er geen enkele
        factuur meer in dit gat valt.
        """
        existing = Alert.objects.filter(
            tenant=tenant, alert_type="invoice_paid_at_mollie", is_read=False
        ).first()

        aantal = len(invoice_numbers)
        if aantal:
            noun = "factuur" if aantal == 1 else "facturen"
            is_zijn = "is" if aantal == 1 else "zijn"
            title = f"{aantal} {noun} bij Mollie betaald maar hier nog open"
            message = (
                f"{', '.join(invoice_numbers[:5])}"
                + (f" en nog {aantal - 5}" if aantal > 5 else "")
                + f" {is_zijn} volgens Mollie betaald, maar {'staat' if aantal == 1 else 'staan'} "
                "hier nog open. Zolang dat zo blijft, loopt de betalingsherinnering door."
            )
            link = "/orders/facturen/?is_paid=false"
            if existing:
                existing.title = title
                existing.message = message
                existing.link = link
                existing.save(update_fields=["title", "message", "link"])
            else:
                Alert.objects.create(
                    tenant=tenant,
                    alert_type="invoice_paid_at_mollie",
                    title=title,
                    message=message,
                    link=link,
                )
        elif existing:
            existing.is_read = True
            existing.save(update_fields=["is_read"])

    @staticmethod
    def create_or_update_accounting_readback_alerts(
        tenant: Tenant,
        *,
        provider_label: str,
        link: str,
        gone: list[date],
        changed: list[date],
        unprocessed: tuple[int, date | None] | None,
        setup_missing: list[str],
    ) -> set[str]:
        """De bel voor wat het teruglezen vond; één melding per soort (keuze eigenaar 26 nov).

        Gevoed door de nachtketen (``accounting_readback_notice.notify_bakery``). Een soort die
        er niet meer is sluit zijn melding. Geeft de soorten terug waarvan de melding vannacht
        nieuw is aangemaakt.
        """
        wanted = _readback_alert_texts(provider_label, gone, changed, unprocessed, setup_missing)
        opened: set[str] = set()
        for alert_type in (
            "accounting_readback_gone",
            "accounting_readback_changed",
            "accounting_unprocessed",
            "accounting_setup_incomplete",
        ):
            existing = Alert.objects.filter(
                tenant=tenant, alert_type=alert_type, is_read=False
            ).first()
            if alert_type not in wanted:
                if existing:
                    existing.is_read = True
                    existing.save(update_fields=["is_read"])
                continue
            title, message = wanted[alert_type]
            if existing:
                existing.title, existing.message = title, message
                existing.save(update_fields=["title", "message"])
            else:
                Alert.objects.create(
                    tenant=tenant, alert_type=alert_type, title=title, message=message, link=link
                )
                opened.add(alert_type)
        return opened


def _readback_alert_texts(
    provider_label: str,
    gone: list[date],
    changed: list[date],
    unprocessed: tuple[int, date | None] | None,
    setup_missing: list[str],
) -> dict[str, tuple[str, str]]:
    """Titel en tekst per soort melding uit het teruglezen; alleen de soorten die er zijn."""
    from orders.services.accounting_readback_notice import day_label, days_label

    wanted: dict[str, tuple[str, str]] = {}
    if gone:
        n = len(gone)
        title = "Boeking" if n == 1 else f"{n} boekingen"
        stays, counts = ("staat", "telt") if n == 1 else ("staan", "tellen")
        wanted["accounting_readback_gone"] = (
            f"{title} uit {provider_label} verwijderd",
            f"Dagomzet {days_label(gone)} {stays} niet meer in {provider_label} en {counts} "
            "niet mee in je btw.",
        )
    if changed:
        n = len(changed)
        title = "Boeking" if n == 1 else f"{n} boekingen"
        verb = "is" if n == 1 else "zijn"
        wanted["accounting_readback_changed"] = (
            f"{title} anders in {provider_label}",
            f"Dagomzet {days_label(changed)} {verb} in {provider_label} gewijzigd.",
        )
    if unprocessed is not None:
        count, oldest = unprocessed
        since = f"De oudste is van {day_label(oldest)}. " if oldest else ""
        noun = "boeking" if count == 1 else "boekingen"
        wanted["accounting_unprocessed"] = (
            f"{count} {noun} nog te verwerken in {provider_label}",
            f"{since}Ze tellen pas mee in je btw-aangifte na verwerken.",
        )
    if setup_missing:
        wanted["accounting_setup_incomplete"] = (
            f"MadeFlow boekt niets meer in {provider_label}",
            "Er ontbreekt een keuze in de inrichting: "
            f"{' '.join(setup_missing)} Je omzet wacht; er gaat niets verloren.",
        )
    return wanted


def _accounting_drift_title(deviating: int, unchecked: int) -> str:
    """Titel van de drift-melding: afwijkingen en niet-uitgevoerde controles apart."""
    parts: list[str] = []
    if deviating == 1:
        parts.append("1 boeking wijkt af van de boekhouding")
    elif deviating > 1:
        parts.append(f"{deviating} boekingen wijken af van de boekhouding")
    if unchecked == 1:
        parts.append("1 controle kon niet worden uitgevoerd")
    elif unchecked > 1:
        parts.append(f"{unchecked} controles konden niet worden uitgevoerd")
    return ", ".join(parts)
