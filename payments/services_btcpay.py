"""BTCPay Server Greenfield-API-laag (bitcoin-betaalmethode, COMMIT_2).

Praat met de eigen BTCPay-store van de tenant (eigen xpub, non-custodial):
invoice aanmaken in EUR (BTCPay legt de koers vast), server-side invoice-fetch
voor herverificatie, en een gecachete health-check. Fail-closed: geen complete
config (``btcpay_configured``) = weigeren, nooit een fallback naar een andere
store. Geen views of UI hier; webhook = COMMIT_4, checkout = COMMIT_5. Zie
``docs/plans/PLAN_BITCOIN_BETAALMETHODE.md``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

import requests
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.utils import timezone

from core.logging import get_logger
from payments.btcpay_transport import (
    request as btcpay_request,
)
from payments.btcpay_transport import (
    validate_btcpay_store_id,
)
from payments.models import Payment
from payments.outbound_url import OutboundUrlError
from payments.payment_target import payment_tenant

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import Invoice, Order

logger = get_logger(__name__)

#: ``Payment.method``-waarde voor een BTCPay-betaling; zo telt de dagomzet 'm
#: via ``REVENUE_PAYMENT_METHODS`` en herkent de read-side 'm.
BITCOIN_METHOD = "bitcoin"

# Timeouts in seconden. De invoice-call mag iets langer (BTCPay rekent de koers
# om); de health-check moet snel falen zodat de checkout-config vlot blijft.
_REQUEST_TIMEOUT = 10
_HEALTH_TIMEOUT = 3
#: Health-resultaat per tenant ~2 min cachen: de checkout-config-endpoint doet
#: zo +0 live externe calls (UI-anker rij 7) en een zieke node wordt niet
#: gehammerd. Ook ``False`` wordt gecachet.
_HEALTH_CACHE_TTL = 120

#: ``paymentMethodId`` van de Lightning-tak in Greenfield. Geverifieerd tegen de
#: echte node (BTCPay 2.4.3, 19 aug 2026): de korte vorm ``BTC-LN``, niet
#: ``BTC-LightningNetwork``. Naast deze tak leveren invoices ook ``BTC-CHAIN``
#: (on-chain) en ``BTC-LNURL``; de kassa gebruikt bewust alleen Lightning.
_LIGHTNING_METHOD_ID = "BTC-LN"

#: Timeout voor de kanaal-uitlezing. Draait in de cron, dus mag rustig even
#: duren, maar nooit oneindig hangen.
_CHANNELS_TIMEOUT = 10


class BtcpayError(Exception):
    """De BTCPay-node gaf een fout of was onbereikbaar (fail-closed, nette melding)."""


def verify_btcpay_credentials(server_url: str, store_id: str, api_key: str) -> bool:
    """Test de BTCPay-credentials live tegen de store. ``True`` = de key werkt.

    Waarheids-contract (fail-closed, patroon ``verify_mollie_api_key``): elke
    fout - leeg veld, verkeerde key, verkeerde store, geen netwerk - geeft
    ``False``. Doet een lichte geauthenticeerde GET op de invoice-lijst
    (``take=1``): dat valt binnen de bedoelde key-scope
    (``btcpay.store.canviewinvoices``), terwijl ``GET /stores/{id}`` zelf
    ``canviewstoresettings`` eist en een correcte invoice-scoped key dus
    onterecht zou afkeuren (e2e-vondst 23 jul 2026). Raakt geen invoice/geld
    aan. Gebruikt door de koppelkaart zodat een kapotte key NOOIT wordt
    opgeslagen (geen vals-groen).
    """
    if not (server_url and store_id and api_key):
        return False
    try:
        validate_btcpay_store_id(store_id)
    except ValueError:
        return False
    url = f"{server_url.rstrip('/')}/api/v1/stores/{store_id}/invoices?take=1"
    try:
        response = btcpay_request(
            "GET",
            url,
            timeout=_REQUEST_TIMEOUT,
            headers={"Authorization": f"token {api_key}"},
        )
    except (OutboundUrlError, requests.RequestException):
        return False
    return response.status_code < 400


class BtcpayService:
    """Greenfield-API-client voor de eigen BTCPay-store van één tenant.

    Waarheids-contract (fail-closed, tenant-isolatie):
    - Config komt UITSLUITEND uit ``tenant.payment_settings`` (server-URL,
      store-ID, API-key): tenant A kan nooit op tenant B's store werken.
    - ``btcpay_configured`` MOET True zijn (alle vier velden gevuld), anders
      ``ImproperlyConfigured``: geen fallback, geen halve koppeling.
    - Een netwerk-/API-fout wordt ``BtcpayError``; er ontstaat dan NOOIT een
      half ``Payment``-record (record pas ná een geslaagde call).

    Raises:
        ImproperlyConfigured: tenant zonder complete BTCPay-config.
    """

    def __init__(self, tenant: Tenant) -> None:
        settings_obj = getattr(tenant, "payment_settings", None)
        if settings_obj is None or not settings_obj.btcpay_configured:
            raise ImproperlyConfigured(
                f"Tenant {tenant} heeft geen complete BTCPay-koppeling; "
                "bitcoin-betaling geweigerd (fail-closed)."
            )
        self.tenant = tenant
        self._server_url = str(settings_obj.btcpay_server_url).rstrip("/")
        try:
            self._store_id = validate_btcpay_store_id(str(settings_obj.btcpay_store_id))
        except ValueError:
            raise BtcpayError("De BTCPay-storeconfiguratie is ongeldig.") from None
        self._api_key = str(settings_obj.btcpay_api_key)

    def _send(
        self,
        method: str,
        path: str,
        json: dict[str, Any] | None = None,
        timeout: int = _REQUEST_TIMEOUT,
    ) -> Any:
        """Doe één Greenfield-call met timeout; elke fout wordt ``BtcpayError``.

        Geeft de gedecodeerde JSON terug zónder aanname over de vorm. Greenfield
        antwoordt per endpoint met een object óf met een array (payment-methods
        is een array), en die vorm leggen de wrappers ``_request`` en
        ``_request_list`` vast.
        """
        url = f"{self._server_url}{path}"
        try:
            response = btcpay_request(
                method,
                url,
                json=json,
                timeout=timeout,
                headers={"Authorization": f"token {self._api_key}"},
            )
        except (OutboundUrlError, requests.RequestException) as exc:
            logger.warning(
                "btcpay_request_failed",
                tenant=self.tenant.pk,
                path=path,
                error_type=type(exc).__name__,
            )
            raise BtcpayError(
                "De bitcoin-node is niet bereikbaar. Probeer het later opnieuw."
            ) from exc
        if response.status_code >= 400:
            logger.warning(
                "btcpay_request_error",
                tenant=self.tenant.pk,
                path=path,
                status=response.status_code,
            )
            raise BtcpayError("De bitcoin-node gaf een foutmelding. Probeer het later opnieuw.")
        return response.json()

    def _request(
        self,
        method: str,
        path: str,
        json: dict[str, Any] | None = None,
        timeout: int = _REQUEST_TIMEOUT,
    ) -> dict[str, Any]:
        """Greenfield-call die één object teruggeeft."""
        return dict(self._send(method, path, json=json, timeout=timeout))

    def _request_list(
        self,
        method: str,
        path: str,
        timeout: int = _REQUEST_TIMEOUT,
    ) -> list[dict[str, Any]]:
        """Greenfield-call die een array van objecten teruggeeft."""
        return [dict(item) for item in self._send(method, path, timeout=timeout)]

    def create_invoice(
        self, order: Order, redirect_url: str, amount: Decimal | None = None
    ) -> tuple[Payment, str]:
        """Maak een EUR-invoice op de eigen store en leg de betaling lokaal vast.

        BTCPay rekent het EUR-bedrag om naar BTC en legt de koers vast; de raw
        invoice-response landt in ``Payment.metadata`` (koersvastlegging, zelfde
        patroon als de Mollie-response). Het ``Payment``-record ontstaat PAS na
        een geslaagde call: faalt de node, dan blijft er geen wees-'pending'
        zonder ``btcpay_invoice_id`` achter en blijft de order gewoon pending.

        ``amount`` overschrijft het ordertotaal. Nodig voor het afreken-pad aan de
        balie: een deels vooruitbetaalde afhaal-order mag alleen het openstaande
        saldo afrekenen, anders betaalt de klant het volledige bedrag nog een
        keer. Weggelaten betekent het ordertotaal, zoals de webshop-checkout doet.

        Returns:
            Tuple (Payment-record, checkout-URL op de BTCPay-node).

        Raises:
            ValueError: bedrag EUR 0 of minder; zo'n order hoort via
                ``settle_zero_amount_order`` te lopen, nooit via BTCPay.
            BtcpayError: node onbereikbaar of API-fout (geen Payment-record).
        """
        charge = order.total if amount is None else amount
        if charge is None or charge <= 0:
            raise ValueError(
                "Bedrag moet groter zijn dan EUR 0; een gratis order hoort de "
                "EUR 0-settle te lopen (settle_zero_amount_order)."
            )
        raw = self._create_invoice(
            amount=charge,
            metadata={"orderId": order.order_number, "tenantId": self.tenant.pk},
            redirect_url=redirect_url,
        )
        payment = Payment.objects.create(
            order=order,
            amount=charge,
            status="pending",
            method=BITCOIN_METHOD,
            btcpay_invoice_id=str(raw["id"]),
            metadata=raw,
        )
        logger.info(
            "btcpay_invoice_created",
            order_number=order.order_number,
            invoice_id=payment.btcpay_invoice_id,
            tenant=self.tenant.pk,
        )
        return payment, str(raw["checkoutLink"])

    def create_invoice_for_invoice(
        self, invoice: Invoice, redirect_url: str
    ) -> tuple[Payment, str]:
        """Zelfde als ``create_invoice``, maar met een factuur als doel.

        De naam leest dubbel omdat beide kanten "invoice" heten: het resultaat is
        een BTCPay-invoice voor een MadeFlow-factuur. Bedoeld voor de publieke
        betaalpagina, die pas bij de klik een invoice aanmaakt (BTCPay pint de
        koers en laat de invoice na ~15 minuten verlopen).

        Returns:
            Tuple (Payment-record met factuur-koppeling, checkout-URL).

        Raises:
            ValueError: creditnota (daar valt niets op te betalen) of bedrag
                EUR 0 of minder.
            BtcpayError: node onbereikbaar of API-fout (geen Payment-record).
        """
        if invoice.is_credit_note:
            raise ValueError("Een creditnota kan niet betaald worden.")
        from orders.services.factuur_saldo import factuur_saldo

        # Deels betaald aan de kassa: alleen de rest.
        charge = factuur_saldo(invoice).te_betalen
        if charge is None or charge <= 0:
            raise ValueError("Bedrag moet groter zijn dan EUR 0.")
        raw = self._create_invoice(
            amount=charge,
            metadata={"invoiceNumber": invoice.invoice_number, "tenantId": self.tenant.pk},
            redirect_url=redirect_url,
        )
        payment = Payment.objects.create(
            invoice=invoice,
            amount=charge,
            status="pending",
            method=BITCOIN_METHOD,
            btcpay_invoice_id=str(raw["id"]),
            metadata=raw,
        )
        logger.info(
            "btcpay_invoice_created",
            invoice_number=invoice.invoice_number,
            invoice_id=payment.btcpay_invoice_id,
            tenant=self.tenant.pk,
        )
        return payment, str(raw["checkoutLink"])

    def _create_invoice(
        self, *, amount: Decimal, metadata: dict[str, Any], redirect_url: str
    ) -> dict[str, Any]:
        """Doe de Greenfield-invoice-call; gedeeld door beide doeltypes.

        Alleen de HTTP-kant: bedrag-guards en het ``Payment``-record horen bij de
        wrapper, zodat er geen half record ontstaat als de node faalt.
        """
        return self._request(
            "POST",
            f"/api/v1/stores/{self._store_id}/invoices",
            json={
                "amount": f"{amount:.2f}",
                "currency": "EUR",
                "metadata": metadata,
                "checkout": {"redirectURL": redirect_url},
            },
        )

    def lightning_payment_details(self, invoice_id: str) -> tuple[str, Decimal | None]:
        """De Lightning-betaalcode plus de koers die BTCPay ervoor hanteerde.

        Eén call voor twee dingen die we allebei willen bewaren: de code voor de
        QR, en de EUR/BTC-koers voor het omrekenen van de ontvangstruimte in de
        waarschuwing. De koers staat niet in de invoice zelf (geverifieerd tegen
        de echte node), alleen hier; zien we hem nu niet, dan zien we hem nooit.

        De koers is ``None`` als BTCPay hem niet meelevert; dat is geen fout, de
        betaling kan gewoon door.

        Raises:
            BtcpayError: node onbereikbaar, API-fout, of geen bruikbare
                Lightning-tak op deze invoice.
        """
        methods = self._request_list(
            "GET",
            f"/api/v1/stores/{self._store_id}/invoices/{invoice_id}/payment-methods",
        )
        for method in methods:
            if method.get("paymentMethodId") != _LIGHTNING_METHOD_ID:
                continue
            link = str(method.get("paymentLink") or "")
            if method.get("activated") and link:
                rate: Decimal | None = None
                try:
                    raw_rate = method.get("rate")
                    if raw_rate is not None:
                        rate = Decimal(str(raw_rate))
                except (ArithmeticError, ValueError):
                    rate = None
                return link, rate
            break
        logger.warning(
            "btcpay_lightning_link_unavailable",
            invoice_id=invoice_id,
            tenant=self.tenant.pk,
        )
        raise BtcpayError("Lightning is nu niet beschikbaar voor deze betaling.")

    def get_lightning_payment_link(self, invoice_id: str) -> str:
        """Haal de Lightning-betaalcode van een invoice op, als scanbare URI.

        Geeft de ``paymentLink`` van de ``BTC-LN``-tak terug: een
        ``lightning:lnbc...``-URI met de bolt11 erin, die elke wallet
        rechtstreeks leest. Het ``lightning:``-voorvoegsel levert BTCPay al mee,
        dus dat plakken we er niet zelf voor (geverifieerd tegen de echte node,
        19 aug 2026).

        Waarom deze code en niet de checkout-URL: aan de toonbank scant de klant
        met zijn eigen wallet, en dan is de betaling één handeling in plaats van
        de omweg langs een betaalpagina op zijn telefoon.

        Fail-closed: geen ``BTC-LN``, een niet-geactiveerde tak of een lege link
        geeft een ``BtcpayError``. Een lege QR op een kassascherm is erger dan
        een nette melding, want de kassier ziet dan een code die nergens heen
        gaat terwijl de klant staat te wachten.

        Raises:
            BtcpayError: node onbereikbaar, API-fout, of geen bruikbare
                Lightning-tak op deze invoice.
        """
        link, _rate = self.lightning_payment_details(invoice_id)
        return link

    def get_invoice(self, invoice_id: str) -> dict[str, Any]:
        """Haal de invoice server-side op (herverificatie; payloads vertrouwen we nooit).

        Raises:
            BtcpayError: node onbereikbaar, API-fout of onbekende invoice.
        """
        return self._request("GET", f"/api/v1/stores/{self._store_id}/invoices/{invoice_id}")

    def lightning_inbound_sats(self) -> int | None:
        """Hoeveel er nog via Lightning ontvangen kan worden, in satoshi.

        Telt per actief kanaal ``capacity - localBalance`` op: wat er nog niet aan
        onze kant staat, kan nog binnenkomen. Dat is het plafond voor wat klanten
        nog kunnen betalen voordat het kanaal vol zit en Lightning stilvalt.

        Drie dingen die alleen uit een echte call blijken (21 aug 2026, BTCPay
        2.4.3): het pad gebruikt de crypto-code ``BTC``, niet de
        payment-method-id ``BTC-LN`` (die geeft ``unknown-cryptocode``); het veld
        heet ``isActive``; en de bedragen staan in **millisatoshi**. Een
        ``remoteBalance``-veld bestaat niet.

        Gebruikt de APARTE ``btcpay_lightning_api_key``: de koppelsleutel heeft
        bewust alleen invoice-rechten en krijgt op dit endpoint een 403. Zonder
        tweede sleutel is er dus simpelweg geen meting.

        Fail-safe, want dit voedt alleen een waarschuwing: geen sleutel, geen
        rechten, een node die niet antwoordt of een onverwacht antwoord leveren
        allemaal ``None`` op. Nooit een exception naar de cron, en nooit een
        alarm op basis van een half getal.
        """
        settings_obj = getattr(self.tenant, "payment_settings", None)
        key = str(getattr(settings_obj, "btcpay_lightning_api_key", "") or "")
        if not key:
            return None

        url = f"{self._server_url}/api/v1/stores/{self._store_id}/lightning/BTC/channels"
        try:
            response = btcpay_request(
                "GET",
                url,
                timeout=_CHANNELS_TIMEOUT,
                headers={"Authorization": f"token {key}"},
            )
        except (OutboundUrlError, requests.RequestException) as exc:
            logger.warning(
                "btcpay_channels_unreachable",
                tenant=self.tenant.pk,
                error_type=type(exc).__name__,
            )
            return None
        if response.status_code >= 400:
            logger.warning(
                "btcpay_channels_error", tenant=self.tenant.pk, status=response.status_code
            )
            return None

        try:
            channels = response.json()
            # Ontvangstruimte = wat er nog NIET aan onze kant staat. BTCPay geeft
            # geen remoteBalance; wel capacity en localBalance, allebei in
            # MILLIsatoshi. Geverifieerd tegen de echte node (21 aug 2026).
            msat = sum(
                max(0, int(ch.get("capacity") or 0) - int(ch.get("localBalance") or 0))
                for ch in channels
                if ch.get("isActive")
            )
            return msat // 1000
        except (ValueError, TypeError, AttributeError) as exc:
            logger.warning(
                "btcpay_channels_unparsable",
                tenant=self.tenant.pk,
                error_type=type(exc).__name__,
            )
            return None

    def store_rates(self, currency_pair: str, timeout: int) -> Any:
        """Ruwe koersen van de eigen store (``payments.btcpay_rate`` valideert).

        Het openbare endpoint ``GET /api/rates?storeId=..&currencyPairs=..`` volgt de
        koersbron van de store en vraagt geen extra recht: de invoice-sleutel volstaat.
        Het Greenfield-endpoint ``/api/v1/stores/{id}/rates`` eist
        ``btcpay.store.canviewstoresettings`` en geeft met een invoice-sleutel een 401/403.
        """
        query = urlencode({"storeId": self._store_id, "currencyPairs": currency_pair})
        path = f"/api/rates?{query}"
        return self._send("GET", path, timeout=timeout)

    def health_ok(self) -> bool:
        """Is de node bereikbaar én gesynchroniseerd? Per tenant ~2 min gecachet.

        Fail-closed: onbereikbaar, een API-fout of ``synchronized: false``
        (node loopt achter op de chain) telt allemaal als niet-gezond. Ook een
        ``False``-resultaat wordt gecachet zodat een zieke node niet per
        checkout-pageload opnieuw wordt aangeroepen.
        """
        cache_key = f"btcpay_health_{self.tenant.pk}"
        cached = cache.get(cache_key)
        if cached is not None:
            return bool(cached)
        try:
            data = self._request("GET", "/api/v1/health", timeout=_HEALTH_TIMEOUT)
            healthy = bool(data.get("synchronized", False))
        except BtcpayError:
            healthy = False
        cache.set(cache_key, healthy, _HEALTH_CACHE_TTL)
        return healthy


#: BTCPay-invoice-status -> lokale Payment-status. "New"/"Processing" blijven
#: pending (nog geen uitkomst); alleen expliciet gemapte statussen muteren.
BTCPAY_STATUS_MAP: dict[str, str] = {
    "Settled": "paid",
    "Expired": "expired",
    "Invalid": "failed",
    "New": "pending",
    "Processing": "pending",
}

#: additionalStatus-waarden die om een menselijke blik vragen: te laat of
#: gedeeltelijk betaald. Geen automatische settle (de bakker beslist), wel een
#: luide log met order-nummer (patroon ``order_paid_after_cancellation``).
_SUSPECT_ADDITIONAL_STATUSES = frozenset({"PaidLate", "PaidPartial"})


def locked_payment_by_btcpay_id(invoice_id: str) -> Payment:
    """Haal de Payment met een row-lock, samen met zijn doel en tenant.

    ``of=("self",)`` is hier geen detail maar noodzaak: sinds een Payment aan
    een order OF een factuur hangt zijn beide relaties nullable, en dan maakt
    ``select_related`` er LEFT OUTER JOINs van. Een kale ``FOR UPDATE`` slaat op
    alle tabellen in de query, en PostgreSQL weigert dat op de nullable kant van
    een outer join ("FOR UPDATE cannot be applied to the nullable side of an
    outer join"). We willen sowieso alleen de Payment-rij vergrendelen, niet de
    order of de factuur. SQLite (de testdatabase) negeert locking volledig, dus
    dit gaat nooit door een gewone test heen: zie de regressietest die op de
    queryset-optie zelf controleert.

    Raises:
        Payment.DoesNotExist: geen Payment met deze invoice-id.
    """
    return (
        Payment.objects.select_for_update(of=("self",))
        .select_related("order__tenant", "invoice__tenant")
        .get(btcpay_invoice_id=invoice_id)
    )


def process_btcpay_invoice(invoice_id: str) -> None:
    """Settle-pad voor één BTCPay-invoice, na een geldig-getekende webhook.

    Waarheids-contract (fail-closed, idempotent, server-side wint):
    - Herverifieert de invoice ALTIJD via ``BtcpayService.get_invoice``; er
      wordt uitsluitend op de opgehaalde status gehandeld, nooit op de payload.
    - Row-lock op de ``Payment`` (select_for_update): parallelle leveringen
      van dezelfde webhook kunnen niet dubbel settelen.
    - Idempotent: een Payment in een terminale status wordt nooit overschreven
      (replay = no-op, geen dubbele mail/factuur).
    - ``PaidLate``/``PaidPartial`` = error-log met doel-nummer, geen settle.
    - Settled op een geannuleerde order: Payment wordt wel paid (geld blijft
      traceerbaar), order blijft cancelled, error-log voor support.
    - Expired/Invalid raken alleen de Payment; de order blijft pending zodat
      de klant via het bestaande retry-pad opnieuw kan betalen.
    - Werkt voor beide doeltypes: een order-Payment settelt de order, een
      factuur-Payment zet de factuur op betaald. Het doel volgt uit de Payment
      zelf, nooit uit de payload.

    Raises:
        Payment.DoesNotExist: geen Payment met deze invoice-id (caller logt).
        ImproperlyConfigured: tenant zonder complete BTCPay-config.
        BtcpayError: node onbereikbaar bij de herverificatie.
    """
    payment_snapshot = Payment.objects.select_related("order__tenant", "invoice__tenant").get(
        btcpay_invoice_id=invoice_id
    )
    btcpay_invoice = BtcpayService(payment_tenant(payment_snapshot)).get_invoice(invoice_id)

    with transaction.atomic():
        payment = locked_payment_by_btcpay_id(invoice_id)
        target_log = _target_log_fields(payment)
        status = str(btcpay_invoice.get("status", "") or "")
        additional = str(btcpay_invoice.get("additionalStatus", "") or "")
        new_status = BTCPAY_STATUS_MAP.get(status)

        if new_status is None:
            logger.warning(
                "btcpay_webhook_unknown_status",
                invoice_id=invoice_id,
                status=status,
                **target_log,
            )
            return
        if new_status == "paid" and additional in _SUSPECT_ADDITIONAL_STATUSES:
            logger.error(
                "btcpay_suspect_payment_needs_review",
                invoice_id=invoice_id,
                additional_status=additional,
                **target_log,
            )
            return
        if payment.status in {"paid", "failed", "cancelled", "expired"}:
            logger.info(
                "btcpay_webhook_ignored_terminal_status",
                invoice_id=invoice_id,
                current_status=payment.status,
                btcpay_status=status,
            )
            if payment.order_id is not None:
                from recurring_orders.services.checkout_activation import (
                    schedule_checkout_intent_outcome,
                )

                schedule_checkout_intent_outcome(payment.order_id, payment.status)
            return
        if new_status == "pending":
            return  # nog geen uitkomst; niets muteren

        payment.status = new_status
        payment.metadata = btcpay_invoice  # verse server-side snapshot (incl. koersdata)
        if new_status == "paid":
            payment.paid_at = timezone.now()
        payment.save()
        logger.info(
            "btcpay_payment_status_changed",
            invoice_id=invoice_id,
            new_status=new_status,
            **target_log,
        )
        if new_status == "paid":
            _settle_target_after_payment(payment)
        if payment.order_id is not None:
            from recurring_orders.services.checkout_activation import (
                schedule_checkout_intent_outcome,
            )

            schedule_checkout_intent_outcome(payment.order_id, payment.status)


def _target_log_fields(payment: Payment) -> dict[str, Any]:
    """Log-velden die het doel benoemen: ordernummer of factuurnummer.

    Order-betalingen houden het bestaande ``order_number``-veld zodat lopende
    logzoekacties en alerts blijven werken.
    """
    if payment.order is not None:
        return {"order_number": payment.order.order_number}
    if payment.invoice is not None:
        return {"invoice_number": payment.invoice.invoice_number}
    return {"payment_id": payment.pk}


def _settle_target_after_payment(payment: Payment) -> None:
    """Stuur een settled betaling naar de juiste afhandeling: order of factuur.

    De ``payment_exactly_one_target``-constraint garandeert dat er precies een
    doel is; deze functie kiest alleen welke kant op.
    """
    from orders.services.invoice_payment_confirm import confirm_invoice_paid_from_bitcoin

    if payment.order is not None:
        from orders.services.bijbetaling_boeking import boek_bijbetaling

        boek_bijbetaling(payment.order, payment)
        _settle_order_after_payment(payment.order)
        return
    if payment.invoice is not None:
        confirm_invoice_paid_from_bitcoin(payment.invoice, paid_at=payment.paid_at)
        return
    logger.error("btcpay_settle_without_target", payment_id=payment.pk)


def _settle_order_after_payment(order: Order) -> None:
    """Rond een order af na een settled bitcoin-betaling.

    Zelfde regels als ``confirm_order_paid_from_mollie``: een geannuleerde
    order wordt NIET heropend maar luid gelogd (de Payment is al vastgelegd,
    het geld blijft traceerbaar); elke andere niet-pending status is een no-op.

    Daarna dezelfde twee trappen als de Mollie-webhook
    (``payments.services.process_webhook``), zodat een kassaverkoop met bitcoin
    net zo afrondt als een met iDEAL:

    1. **Kassa-afhaal**: staat de marker (of is de order volledig via de
       pinterminal voldaan), dan gaat hij direct naar ``completed`` (afgehaald)
       en slaan we de generieke transitie over, anders zou een afhaal-order
       terugvallen naar ``processing``.
    2. **Toonbankverkoop**: na de transitie naar ``processing`` rondt
       ``finalize_counter_order_after_payment`` een counter-order af
       (``completed`` + bon).

    Beide functies zijn no-op buiten hun eigen geval, dus een webshop-order
    loopt ongewijzigd langs alleen de transitie. Webhook-gedreven, dus het werkt
    ook als de kassa-tablet intussen is weggeklikt. Draait binnen de transactie
    van ``process_btcpay_invoice``, die de afhaal-finalize nodig heeft voor zijn
    lock.
    """
    from orders.services.order_creation_flow import (
        finalize_counter_order_after_payment,
        finalize_kassa_pickup_after_payment,
    )
    from orders.services.order_status import InvalidTransitionError, OrderStatusService

    if order.status == "cancelled":
        logger.error(
            "order_paid_after_cancellation",
            order_number=order.order_number,
            order_id=order.pk,
        )
        return
    if finalize_kassa_pickup_after_payment(order):
        return
    try:
        OrderStatusService().transition(order, "processing", via="webhook")
    except InvalidTransitionError:
        logger.warning(
            "order_transition_failed",
            order_number=order.order_number,
            current_status=order.status,
            target_status="processing",
        )
    finalize_counter_order_after_payment(order)
