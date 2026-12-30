"""Weet de checkout of deze bezoeker een vaste bestelling mag starten?

De server-kant van het vinkje uit `PLAN_KLANT_PLANT_VASTE_BESTELLING`. Het
scherm komt in een volgende commit; hier ligt alleen vast wie het straks te
zien krijgt en wie niet.

Zie ``docs/features/vaste-bestelling-zelf-regelen.md``.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser, User
from django.test import Client, RequestFactory, TestCase, override_settings
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import Tenant
from core.test_base import MadeFlowTestCase
from core.test_utils import delete_all_tenants
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from products.models import PriceCategory, Product, ProductPrice
from recurring_orders.models import OrderSchedule
from recurring_orders.services.consent import consent_text_for
from shop.views.checkout import checkout


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutKentDeKlantTests(TestCase):
    """`can_start_recurring` en `direct_debit_available` in de checkout-context."""

    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            name="Test Bakkerij", slug="testbakkerij", domain="testbakkerij.nl"
        )
        PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail", "is_default": True}
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Jan Jansen", email="jan@example.com"
        )
        self.user = User.objects.create_user(
            username="jan@example.com", email="jan@example.com", password="testpass123"
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
        )
        self.factory = RequestFactory()

    def _context(self, user: Any = None) -> dict[str, Any]:
        request = self.factory.get("/bestellen/", HTTP_HOST="testbakkerij.nl")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.user = user or AnonymousUser()
        with patch("shop.views.checkout.render") as mock_render:
            mock_render.return_value = "ok"
            checkout(request)
            return dict(mock_render.call_args[0][2])

    def test_klant_op_rekening_mag_het(self) -> None:
        context = self._context(self.user)
        self.assertTrue(context["can_start_recurring"])
        self.assertEqual(context["recurring_customer_id"], self.customer.id)

    def test_gast_bij_dichte_bakkerijpoort_krijgt_niets(self) -> None:
        """Incasso uit bij de bakkerij: een gast heeft dan geen weg naar een vaste bestelling."""
        context = self._context()
        self.assertFalse(context["can_start_recurring"])
        self.assertFalse(context["direct_debit_available"])
        self.assertIsNone(context["recurring_customer_id"])
        self.assertFalse(context["recurring_requires_activation"])

    def test_gast_bij_open_bakkerijpoort_kiest_met_activatie(self) -> None:
        """COMMIT_06: alleen de bakkerijpoort, geen klant; de klik in de mail maakt het account."""
        with patch(
            "recurring_orders.services.mandate.direct_debit_tenant_refusal_reason",
            return_value=None,
        ):
            context = self._context()
        self.assertTrue(context["can_start_recurring"])
        self.assertTrue(context["direct_debit_available"])
        self.assertIsNone(context["recurring_customer_id"])
        self.assertTrue(context["recurring_requires_activation"])
        self.assertIn('"requiresActivation": true', context["recurring_options_json"])
        self.assertIn('"customerId": null', context["recurring_options_json"])

    def test_gastcontext_vraagt_nooit_de_klantpoort(self) -> None:
        """Geen klant-lookup en dus geen reden die iets over een e-mailadres verraadt."""
        with (
            patch(
                "recurring_orders.services.mandate.direct_debit_tenant_refusal_reason",
                return_value=None,
            ),
            patch("recurring_orders.services.mandate.account_possible_for") as klantpoort,
        ):
            context = self._context()
        klantpoort.assert_not_called()
        self.assertEqual(context["recurring_blocked_reason"], "")

    def test_gast_bij_alleen_bezorgen_krijgt_niets(self) -> None:
        self.tenant.fulfilment_mode = "delivery_only"
        self.tenant.save(update_fields=["fulfilment_mode"])
        with patch(
            "recurring_orders.services.mandate.direct_debit_tenant_refusal_reason",
            return_value=None,
        ):
            context = self._context()
        self.assertFalse(context["can_start_recurring"])

    def test_ingelogde_klant_heeft_geen_activatievlag(self) -> None:
        context = self._context(self.user)
        self.assertFalse(context["recurring_requires_activation"])

    def test_zonder_rekening_en_met_incasso_dicht_mag_het_niet(self) -> None:
        """Twee wegen, allebei dicht: dan is er niets aan te bieden."""
        self.account.allows_on_account = False
        self.account.save(update_fields=["allows_on_account"])
        with patch(
            "recurring_orders.services.mandate.direct_debit_refusal_reason",
            return_value="Automatische incasso staat uit.",
        ):
            context = self._context(self.user)
        self.assertFalse(context["can_start_recurring"])
        self.assertFalse(context["direct_debit_available"])
        self.assertEqual(context["recurring_customer_id"], self.customer.id)

    def test_zonder_rekening_maar_met_incasso_mag_het_wel(self) -> None:
        self.account.allows_on_account = False
        self.account.save(update_fields=["allows_on_account"])
        with patch(
            "recurring_orders.services.mandate.direct_debit_refusal_reason", return_value=None
        ):
            context = self._context(self.user)
        self.assertTrue(context["can_start_recurring"])
        self.assertTrue(context["direct_debit_available"])
        self.assertEqual(context["recurring_customer_id"], self.customer.id)

    def test_klant_van_een_andere_bakkerij_krijgt_niets(self) -> None:
        """Tenant-isolatie: een account bij bakkerij A telt niet bij bakkerij B."""
        andere = Tenant.objects.create(name="Andere", slug="andere", domain="andere.nl")
        PriceCategory.objects.get_or_create(
            tenant=andere, slug="retail", defaults={"name": "Retail", "is_default": True}
        )
        request = self.factory.get("/bestellen/", HTTP_HOST="andere.nl")
        request.tenant = andere  # type: ignore[attr-defined]
        request.user = self.user
        with patch("shop.views.checkout.render") as mock_render:
            mock_render.return_value = "ok"
            checkout(request)
            context = dict(mock_render.call_args[0][2])
        self.assertFalse(context["can_start_recurring"])
        self.assertFalse(context["direct_debit_available"])
        self.assertIsNone(context["recurring_customer_id"])

    def _tel_queries(self, verwacht: int) -> None:
        request = self.factory.get("/bestellen/", HTTP_HOST="testbakkerij.nl")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.user = self.user
        with patch("shop.views.checkout.render") as mock_render:
            mock_render.return_value = "ok"
            checkout(request)  # warm-up: caches en lazy imports
            with self.assertNumQueries(verwacht):
                checkout(request)

    def test_de_klant_op_rekening_kost_geen_enkele_extra_query(self) -> None:
        """UI-anker rij 7: de drukste pagina van de webshop wordt hier niet zwaarder van.

        Gemeten: 2 queries, hetzelfde aantal als voor deze commit. Wie al op
        rekening koopt is klaar na het rekening-vinkje dat al in het geheugen
        zit; de incasso-poort wordt niet eens bevraagd.
        """
        self._tel_queries(2)

    def test_ook_het_duurste_pad_kost_een_bewuste_extra_query(self) -> None:
        """Zonder rekening komt de incasso-poort erbij; die zelf is gratis.

        Gemeten: 3. De Mollie-check cachet een uur, en de account-lookup die de
        poort doet zit al in het geheugen omdat de checkout hem net zelf ophaalde.
        De ene extra query is bewust (vaste bestelling als gast, COMMIT_18): alleen
        bij open incasso vraagt de checkout of de klant al een geldige machtiging
        heeft, want daarvan hangt af welke betaaltekst waar is. Loopt dit getal
        verder op, dan is er een lookup bijgekomen die per bezoeker draait.
        """
        self.account.allows_on_account = False
        self.account.save(update_fields=["allows_on_account"])
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = "test_key"
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        with patch(
            "recurring_orders.services.mandate.verify_direct_debit_ready", return_value=True
        ):
            self._tel_queries(3)


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutRecurringSchermEnApiTests(MadeFlowTestCase):
    """Checkout-vinkje plus de bestaande schedule-serializer als eindpunt."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "test.localhost"
        self.tenant.domain_verified = True
        self.tenant.fulfilment_mode = "pickup_only"
        self.tenant.save(update_fields=["domain", "domain_verified", "fulfilment_mode"])
        self.customer_user = User.objects.create_user(username="checkoutklant", password="pw")
        self.customer_client = Client()
        self.account = CustomerAccount.objects.create(
            user=self.customer_user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
        )
        self.customer_client.login(username="checkoutklant", password="pw")
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", address="Teststraat 1"
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            sku="DS001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("4.50")
        )

    def _template_order(self, fulfilment_type: str = "pickup") -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="cod",
            order_date=timezone.now(),
            total=Decimal("9.00"),
            fulfilment_type=fulfilment_type,
            pickup_date=timezone.localdate() + timedelta(days=7),
            pickup_location=self.location if fulfilment_type == "pickup" else None,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("4.50"),
            total_price=Decimal("9.00"),
            total_tax=Decimal("0.74"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def test_ingelogde_afhaalklant_ziet_vinkje(self) -> None:
        response = self.customer_client.get("/bestellen/", HTTP_HOST="test.localhost")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Eenmalig of vaste bestelling?")
        self.assertContains(response, "checkout-recurring.js")
        self.assertContains(response, f"&quot;customerId&quot;: {self.customer.id}")
        self.assertContains(response, "&quot;allowsOnAccount&quot;: true")
        self.assertNotContains(response, "incl. btw")

    def test_betaaltekst_volgt_incasso_of_rekening(self) -> None:
        """Alleen wie incasso kiest leest een incasso-toestemming; anders 'op rekening'."""
        response = self.customer_client.get("/bestellen/", HTTP_HOST="test.localhost")

        html = response.content.decode()
        incasso = html[: html.index("van je rekening af te schrijven")]
        self.assertIn("recurring.paymentMethod === 'direct_debit'", incasso[-600:])
        rekening = html[: html.index("De volgende bestellingen komen gewoon op je rekening.")]
        self.assertIn("recurring.paymentMethod !== 'direct_debit'", rekening[-600:])
        self.assertNotIn("de volgende regel je in Mijn herhalingen", html)

    def test_uitleg_noemt_hoe_de_vaste_bestelling_betaald_wordt(self) -> None:
        """Incasso of op rekening, allebei per maand; volgt de gekozen betaalwijze."""
        response = self.customer_client.get("/bestellen/", HTTP_HOST="test.localhost")

        html = response.content.decode()
        regel = html[: html.index("Je betaalt 1x per maand via automatische incasso.")]
        # Sinds 14 nov 2026 met het nulpad ervoor ("Je hoeft niets te betalen."); de
        # gekozen betaalwijze bepaalt verder nog steeds de zin.
        self.assertIn(
            "((recurring.nulpadActief ? 'niets' : recurring.paymentMethod)) === 'direct_debit'",
            regel[-400:],
        )
        self.assertIn("Je betaalt 1x per maand op rekening.", html)

    def test_uitleg_noemt_het_factuurritme_van_het_account(self) -> None:
        """Op rekening volgt het ritme van het account (COMMIT_07-vervolg), niet hard per maand."""
        self.account.invoice_frequency = "weekly"
        self.account.save(update_fields=["invoice_frequency"])
        response = self.customer_client.get("/bestellen/", HTTP_HOST="test.localhost")

        html = response.content.decode()
        self.assertIn("Je betaalt 1x per week op rekening.", html)
        self.assertNotIn("Je betaalt 1x per maand op rekening.", html)
        self.assertIn("Vaste dag vanaf", html)
        self.assertNotIn(">Startdatum<", html)

    def test_incassotekst_per_klanttype(self) -> None:
        """COMMIT_18: gast, ingelogd zonder en ingelogd met machtiging lezen elk hun eigen zin."""
        response = self.customer_client.get("/bestellen/", HTTP_HOST="test.localhost")

        html = response.content.decode()
        gast = html[: html.index("pas als je daarin bevestigt, start je vaste bestelling")]
        self.assertIn('recurring.requiresActivation"', gast[-400:])
        zonder = html[: html.index("Daarmee geef je ons toestemming om voortaan maandelijks")]
        self.assertIn("!recurring.hasValidMandate && !recurring.hasPendingMandate", zonder[-400:])
        wachtend = html[: html.index("zodra je de machtiging bevestigt via de mail")]
        self.assertIn('recurring.hasPendingMandate"', wachtend[-400:])
        met = html[: html.index("Daarna loopt je vaste bestelling via je bestaande machtiging")]
        self.assertIn('recurring.hasValidMandate"', met[-400:])

    def test_geldige_machtiging_komt_in_de_checkoutopties(self) -> None:
        from payments.models import DirectDebitMandate

        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = "test_key"
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_eigen",
        )
        with patch(
            "recurring_orders.services.mandate.verify_direct_debit_ready", return_value=True
        ):
            response = self.customer_client.get("/bestellen/", HTTP_HOST="test.localhost")

        self.assertContains(response, "&quot;hasValidMandate&quot;: true")
        self.assertContains(response, "&quot;hasPendingMandate&quot;: false")

    def test_wachtende_bakkersaanvraag_komt_in_de_checkoutopties(self) -> None:
        """Regressie tweede koude blik: bij een pending machtiging klopt de first-payment-tekst niet."""
        from payments.models import DirectDebitMandate

        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = "test_key"
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        DirectDebitMandate.objects.create(
            tenant=self.tenant, customer=self.customer, status=DirectDebitMandate.STATUS_PENDING
        )
        with patch(
            "recurring_orders.services.mandate.verify_direct_debit_ready", return_value=True
        ):
            response = self.customer_client.get("/bestellen/", HTTP_HOST="test.localhost")

        self.assertContains(response, "&quot;hasPendingMandate&quot;: true")
        self.assertContains(response, "&quot;hasValidMandate&quot;: false")

    def test_toestemmingsvinkje_staat_uit_met_de_zin_van_de_bakkerij(self) -> None:
        """COMMIT_05: echte checkbox, alleen bij incasso, nooit vooraf aangevinkt."""
        response = self.customer_client.get("/bestellen/", HTTP_HOST="test.localhost")

        html = response.content.decode()
        zin = consent_text_for(self.tenant)
        self.assertIn(zin, html)
        vinkje = html[html.index('class="checkout-recurring-consent"') : html.index(zin)]
        self.assertIn('type="checkbox"', vinkje)
        self.assertIn("recurring.paymentMethod === 'direct_debit'", vinkje)
        self.assertNotIn(" checked", vinkje.replace(":checked", ""))
        self.assertIn('id="checkout-recurring-consent-error"', html)

    def test_zakelijke_prijs_in_uitleg_is_gelabeld_als_exclusief_btw(self) -> None:
        self.price_category.display_incl_vat = False
        self.price_category.save(update_fields=["display_incl_vat"])

        response = self.customer_client.get("/bestellen/", HTTP_HOST="test.localhost")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["recurring_amount_vat_text"], " excl. btw")
        self.assertContains(response, "excl. btw")

    def test_gast_ziet_keuze_niet_bij_dichte_bakkerijpoort(self) -> None:
        gast = Client()
        response = gast.get("/bestellen/", HTTP_HOST="test.localhost")

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Eenmalig of vaste bestelling?")

    def test_gast_ziet_keuze_bij_open_bakkerijpoort(self) -> None:
        self._incasso_open()
        gast = Client()
        with patch(
            "recurring_orders.services.mandate.verify_direct_debit_ready", return_value=True
        ):
            response = gast.get("/bestellen/", HTTP_HOST="test.localhost")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Eenmalig of vaste bestelling?")
        self.assertContains(response, "&quot;requiresActivation&quot;: true")
        self.assertNotContains(response, self.customer.email)
        # COMMIT_16: dezelfde inloglink voor iedere niet-ingelogde bezoeker.
        self.assertContains(response, "Heb je al een account?")
        self.assertContains(response, "CheckoutRecurring.loginUrl(selectedDate, selectedLocationId")

    def test_gastpagina_kost_geen_extra_query(self) -> None:
        """UI-anker rij 7. Gemeten vóór COMMIT_06: 8 queries voor een gast, poort open of dicht."""
        gast = Client()
        gast.get("/bestellen/", HTTP_HOST="test.localhost")
        with self.assertNumQueries(8):
            gast.get("/bestellen/", HTTP_HOST="test.localhost")

        self._incasso_open()
        with (
            patch("recurring_orders.services.mandate.verify_direct_debit_ready", return_value=True),
            self.assertNumQueries(8),
        ):
            gast.get("/bestellen/", HTTP_HOST="test.localhost")

    def _incasso_open(self) -> None:
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = "test_key"
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])

    def test_delivery_only_zonder_bezorgvoorwaarden_ziet_vinkje_niet(self) -> None:
        """Geen bezorgadres en geen verzendkostenproduct: dan belooft de knop niets."""
        self.tenant.fulfilment_mode = "delivery_only"
        self.tenant.save(update_fields=["fulfilment_mode"])

        response = self.customer_client.get("/bestellen/", HTTP_HOST="test.localhost")

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["can_start_recurring"])
        self.assertTrue(response.context["recurring_blocked_reason"])
        self.assertNotContains(response, "Eenmalig of vaste bestelling?")

    def test_delivery_only_met_bezorgvoorwaarden_ziet_het_vinkje_wel(self) -> None:
        """De bezorgklant viel hier tot 8 sep 2026 hard af; dat was de bug."""
        from customers.models import Address

        self.tenant.fulfilment_mode = "delivery_only"
        self.tenant.save(update_fields=["fulfilment_mode"])
        Address.objects.create(
            customer=self.customer,
            kind=Address.KIND_SHIPPING,
            address_1="Keukenstraat 4",
            postcode="1234 AB",
            city="Teststad",
        )
        Product.objects.create(
            tenant=self.tenant,
            name="Bezorgkosten",
            vat_category=self.vat_laag,
            is_active=True,
            is_shipping_fee=True,
        )

        response = self.customer_client.get("/bestellen/", HTTP_HOST="test.localhost")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["can_start_recurring"])
        self.assertEqual(response.context["recurring_blocked_reason"], "")

    def test_uitklap_blok_zit_pas_na_vinkje_in_de_dom(self) -> None:
        response = self.customer_client.get("/bestellen/", HTTP_HOST="test.localhost")

        html = response.content.decode()
        self.assertIn('<template x-if="recurring.checked">', html)
        self.assertIn("pauzeren of stoppen kan altijd", html)

    def test_payload_van_checkout_maakt_via_serializer_een_afspraak(self) -> None:
        order = self._template_order()

        response = self.customer_client.post(
            "/api/order-schedules/",
            {
                "customer": self.customer.pk,
                "template_order": order.pk,
                "frequency": "weekly",
                "weekday_mask": [],
                "interval_days": None,
                "start_date": (timezone.localdate() + timedelta(days=14)).isoformat(),
            },
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 201, response.content)
        schedule = OrderSchedule.objects.get(template_order=order)
        self.assertEqual(schedule.customer, self.customer)
        self.assertFalse(schedule.created_by_tenant)
        self.assertIsNotNone(schedule.template)

    def test_delivery_only_zonder_bezorgvoorwaarden_leest_de_reden(self) -> None:
        """De reden werd berekend en nergens getoond; dan legt de checkout niets uit."""
        self.tenant.fulfilment_mode = "delivery_only"
        self.tenant.save(update_fields=["fulfilment_mode"])

        response = self.customer_client.get("/bestellen/", HTTP_HOST="test.localhost")

        self.assertContains(response, response.context["recurring_blocked_reason"])
