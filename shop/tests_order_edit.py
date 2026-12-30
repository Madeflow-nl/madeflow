"""Tests voor de shop edit-pagina skelet (COMMIT_14).

Bouwt de pagina-shell met 4 states (editable, beyond-cutoff, non-editable,
pending-modification). Echte edit-acties komen in COMMIT_15-17.
"""

from __future__ import annotations

from datetime import time, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import Tenant
from core.test_base import MadeFlowTestCase
from customers.models import Address, Customer
from orders.models import Order, PickupLocation
from products.models import PriceCategory, Product


@override_settings(ROOT_URLCONF="shop.urls")
class ShopOrderEditTestBase(MadeFlowTestCase):
    """Setup: account + order in editable-state (status pending, pickup ver weg)."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", address="Teststraat 1"
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        self.client.force_login(self.user)
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 1
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days"])
        # Order: pickup over 7 dagen, status pending = editable
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("17.50"),
            pickup_date=timezone.localdate() + timedelta(days=7),
            pickup_location=self.location,
        )
        self.url = reverse("shop-order-edit", args=[self.order.id])


class AccessAndPermissionTests(ShopOrderEditTestBase):
    """Login, tenant- en customer-scope."""

    def test_anonymous_user_redirects_to_login(self) -> None:
        self.client.logout()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/account/login/", response["Location"])

    def test_other_tenants_order_returns_404(self) -> None:
        """Order van een andere tenant: 404 via Order.objects.for_tenant scoping."""
        other_tenant = Tenant.objects.create(
            name="Andere Bakkerij", slug="andere", domain_verified=True
        )
        PriceCategory.objects.create(
            tenant=other_tenant, name="Retail", slug="retail", is_default=True
        )
        other_location = PickupLocation.objects.create(
            tenant=other_tenant, name="Andere", address="Elders 2"
        )
        other_customer = Customer.objects.create(
            tenant=other_tenant, name="Andere Klant", email="anders@example.com"
        )
        other_order = Order.objects.create(
            tenant=other_tenant,
            customer=other_customer,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            pickup_date=timezone.localdate() + timedelta(days=3),
            pickup_location=other_location,
        )
        response = self.client.get(reverse("shop-order-edit", args=[other_order.id]))
        self.assertEqual(response.status_code, 404)

    def test_other_customers_order_within_same_tenant_returns_404(self) -> None:
        """Andere klant binnen zelfde tenant: 404 (geen info-leak, conform recurring-pattern)."""
        other_user = User.objects.create_user(username="andere", password="pw")
        other_customer = Customer.objects.create(
            tenant=self.tenant, name="Andere Klant", email="andere@example.com"
        )
        CustomerAccount.objects.create(
            user=other_user, customer=other_customer, tenant=self.tenant, allows_on_account=True
        )
        other_order = Order.objects.create(
            tenant=self.tenant,
            customer=other_customer,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("8.00"),
            pickup_date=timezone.localdate() + timedelta(days=5),
            pickup_location=self.location,
        )
        response = self.client.get(reverse("shop-order-edit", args=[other_order.id]))
        self.assertEqual(response.status_code, 404)

    def test_zonder_rekening_maar_met_incasso_kan_klant_zelf_herhalen(self) -> None:
        """De knop "Herhaal automatisch" hangt niet langer alleen aan rekening-rechten.

        Een klant die niet op rekening koopt kan zichzelf toch een vaste
        bestelling geven, mits de bakkerij automatische incasso aanbiedt: de
        eerste bestelling via iDEAL is dan de beveiliging.
        """
        from unittest.mock import patch

        self.account.allows_on_account = False
        self.account.save(update_fields=["allows_on_account"])
        with patch(
            "recurring_orders.services.mandate.direct_debit_refusal_reason", return_value=None
        ):
            response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["can_start_recurring"])
        self.assertTrue(response.context["direct_debit_available"])

    def test_zonder_rekening_geen_schijnkeuze_in_de_modal(self) -> None:
        """Wie niet op rekening koopt heeft maar een weg: incasso.

        "Per keer, zoals deze bestelling" aanbieden zou een schijnkeuze zijn:
        die POST valt dan alsnog op de rekening-eis en geeft een 400 met een
        tekst die een consument niets zegt.
        """
        from unittest.mock import patch

        self.account.allows_on_account = False
        self.account.save(update_fields=["allows_on_account"])
        with patch(
            "recurring_orders.services.mandate.direct_debit_refusal_reason", return_value=None
        ):
            html = self.client.get(self.url).content.decode()
        self.assertNotIn(">Op rekening<", html)
        self.assertIn("paymentMethod = 'direct_debit'", html)

    def test_met_rekening_wel_een_echte_keuze(self) -> None:
        from unittest.mock import patch

        self.account.allows_on_account = True
        self.account.save(update_fields=["allows_on_account"])
        with patch(
            "recurring_orders.services.mandate.direct_debit_refusal_reason", return_value=None
        ):
            html = self.client.get(self.url).content.decode()
        # Sinds 19 nov 2026 (1a) heet de keuze naar wat er gebeurt: op rekening.
        self.assertIn(">Op rekening<", html)

    def test_zonder_rekening_en_zonder_incasso_geen_herhaalknop(self) -> None:
        """Biedt de bakkerij geen incasso, dan blijft de oude regel staan."""
        from unittest.mock import patch

        self.account.allows_on_account = False
        self.account.save(update_fields=["allows_on_account"])
        with patch(
            "recurring_orders.services.mandate.direct_debit_refusal_reason",
            return_value="Automatische incasso staat uit voor deze bakkerij.",
        ):
            response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["can_start_recurring"])

    def test_account_without_allows_on_account_can_edit(self) -> None:
        """allows_on_account is een B2B-betaalmethode-flag en mag edit NIET blokkeren.

        Edit-pagina hoort beschikbaar te zijn voor elke ingelogde klant met een
        actief account voor deze tenant + customer, ongeacht rekening-rechten.
        """
        self.account.allows_on_account = False
        self.account.save(update_fields=["allows_on_account"])
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)


@override_settings(ROOT_URLCONF="shop.urls")
class StateRenderTests(ShopOrderEditTestBase):
    """Vier verschillende states tonen juiste copy en placeholders."""

    def test_editable_state_shows_action_placeholders(self) -> None:
        """Editable: knoppen + datum/regels/locatie-secties zichtbaar."""
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("Bestelling wijzigen", content)
        self.assertIn("Pickup-datum", content)
        self.assertIn("Pickup-locatie", content)
        self.assertIn("Producten", content)

    def test_beyond_cutoff_shows_readonly_view(self) -> None:
        """Pickup datum in verleden: cutoff verstreken, alleen-lezen view."""
        self.order.pickup_date = timezone.localdate() - timedelta(days=1)
        self.order.save(update_fields=["pickup_date"])
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Wijzigen niet meer mogelijk", response.content.decode())

    def test_non_editable_status_shows_readonly(self) -> None:
        """Status delivered: alleen-lezen bevestiging."""
        self.order.status = "delivered"
        self.order.save(update_fields=["status"])
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn("opgehaald", response.content.decode().lower())

    def test_pending_modification_shows_banner(self) -> None:
        """Order met pending Mollie-betaling: banner zichtbaar."""
        self.order.pending_payment_id = "tr_TEST_PENDING"
        self.order.pending_modification_data = {"lines": []}
        self.order.pending_modification_expires_at = timezone.now() + timedelta(minutes=15)
        self.order.save(
            update_fields=[
                "pending_payment_id",
                "pending_modification_data",
                "pending_modification_expires_at",
            ]
        )
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Bezig met betaling", response.content.decode())


@override_settings(ROOT_URLCONF="shop.urls")
class OverviewLinkTests(ShopOrderEditTestBase):
    """In bestellingen.html staat een link naar de edit-pagina per order."""

    def test_bestellingen_overzicht_has_link_to_edit_page(self) -> None:
        response = self.client.get(reverse("shop-orders"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f"/account/bestellingen/{self.order.id}/wijzig/")


@override_settings(ROOT_URLCONF="shop.urls")
class DeadEndReadonlyViewTests(ShopOrderEditTestBase):
    """Lines + 'Bestel opnieuw' + 'Herhaal automatisch' op non-editable en beyond_cutoff.

    Voorheen waren beide states dead-ends (alleen banner + 'Terug' knop). Klant
    kon zijn order-inhoud niet zien en moest terug naar overzicht om te
    herhalen.
    """

    def setUp(self) -> None:
        super().setUp()
        from orders.models import OrderLine
        from products.models import Product, ProductPrice

        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Volkoren brood",
            sku="VK001",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=100,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )
        self.line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("3.21"),
            total_price=Decimal("6.42"),
            total_tax=Decimal("0.58"),
            tax_rate=Decimal("0.0900"),
        )

    def _to_delivered(self) -> None:
        self.order.status = "delivered"
        self.order.save(update_fields=["status"])

    def _to_beyond_cutoff(self) -> None:
        """Status processing + pickup_date in verleden = beyond_cutoff branch."""
        self.order.status = "processing"
        self.order.pickup_date = timezone.localdate() - timedelta(days=1)
        self.order.save(update_fields=["status", "pickup_date"])

    # ----- non_editable_status (state 3) -----

    def test_non_editable_status_shows_orderlines(self) -> None:
        """Klant ziet welk product hij heeft besteld en hoeveel."""
        self._to_delivered()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("Volkoren brood", content)

    def test_non_editable_status_shows_reorder_button(self) -> None:
        """Bestel opnieuw moet zichtbaar zijn op afgeronde order."""
        self._to_delivered()
        response = self.client.get(self.url)
        self.assertIn("Bestel opnieuw", response.content.decode())

    def test_non_editable_status_shows_recurring_button_when_allows_on_account(self) -> None:
        """Herhaal automatisch zichtbaar als account allows_on_account en niet al recurring."""
        self._to_delivered()
        response = self.client.get(self.url)
        self.assertIn(">Herhaal automatisch<", response.content.decode())

    def test_non_editable_status_hides_recurring_button_when_not_allows_on_account(self) -> None:
        """Klanten zonder allows_on_account zien geen recurring-knop (B2C-default)."""
        self.account.allows_on_account = False
        self.account.save(update_fields=["allows_on_account"])
        self._to_delivered()
        response = self.client.get(self.url)
        self.assertNotIn(">Herhaal automatisch<", response.content.decode())

    def test_non_editable_status_hides_recurring_button_when_already_recurring(self) -> None:
        """Order met bestaande ScheduleOrderLink toont geen 'Herhaal' knop."""
        from recurring_orders.models import OrderSchedule, ScheduleOrderLink

        template = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("0.00"),
            pickup_date=timezone.localdate() + timedelta(days=14),
            pickup_location=self.location,
        )
        schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=template,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate(),
            created_by_tenant=True,
        )
        ScheduleOrderLink.objects.create(
            schedule=schedule, order=self.order, run_date=timezone.localdate()
        )
        self._to_delivered()
        response = self.client.get(self.url)
        self.assertNotIn(">Herhaal automatisch<", response.content.decode())

    # ----- beyond_cutoff (state 2) -----

    def test_beyond_cutoff_shows_orderlines(self) -> None:
        """Beyond-cutoff state krijgt zelfde behandeling als non_editable_status."""
        self._to_beyond_cutoff()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Volkoren brood", response.content.decode())

    def test_beyond_cutoff_shows_reorder_button(self) -> None:
        self._to_beyond_cutoff()
        response = self.client.get(self.url)
        self.assertIn("Bestel opnieuw", response.content.decode())

    def test_readonly_lines_show_custom_text_and_variant(self) -> None:
        """Klant moet zijn 'tekst-op-product' en variant kunnen terugzien.

        Vrij belangrijk: bepaalt vaak waarom klant deze order wil herhalen.
        """
        self.product.variant_name = "spelt"
        self.product.save(update_fields=["variant_name"])
        self.line.custom_text = "Voor opa"
        self.line.save(update_fields=["custom_text"])
        self._to_delivered()
        response = self.client.get(self.url)
        content = response.content.decode()
        self.assertIn("spelt", content)
        self.assertIn("Voor opa", content)

    def test_cancelled_without_pickup_date_shows_cancelled_copy(self) -> None:
        """Cancelled order zonder pickup_date toont nette 'geannuleerd' copy,
        niet de lege 'Deze bestelling is op  al opgehaald' banner.
        """
        self.order.status = "cancelled"
        self.order.pickup_date = None
        self.order.save(update_fields=["status", "pickup_date"])
        response = self.client.get(self.url)
        content = response.content.decode()
        self.assertIn("geannuleerd", content.lower())
        # Geen lege "al opgehaald" mention
        self.assertNotIn("al opgehaald", content.lower())

    def test_cancelled_without_pickup_date_omits_pickup_summary(self) -> None:
        """Zonder pickup_date: geen 'Pickup:' regel (anders staat er een lege)."""
        self.order.status = "cancelled"
        self.order.pickup_date = None
        self.order.save(update_fields=["status", "pickup_date"])
        response = self.client.get(self.url)
        content = response.content.decode()
        self.assertNotIn('<div class="oe-locked-summary"', content)


class RecurringExplainOpDeWijzigpaginaTests(ShopOrderEditTestBase):
    """De vier regels staan in de modal voor de klant ja zegt.

    Tripwire 6 uit `PLAN_KLANT_PLANT_VASTE_BESTELLING`: als de klant achteraf
    niet kan navertellen wat hij is aangegaan en hoe hij stopt, is deze feature
    niet af, ook al werkt alles.
    """

    def setUp(self) -> None:
        super().setUp()
        from orders.models.order_line import OrderLine
        from products.models import Product, ProductPrice

        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            vat_category=self.vat_laag,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("8.00")
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("8.00"),
            total_price=Decimal("16.00"),
            total_tax=Decimal("1.32"),
            tax_rate=Decimal("0.0900"),
        )

    def test_de_vier_regels_staan_op_de_pagina(self) -> None:
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        inhoud = response.content.decode()
        self.assertIn("2x Desembrood", inhoud)
        self.assertNotIn("komt terug", inhoud)
        self.assertIn("per keer", inhoud)
        self.assertIn("pauzeren of stoppen kan altijd", inhoud)

    def test_twee_producten_worden_met_en_aan_elkaar_gezet(self) -> None:
        """ "2x Desembrood en 1x Rochers komen terug", niet "2x Desembrood, 1x Rochers"."""
        from orders.models.order_line import OrderLine
        from products.models import Product, ProductPrice

        tweede = Product.objects.create(
            tenant=self.tenant, name="Rochers", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=tweede, category=self.price_category, price=Decimal("2.00")
        )
        OrderLine.objects.create(
            order=self.order,
            product=tweede,
            quantity=1,
            unit_price=Decimal("2.00"),
            total_price=Decimal("2.00"),
            total_tax=Decimal("0.17"),
            tax_rate=Decimal("0.0900"),
        )
        # Witruimte platslaan: djLint bepaalt de inspringing in het template, de
        # browser vouwt die weg. Getoetst wordt de zin, niet de opmaak ervan.
        inhoud = " ".join(self.client.get(self.url).content.decode().split())
        self.assertIn("2x Desembrood</strong> en <strong>1x Rochers", inhoud)
        self.assertNotIn("komen terug", inhoud)

    def test_het_bedrag_is_live_doorgerekend_niet_het_ordertotaal(self) -> None:
        """De bestelling staat op 17,50; wat terugkomt kost 17,44 tegen de prijs van nu."""
        response = self.client.get(self.url)
        self.assertEqual(response.context["recurring_explain"].bedrag_tekst, "17,44")

    def test_de_ritme_regel_komt_uit_de_modal_niet_van_de_server(self) -> None:
        """De klant kiest ritme en startdatum ter plekke, dus die zin is Alpine.

        Een vaste server-zin zou "elke week" beloven aan iemand die zojuist
        "maandelijks" aanklikte.
        """
        response = self.client.get(self.url)
        self.assertIn('x-text="ritmeZin"', response.content.decode())

    def test_product_zonder_prijs_maakt_het_blok_niet_stuk(self) -> None:
        from products.models import ProductPrice

        ProductPrice.objects.filter(product=self.product).delete()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["recurring_explain"].bedrag_tekst, "0,00")
        self.assertIn("2x Desembrood", response.content.decode())

    def test_geen_blok_als_de_klant_de_knop_niet_krijgt(self) -> None:
        """Geen uitleg zonder knop, en geen prijs-lookups voor niets."""
        from unittest.mock import patch

        self.account.allows_on_account = False
        self.account.save(update_fields=["allows_on_account"])
        with patch(
            "recurring_orders.services.mandate.direct_debit_refusal_reason",
            return_value="Niet beschikbaar.",
        ):
            response = self.client.get(self.url)
        self.assertFalse(response.context["can_start_recurring"])
        self.assertIsNone(response.context["recurring_explain"])
        self.assertNotIn("pauzeren of stoppen kan altijd", response.content.decode())


class BezorgbestellingOpDeWijzigpaginaTests(ShopOrderEditTestBase):
    """De knop op een bezorgbestelling volgt de poort, en anders staat de reden er.

    Tot 8 sep 2026 stond de knop er onvoorwaardelijk en weigerde de server hem
    daarna. Dat is de bug die deze tests dichtzetten.
    """

    def setUp(self) -> None:
        super().setUp()
        self.order.fulfilment_type = "delivery"
        self.order.pickup_date = None
        self.order.pickup_location = None
        self.order.delivery_date = timezone.localdate() + timedelta(days=7)
        self.order.save()
        self.client.force_login(self.user)

    def _verzendproduct(self) -> Product:
        return Product.objects.create(
            tenant=self.tenant,
            name="Bezorgkosten",
            vat_category=self.vat_laag,
            is_active=True,
            is_shipping_fee=True,
        )

    def _bezorgadres(self) -> Address:
        return Address.objects.create(
            customer=self.customer,
            kind=Address.KIND_SHIPPING,
            address_1="Keukenstraat 4",
            postcode="1234 AB",
            city="Teststad",
        )

    def test_met_adres_en_verzendproduct_staat_de_knop_er(self) -> None:
        self._verzendproduct()
        self._bezorgadres()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["can_start_recurring"])
        self.assertEqual(response.context["recurring_blocked_reason"], "")

    def test_zonder_bezorgadres_geen_knop_maar_wel_een_reden(self) -> None:
        self._verzendproduct()

        response = self.client.get(self.url)

        self.assertFalse(response.context["can_start_recurring"])
        self.assertIn("bezorgadres", response.context["recurring_blocked_reason"])
        self.assertContains(response, "bezorgadres")

    def test_zonder_verzendkostenproduct_geen_knop_maar_wel_een_reden(self) -> None:
        self._bezorgadres()

        response = self.client.get(self.url)

        self.assertFalse(response.context["can_start_recurring"])
        self.assertIn("verzendkostenproduct", response.context["recurring_blocked_reason"])
        self.assertContains(response, "verzendkostenproduct")

    def test_bakkerij_die_niet_bezorgt_geeft_de_reden_daarvoor(self) -> None:
        self._verzendproduct()
        self._bezorgadres()
        self.tenant.fulfilment_mode = "pickup_only"
        self.tenant.save(update_fields=["fulfilment_mode"])

        response = self.client.get(self.url)

        self.assertFalse(response.context["can_start_recurring"])
        self.assertIn("bezorgt niet", response.context["recurring_blocked_reason"])


class BezorgadresOpDeWijzigpaginaTests(ShopOrderEditTestBase):
    """Bij een bezorging staat er een adresblok waar de afhaalpunt-kiezer stond."""

    def setUp(self) -> None:
        super().setUp()
        self.order.fulfilment_type = "delivery"
        self.order.pickup_date = None
        self.order.pickup_location = None
        self.order.delivery_date = timezone.localdate() + timedelta(days=7)
        self.order.shipping_company = "Restaurant De Lepel"
        self.order.shipping_address_1 = "Keukenstraat 4"
        self.order.shipping_postcode = "1234 AB"
        self.order.shipping_city = "Teststad"
        self.order.save()
        self.client.force_login(self.user)

    def test_adresblok_staat_er_en_de_locatiekiezer_niet(self) -> None:
        html = self.client.get(self.url).content.decode()

        self.assertIn("Wordt bezorgd op", html)
        self.assertIn("Restaurant De Lepel", html)
        self.assertIn("Keukenstraat 4", html)
        self.assertIn("1234 AB Teststad", html)
        self.assertNotIn("Pickup-locatie", html)

    def test_datumlabel_spreekt_over_bezorgen(self) -> None:
        html = self.client.get(self.url).content.decode()

        self.assertIn("Bezorgdatum", html)
        self.assertNotIn("Pickup-datum", html)

    def test_klant_wordt_naar_de_klantkaart_gewezen_voor_een_ander_adres(self) -> None:
        html = self.client.get(self.url).content.decode()

        self.assertIn("gegevens-pagina", html)

    def test_afhaalbestelling_houdt_de_locatiekiezer(self) -> None:
        """Regressie: de afhaalvorm verandert niet."""
        self.order.fulfilment_type = "pickup"
        self.order.delivery_date = None
        self.order.pickup_date = timezone.localdate() + timedelta(days=7)
        self.order.pickup_location = self.location
        self.order.save()

        html = self.client.get(self.url).content.decode()

        self.assertIn("Pickup-locatie", html)
        self.assertIn("Pickup-datum", html)
        self.assertNotIn("Wordt bezorgd op", html)

    def test_de_datumregel_toont_de_bezorgdatum_en_niet_invalid_date(self) -> None:
        """De Alpine-component kreeg pickup_date, dat bij bezorgen leeg is.

        Het scherm zette daar letterlijk "Invalid Date" neer. De component leest
        nu fulfilment_date, dezelfde datum die de API terugmeldt na een wijziging.
        """
        html = self.client.get(self.url).content.decode()

        self.assertIn(f"orderEdit({self.order.id}, '{self.order.delivery_date:%Y-%m-%d}'", html)

    def test_kiezer_volgt_de_bestelling_niet_de_deur_uit_de_winkel(self) -> None:
        """Eigen bezorging: alles in de kiezer. Per post: geen vers brood (klantmelding 23 nov 2026)."""
        self.assertFalse(self.client.get(self.url).context["per_post"])

        self.order.shipping_method = "pakket"
        self.order.save(update_fields=["shipping_method"])
        response = self.client.get(self.url)

        self.assertTrue(response.context["per_post"])
        self.assertIn(f"'{self.order.payment_method}', true)", response.content.decode())
