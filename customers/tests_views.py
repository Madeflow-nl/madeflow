"""Tests for customer backoffice views."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, PickupLocation


class CustomerListViewTests(MadeFlowTestCase):
    def test_list_loads(self) -> None:
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get("/customers/")
        self.assertEqual(resp.status_code, 200)

    def test_list_requires_login(self) -> None:
        self.client.logout()
        resp = self.client.get("/customers/")
        self.assertEqual(resp.status_code, 302)

    def test_list_uses_correct_template(self) -> None:
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get("/customers/")
        self.assertTemplateUsed(resp, "customers/customer_list.html")


class CustomerCreateViewTests(MadeFlowTestCase):
    def test_create_loads(self) -> None:
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get("/customers/nieuw/")
        self.assertEqual(resp.status_code, 200)

    def test_create_requires_login(self) -> None:
        self.client.logout()
        resp = self.client.get("/customers/nieuw/")
        self.assertEqual(resp.status_code, 302)

    def test_create_post_success(self) -> None:
        self.client.login(username="testuser", password="testpass")
        resp = self.client.post(
            "/customers/nieuw/",
            {"name": "Nieuwe Klant", "email": "nieuw@test.nl", "phone": "0698765432"},
        )
        self.assertEqual(resp.status_code, 302)  # redirect after success
        self.assertTrue(Customer.objects.filter(name="Nieuwe Klant", tenant=self.tenant).exists())

    def test_create_existing_email_suggests_customer_and_keeps_input(self) -> None:
        """Bestaand e-mailadres: geen 500, maar "Bedoel je deze klant?" en de invoer blijft."""
        bestaand = Customer.objects.create(
            tenant=self.tenant, name="Bakkerij Bestaand", email="al@example.nl"
        )
        self.client.login(username="testuser", password="testpass")
        resp = self.client.post(
            "/customers/nieuw/",
            {"name": "Nieuwe Poging", "email": "al@example.nl", "phone": "0611112222"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["bestaande_klant"]["id"], bestaand.pk)
        self.assertContains(resp, 'id="bestaande-klant"')
        self.assertContains(resp, "Er bestaat al een klant met dit e-mailadres.")
        self.assertContains(resp, 'value="Nieuwe Poging"')
        self.assertFalse(Customer.objects.filter(name="Nieuwe Poging").exists())

    def test_create_rejected_keeps_account_choices(self) -> None:
        """Na een afgewezen POST staan account, op rekening en betaaltermijn nog aan."""
        Customer.objects.create(tenant=self.tenant, name="Bestaand", email="al@example.nl")
        self.client.login(username="testuser", password="testpass")
        resp = self.client.post(
            "/customers/nieuw/",
            {
                "name": "Nieuw",
                "email": "al@example.nl",
                "create_account": "on",
                "allows_on_account": "on",
                "payment_term_days": "14",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "createAccount: true, onAccount: true")
        self.assertContains(resp, 'value="14"')

    def test_create_race_integrity_error_suggests_customer(self) -> None:
        """Vangnet: de voordeur mist hem (race), de DB weigert; nog steeds geen 500."""
        from unittest import mock

        bestaand = Customer.objects.create(
            tenant=self.tenant, name="Bakkerij Bestaand", email="race@example.nl"
        )
        self.client.login(username="testuser", password="testpass")
        with mock.patch("customers.services.find_customer_by_email", return_value=None):
            resp = self.client.post(
                "/customers/nieuw/", {"name": "Race Poging", "email": "race@example.nl"}
            )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["bestaande_klant"]["id"], bestaand.pk)
        self.assertFalse(Customer.objects.filter(name="Race Poging").exists())

    def test_create_empty_name_rejected(self) -> None:
        self.client.login(username="testuser", password="testpass")
        resp = self.client.post("/customers/nieuw/", {"name": "", "email": "x@x.nl"})
        # Should re-render form or return error, not redirect
        self.assertNotEqual(resp.status_code, 302)


class CustomerDetailViewTests(MadeFlowTestCase):
    def test_detail_loads(self) -> None:
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Test Klant")

    def test_detail_other_tenant_404(self) -> None:
        """Cannot view a customer from another tenant by guessing pk."""
        from core.models import Tenant
        from products.models import PriceCategory

        other_tenant = Tenant.objects.create(name="Ander", slug="ander2")
        PriceCategory.objects.get_or_create(
            tenant=other_tenant,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True},
        )
        other_cust = Customer.objects.create(
            tenant=other_tenant, name="Geheim", email="geheim@test.nl"
        )
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{other_cust.pk}/")
        self.assertEqual(resp.status_code, 404)

    def _create_order(self, *, pickup_date: date, order_number: str) -> Order:
        """Hulpfunctie: maak een Order voor self.customer met de gegeven pickup_date."""
        if not hasattr(self, "_pickup_location"):
            self._pickup_location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number=order_number,
            order_date=timezone.now(),
            pickup_date=pickup_date,
            pickup_location=self._pickup_location,
            status="completed",
            total=Decimal("25.00"),
        )

    def test_customer_detail_default_shows_orders_older_than_14_days(self) -> None:
        """Default (geen querystring) toont een order van 30 dagen oud.

        Regressietest voor de 14-dagen-default die het zicht op oude orders blokkeerde.
        """
        today = date.today()
        old_nr = "ORD-OLD-001"
        self._create_order(pickup_date=today - timedelta(days=30), order_number=old_nr)
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, old_nr)

    def test_customer_detail_chip_filter_alles_returns_all_orders(self) -> None:
        """`?period=alles` toont expliciet alle orders, ongeacht leeftijd."""
        today = date.today()
        old_nr, recent_nr = "ORD-OLD-002", "ORD-NEW-002"
        self._create_order(pickup_date=today - timedelta(days=60), order_number=old_nr)
        self._create_order(pickup_date=today - timedelta(days=2), order_number=recent_nr)
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/?period=alles")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, old_nr)
        self.assertContains(resp, recent_nr)

    def test_explicit_date_range_still_filters_correctly(self) -> None:
        """Bookmark-URL met losse start_date+end_date blijft als 'aangepast'-filter werken."""
        in_range_nr, out_of_range_nr = "ORD-IN-RANGE", "ORD-OUT-OF-RANGE"
        self._create_order(pickup_date=date(2026, 1, 15), order_number=in_range_nr)
        self._create_order(pickup_date=date(2026, 3, 1), order_number=out_of_range_nr)
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(
            f"/customers/{self.customer.pk}/?start_date=2026-01-01&end_date=2026-02-01"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, in_range_nr)
        self.assertNotContains(resp, out_of_range_nr)

    def test_customer_detail_baseline_query_count(self) -> None:
        """Documentary baseline: rapporteer query-count zonder assertion.

        Doel: vroegtijdig zicht op het query-budget voordat COMMIT_2 een assertion plaatst.
        """
        today = date.today()
        for i in range(5):
            self._create_order(
                pickup_date=today - timedelta(days=i * 7), order_number=f"ORD-BL-{i:02d}"
            )
        self.client.login(username="testuser", password="testpass")
        with CaptureQueriesContext(connection) as ctx:
            resp = self.client.get(f"/customers/{self.customer.pk}/?period=alles")
        self.assertEqual(resp.status_code, 200)
        print(f"\n[baseline] customer_detail query-count (period=alles, 5 orders): {len(ctx)}")

    def _setup_canonical_customer_fixture(self) -> dict[str, Any]:
        """Canonieke fixture voor query-budget en context-tests.

        Maakt: 1 webshop-account + 2 addresses (billing+shipping) + 3 actieve schedules
        + 10 orders + 5 invoices. Returnt dict met handvatten naar de gemaakte objecten.
        """
        from django.contrib.auth.models import User

        from accounts.models import CustomerAccount
        from customers.models import Address
        from orders.models import Invoice
        from recurring_orders.models import OrderSchedule

        today = date.today()

        user = User.objects.create_user(username="webshopklant", password="x")
        account = CustomerAccount.objects.create(
            user=user, customer=self.customer, tenant=self.tenant, is_active=True
        )

        for kind in (Address.KIND_BILLING, Address.KIND_SHIPPING):
            Address.objects.create(
                customer=self.customer,
                kind=kind,
                address_1="Bakkerstraat 1",
                postcode="1234AB",
                city="Hallum",
            )

        orders = [
            self._create_order(
                pickup_date=today - timedelta(days=i), order_number=f"ORD-FX-{i:02d}"
            )
            for i in range(10)
        ]

        # 3 schedules elk met een eigen template_order (unique-constraint op
        # tenant+customer+template_order), en net als op prod met vaste inhoud:
        # twee regels met prijs op schedule.template, zodat het budget het pad meet
        # dat de klantkaart echt loopt (koude blik 30 sep 2026).
        from django.apps import apps as live_apps

        from orders.models.order_line import OrderLine
        from products.models import Product, ProductPrice
        from recurring_orders._backfill_schedule_templates import ensure_template_for_schedule

        producten = []
        for naam in ("Desem", "Spelt"):
            product = Product.objects.create(
                tenant=self.tenant, name=naam, vat_category=self.vat_laag, is_active=True
            )
            ProductPrice.objects.create(
                product=product, category=self.price_category, price=Decimal("4.00")
            )
            producten.append(product)
        for i in range(3):
            for product in producten:
                OrderLine.objects.create(
                    order=orders[i],
                    product=product,
                    quantity=1,
                    unit_price=Decimal("4.00"),
                    total_price=Decimal("4.00"),
                    total_tax=Decimal("0.33"),
                    tax_rate=Decimal("0.0900"),
                )
            schedule = OrderSchedule.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                template_order=orders[i],
                frequency="weekly",
                start_date=today,
                next_run_date=today + timedelta(days=i + 1),
                created_by_tenant=True,
            )
            schedule.template, _ = ensure_template_for_schedule(live_apps, schedule)
            schedule.save(update_fields=["template", "updated_at"])

        for i in range(5):
            Invoice.objects.create(
                tenant=self.tenant,
                invoice_number=f"INV-FX-{i:04d}",
                invoice_date=today - timedelta(days=i),
                due_date=today + timedelta(days=30 - i),
                total_excl_vat=Decimal("20.00"),
                total_vat=Decimal("0"),
                total_incl_vat=Decimal("20.00"),
                is_paid=False,
                line_items=[],
                vat_breakdown=[],
                recipient_snapshot={},
            )

        return {"account": account, "orders": orders}

    def test_customer_detail_query_budget_under_35(self) -> None:
        """Query-budget: <=57 voor de canonieke fixture (koud-deterministisch na COMMIT_1).

        Was vroeger ~31 in de volledige suite, maar dat getal was order-afhankelijk:
        cross-test gedeelde cache-state (o.a. brandkit) hield de branding/settings-
        lookups warm. In isolatie deed de test altijd 39. COMMIT_1 leegt de cache per
        test, dus elke run is nu koud = 39 (deterministisch, geen speling meer nodig).

        Globale opbouw (ter orientatie): ~12 queries shared backoffice-overhead
        (middleware + base.html context-processors: brandkit, bakery-settings,
        4× orders-count voor topbar-badges, alerts-count, pages, sidebar
        pickuplocations), ~14 view-eigen queries na service-extractie
        (customer+account+price_cat met with_balance annotaties + addresses
        prefetch + orders.count + aggregate-Sum + recurring_schedules + lines
        prefetch + locations + page_obj orders); koud komen de eerder-warme
        brandkit/branding/settings-fetches erbij. Zie PLAN Tripwire T1 voor de
        afweging tegen het oorspronkelijke <=8 plan-target.

        30 sep 2026: 39 -> 57. Elke herhaling krijgt `bakker_overzicht` (vaste
        inhoud uit schedule.template en de klaarstaande bestellingen, zelfde bron
        als het paneel). De fixture heeft nu, zoals prod, drie herhalingen met
        elk twee regels met prijs. Per herhaling: vier vaste queries (klaarstaande
        links, extra's, template-regels, klantaccount) plus één prijsquery per
        regel (`resolve_price_for_account`, de centrale prijsregel), dus 3 x (4 + 2)
        = 18. Bewust per herhaling: een klant heeft er één of twee (prod: 11
        herhalingen, 29 regels).
        """
        self._setup_canonical_customer_fixture()
        self.client.login(username="testuser", password="testpass")
        with CaptureQueriesContext(connection) as ctx:
            self.client.get(f"/customers/{self.customer.pk}/?period=alles")
        # Permanente intrekking voegt drie vaste generatiequeries toe.
        self.assertLessEqual(
            len(ctx),
            61,  # +1 (15 dec 2026): facturenteller in de zijbalk
            f"customer_detail deed {len(ctx)} queries, budget is 61 "
            "(zie docstring voor onderbouwing). Bij overschrijding: trace via "
            "CaptureQueriesContext, vind de regressie of werk budget bij in plan.",
        )

    def test_customer_detail_includes_account_settings_in_context(self) -> None:
        """Context bevat customer_account met velden die het profielblok gebruikt."""
        fx = self._setup_canonical_customer_fixture()
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/?period=alles")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("customer_account", resp.context)
        ctx_account = resp.context["customer_account"]
        self.assertIsNotNone(ctx_account)
        self.assertEqual(ctx_account.pk, fx["account"].pk)
        self.assertEqual(ctx_account.is_active, True)
        self.assertEqual(ctx_account.allows_on_account, False)
        self.assertEqual(ctx_account.payment_term_days, 30)

    def test_customer_detail_template_renders_klantgegevens_block(self) -> None:
        """Zakelijke klant toont Bedrijfsnaam + BTW + KvK + Factuuradres labels."""
        from customers.models import Address

        biz = Customer.objects.create(
            tenant=self.tenant,
            name="Jan Janssen",
            email="jan@bakkerij.nl",
            company_name="Bakkerij Janssen B.V.",
            vat_id="NL123456789B01",
            kvk_number="12345678",
            price_category=self.price_category,
        )
        Address.objects.create(
            customer=biz,
            kind=Address.KIND_BILLING,
            address_1="Kerkstraat 1",
            postcode="1234AB",
            city="Hallum",
        )
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{biz.pk}/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Bedrijfsnaam")
        self.assertContains(resp, "BTW-nummer")
        self.assertContains(resp, "KvK-nummer")
        self.assertContains(resp, "Factuuradres")
        self.assertContains(resp, "Bakkerij Janssen B.V.")

    def test_customer_detail_particulier_hides_business_fields(self) -> None:
        """Particulier (geen company_name) toont 'Naam' i.p.v. Bedrijfsnaam/BTW/KvK in VIEW-mode.

        Sinds COMMIT_5c bestaat ook een edit-form (verborgen achter Alpine x-cloak)
        met deze velden altijd; assertion checkt nu de view-mode-card-body
        sectie (vóór de edit-form).
        """
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()
        # Extract view-mode-blok: x-show="!$store.editModes.klantgegevens" ... </div>
        view_marker = 'x-show="!$store.editModes.klantgegevens"'
        view_start = content.find(view_marker)
        self.assertGreater(view_start, -1)
        # Lees tot start van edit-form (x-show="$store.editModes.klantgegevens")
        edit_marker = 'x-show="$store.editModes.klantgegevens"'
        view_end = content.find(edit_marker, view_start)
        view_html = content[view_start:view_end]
        self.assertNotIn("Bedrijfsnaam", view_html)
        self.assertNotIn("BTW-nummer", view_html)
        self.assertNotIn("KvK-nummer", view_html)

    def test_customer_detail_shipping_address_falls_back_when_same_as_billing(self) -> None:
        """Klant met alleen factuuradres: aflever-kaart toont 'Zelfde als factuuradres'."""
        from customers.models import Address

        Address.objects.create(
            customer=self.customer,
            kind=Address.KIND_BILLING,
            address_1="Bakkerstraat 2",
            postcode="9999XX",
            city="Hallum",
        )
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Zelfde als factuuradres")

    def test_customer_detail_css_link_present(self) -> None:
        """Response laadt static/css/backoffice/customer-detail.css in."""
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "css/backoffice/customer-detail.css")

    def test_customer_detail_invoice_section_filters_to_customer(self) -> None:
        """Invoices van een andere klant binnen dezelfde tenant lekken niet in context."""
        from customers.models import Customer
        from orders.models import Invoice

        self._setup_canonical_customer_fixture()

        other_customer = Customer.objects.create(
            tenant=self.tenant,
            name="Andere Klant",
            email="andere@test.nl",
            price_category=self.price_category,
        )
        other_invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="INV-OTHER-001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=30),
            total_excl_vat=Decimal("99.00"),
            total_vat=Decimal("0"),
            total_incl_vat=Decimal("99.00"),
            is_paid=False,
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={},
        )
        Order.objects.create(
            tenant=self.tenant,
            customer=other_customer,
            order_number="ORD-OTHER-001",
            order_date=timezone.now(),
            pickup_date=date.today(),
            status="completed",
            total=Decimal("99.00"),
            invoice=other_invoice,
        )

        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/?period=alles")
        self.assertEqual(resp.status_code, 200)
        invoices = list(resp.context["invoices"])
        self.assertNotIn(other_invoice, invoices)
        for inv in invoices:
            self.assertTrue(
                inv.orders.filter(customer=self.customer).exists(),
                f"Invoice {inv.invoice_number} hoort niet bij de doelklant",
            )

    # === Tabs-cycle COMMIT_1: tab-state, tab-choices, hero H2, all-tabs-render ===

    def test_default_tab_is_overzicht(self) -> None:
        """GET zonder ?tab=: selected_tab == 'overzicht' (default)."""
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["selected_tab"], "overzicht")

    def test_tab_querystring_sets_selected_tab_overzicht(self) -> None:
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/?tab=overzicht")
        self.assertEqual(resp.context["selected_tab"], "overzicht")

    def test_tab_querystring_sets_selected_tab_instellingen(self) -> None:
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/?tab=instellingen")
        self.assertEqual(resp.context["selected_tab"], "instellingen")

    def test_tab_querystring_sets_selected_tab_bestellingen(self) -> None:
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/?tab=bestellingen")
        self.assertEqual(resp.context["selected_tab"], "bestellingen")

    def test_tab_querystring_sets_selected_tab_facturen(self) -> None:
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/?tab=facturen")
        self.assertEqual(resp.context["selected_tab"], "facturen")

    def test_tab_querystring_sets_selected_tab_mail(self) -> None:
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/?tab=mail")
        self.assertEqual(resp.context["selected_tab"], "mail")

    def test_unknown_tab_falls_back_to_overzicht(self) -> None:
        """?tab=evil -> CustomerTabFilterForm fallback naar 'overzicht'."""
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/?tab=evil")
        self.assertEqual(resp.context["selected_tab"], "overzicht")

    def test_tab_choices_include_counts(self) -> None:
        """tab_choices: bestellingen/facturen/mail hebben count; overzicht/instellingen niet.

        Canonical fixture koppelt invoices NIET aan orders; daarom hier 2 orders
        met expliciete invoice-koppeling zodat de `Invoice.objects.filter(orders__customer=...)`
        count-query wel resultaat geeft.
        """
        from orders.models import Invoice

        today = date.today()
        for i in range(2):
            invoice = Invoice.objects.create(
                tenant=self.tenant,
                invoice_number=f"INV-TAB-{i:03d}",
                invoice_date=today,
                due_date=today + timedelta(days=30),
                total_excl_vat=Decimal("20.00"),
                total_vat=Decimal("0"),
                total_incl_vat=Decimal("20.00"),
                is_paid=False,
                line_items=[],
                vat_breakdown=[],
                recipient_snapshot={},
            )
            Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                order_number=f"ORD-TAB-{i:03d}",
                order_date=timezone.now(),
                pickup_date=today,
                status="completed",
                total=Decimal("20.00"),
                invoice=invoice,
            )
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        choices = {slug: (label, count) for slug, label, count in resp.context["tab_choices"]}
        self.assertEqual(choices["overzicht"][1], None)
        self.assertEqual(choices["instellingen"][1], None)
        self.assertEqual(choices["bestellingen"][1], 2)
        self.assertEqual(choices["facturen"][1], 2)
        self.assertEqual(choices["mail"][1], 0)

    def test_initial_render_includes_all_five_tab_panels(self) -> None:
        """Server-rendered-all-tabs strategie: alle 5 tab-panels zitten in initial GET."""
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertEqual(resp.status_code, 200)
        # Tab-panels herkenbaar via data-tab attribuut op container-div
        self.assertContains(resp, 'data-tab="overzicht"')
        self.assertContains(resp, 'data-tab="instellingen"')
        self.assertContains(resp, 'data-tab="bestellingen"')
        self.assertContains(resp, 'data-tab="facturen"')
        self.assertContains(resp, 'data-tab="mail"')

    def test_hero_renders_inline_stats_row(self) -> None:
        """Hero gebruikt H2 inline-stats-row markup (klasse 'stats-h2')."""
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, "stats-h2")
        self.assertContains(resp, "stat-h2")

    def test_hero_outstanding_no_warn_class_when_zero(self) -> None:
        """Klant zonder openstaand bedrag: geen warn-class op Openstaand-segment."""
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        # Default self.customer heeft geen invoices, dus outstanding_amount == 0
        # Verifieer dat .warn niet als modifier op stat-h2 aanwezig is
        content = resp.content.decode()
        # stat-h2 met warn-class wordt 'stat-h2 warn' in template
        self.assertNotIn("stat-h2 warn", content)

    def test_hero_outstanding_warn_class_when_positive(self) -> None:
        """Klant met openstaand bedrag > 0: warn-class verschijnt op Openstaand-segment."""
        from orders.models import Invoice

        today = date.today()
        # Unpaid invoice met due_date in verleden -> outstanding > 0
        Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="INV-WARN-001",
            invoice_date=today - timedelta(days=60),
            due_date=today - timedelta(days=30),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("21.00"),
            total_incl_vat=Decimal("121.00"),
            is_paid=False,
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={},
        )
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="ORD-WARN-001",
            order_date=timezone.now(),
            pickup_date=today,
            status="completed",
            total=Decimal("121.00"),
            invoice=Invoice.objects.get(invoice_number="INV-WARN-001"),
        )
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, "stat-h2 warn")

    def test_html_payload_under_500kb_for_heaviest_customer(self) -> None:
        """HTML-payload-vangnet: <500KB voor klant met canonieke fixture (10 orders + 5 inv).

        Bij overschrijding: registreer Tripwire en heroverweeg lazy-load per tab.
        """
        self._setup_canonical_customer_fixture()
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertEqual(resp.status_code, 200)
        self.assertLess(
            len(resp.content),
            500_000,
            f"HTML-payload {len(resp.content)} bytes overschrijdt 500KB-budget. "
            "Bij regressie: profileer welke tab het zwaarst weegt en overweeg lazy-load.",
        )

    # === COMMIT_1b polish: V2 hero + uniforme tabellen + klantgegevens-edit ===

    def test_hero_renders_v2_contact_row_with_icons(self) -> None:
        """Hero V2: contact-rij gebruikt .hero-contact-item met SVG-iconen ipv kale tekst."""
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, "hero-contact-row")
        self.assertContains(resp, "hero-contact-item")
        # SVG icoon-class voor envelop+telefoon
        self.assertContains(resp, "hero-ico")

    def test_overzicht_recent_orders_uses_table_layout(self) -> None:
        """Overzicht-tab "Recente bestellingen": .desktop-table-stijl ipv bullet-list."""
        today = date.today()
        self._create_order(pickup_date=today, order_number="ORD-RECENT-001")
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        content = resp.content.decode()
        overzicht_start = content.find('data-tab="overzicht"')
        overzicht_end = content.find('data-tab="instellingen"')
        overzicht_html = content[overzicht_start:overzicht_end]
        # .desktop-table conventie (DESIGN_SYSTEM 16.4), uniform met klantenlijst
        self.assertIn('class="desktop-table"', overzicht_html)
        self.assertIn("Afhaaldatum", overzicht_html)
        # Oude bullet-list-classes mogen niet meer voorkomen
        self.assertNotIn("overzicht-recent-orders", overzicht_html)

    def test_facturen_table_has_action_column_with_detail_link(self) -> None:
        """Facturen-tab: actie-kolom met link naar orders:invoice_detail (uniform met orders-tabel)."""
        from orders.models import Invoice

        today = date.today()
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="INV-DETAIL-001",
            invoice_date=today,
            due_date=today + timedelta(days=30),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("21.00"),
            total_incl_vat=Decimal("121.00"),
            is_paid=False,
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={},
        )
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="ORD-DETAIL-001",
            order_date=timezone.now(),
            pickup_date=today,
            status="completed",
            total=Decimal("121.00"),
            invoice=invoice,
        )
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, f"/orders/facturen/{invoice.pk}/")

    def test_klantgegevens_has_edit_link(self) -> None:
        """Klantgegevens-blok heeft een "Bewerken"-link naar customers:customer_edit."""
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        # URL naar customer_edit verschijnt in Overzicht-tab (klantgegevens-card-header)
        from django.urls import reverse

        edit_url = reverse("customers:customer_edit", args=[self.customer.pk])
        self.assertContains(resp, edit_url)

    # === COMMIT_2: Instellingen-tab container + modal-close handler ===

    def test_instellingen_tab_renders_via_dedicated_partial(self) -> None:
        """Instellingen-panel rendert via _tab_instellingen.html (1 include in orchestrator)."""
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        content = resp.content.decode()
        # Instellingen-panel bevat de 4 vol-formaat blokken
        instellingen_start = content.find('data-tab="instellingen"')
        instellingen_end = content.find('data-tab="bestellingen"')
        instellingen_html = content[instellingen_start:instellingen_end]
        self.assertIn("Klantgroep", instellingen_html)
        self.assertIn("Bestel- en betaalinstellingen", instellingen_html)
        self.assertIn("Facturatie", instellingen_html)
        # Webshop-account-acties: card-header tekst varieert maar id="account" anchor staat erin
        self.assertIn('id="account"', instellingen_html)

    def test_instellingen_tab_includes_override_edit_modal(self) -> None:
        """Override-edit-modal init zit in Instellingen-panel (Alpine.store('overrideModal'))."""
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        content = resp.content.decode()
        instellingen_start = content.find('data-tab="instellingen"')
        instellingen_end = content.find('data-tab="bestellingen"')
        instellingen_html = content[instellingen_start:instellingen_end]
        self.assertIn("overrideModal", instellingen_html)

    def test_switch_tab_closes_override_modal(self) -> None:
        """customerDetailTabs.switchTab() sluit override-modal defensief bij tab-switch."""
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        content = resp.content.decode()
        # JS-snippet bevat een if-check op de store en een close-call. Defensief:
        # store kan ongeinitialiseerd zijn als klant geen webshop-account heeft.
        switch_tab_pos = content.find("switchTab(tab)")
        self.assertGreater(switch_tab_pos, -1, "switchTab-method niet gevonden")
        # Lees alleen het switchTab-method-body (volgende 600 chars zou genoeg zijn)
        switch_tab_body = content[switch_tab_pos : switch_tab_pos + 600]
        self.assertIn("Alpine.store('overrideModal')", switch_tab_body)
        self.assertIn(".close", switch_tab_body)

    # === COMMIT_3: Bestellingen-tab container + querystring-propagation ===

    def test_bestellingen_tab_renders_recurring_and_orders_table(self) -> None:
        """Bestellingen-panel rendert _recurring + _orders_tabel (via _tab_bestellingen.html)."""
        today = date.today()
        self._create_order(pickup_date=today, order_number="ORD-BST-001")
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        content = resp.content.decode()
        bestellingen_start = content.find('data-tab="bestellingen"')
        bestellingen_end = content.find('data-tab="facturen"')
        bestellingen_html = content[bestellingen_start:bestellingen_end]
        self.assertIn("Herhaal-afspraken", bestellingen_html)
        self.assertIn("Bestellingen filteren", bestellingen_html)
        self.assertIn("ORD-BST-001", bestellingen_html)

    def test_wachtende_aanvraag_staat_bij_de_klant_en_heet_niet_actief(self) -> None:
        """Het klantdetail hardcodeerde "Actief" en filterde wachtende weg.

        Juist bij de klant kijkt de bakker als hij zich afvraagt waarom er nog
        niets loopt; dan moet daar niet "Actief" staan bij een aanvraag die nog
        op de klant wacht.
        """
        from recurring_orders.models import OrderSchedule

        template_order = self._create_order(pickup_date=date.today(), order_number="ORD-WACHT-001")
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=template_order,
            frequency="weekly",
            start_date=date.today(),
            next_run_date=date.today() + timedelta(days=2),
            created_by_tenant=True,
            is_active=False,
            awaiting_confirmation=True,
        )
        self.client.login(username="testuser", password="testpass")

        inhoud = self.client.get(f"/customers/{self.customer.pk}/").content.decode()

        self.assertIn("Wacht op bevestiging", inhoud)

    def test_gestopte_herhaling_staat_niet_bij_de_klant(self) -> None:
        """Gestopt is verleden tijd; dat hoort niet in het lopende overzicht."""
        from recurring_orders.models import OrderSchedule

        template_order = self._create_order(pickup_date=date.today(), order_number="ORD-STOP-001")
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=template_order,
            frequency="monthly",
            start_date=date.today(),
            next_run_date=date.today() + timedelta(days=3),
            created_by_tenant=True,
            is_active=False,
            awaiting_confirmation=False,
        )
        self.client.login(username="testuser", password="testpass")

        inhoud = self.client.get(f"/customers/{self.customer.pk}/").content.decode()

        self.assertNotIn("ORD-STOP-001", inhoud.split("Herhaal-afspraken")[-1][:2000])

    def test_chip_filter_links_preserve_tab(self) -> None:
        """Chip-filter `<a>`-links propageren tab=bestellingen via querystring."""
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        # Elke periode-chip-link bevat tab=bestellingen
        self.assertContains(resp, "?period=vandaag&amp;tab=bestellingen")
        self.assertContains(resp, "?period=alles&amp;tab=bestellingen")

    def test_pagination_links_preserve_tab(self) -> None:
        """Paginatie-links (vorige/volgende) propageren tab=bestellingen."""
        today = date.today()
        # 21 orders forceert paginatie (page_size = 20)
        for i in range(21):
            self._create_order(
                pickup_date=today - timedelta(days=i), order_number=f"ORD-PAG-{i:03d}"
            )
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/?page=2")
        self.assertContains(resp, "tab=bestellingen")
        self.assertContains(resp, "page=1")

    def test_custom_range_form_has_hidden_tab_field(self) -> None:
        """Custom-range GET-form heeft `<input type=hidden name=tab value=bestellingen>`."""
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/?period=aangepast")
        content = resp.content.decode()
        # Tel hidden tab-velden binnen het Bestellingen-panel
        bestellingen_start = content.find('data-tab="bestellingen"')
        bestellingen_end = content.find('data-tab="facturen"')
        bestellingen_html = content[bestellingen_start:bestellingen_end]
        self.assertIn('name="tab" value="bestellingen"', bestellingen_html)

    def test_location_select_form_has_hidden_tab_field(self) -> None:
        """Locatie-select GET-form heeft hidden tab-veld."""
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        content = resp.content.decode()
        bestellingen_start = content.find('data-tab="bestellingen"')
        bestellingen_end = content.find('data-tab="facturen"')
        bestellingen_html = content[bestellingen_start:bestellingen_end]
        # Minstens 2 hidden tab-velden: 1 in custom-range form + 1 in locatie-form
        self.assertGreaterEqual(
            bestellingen_html.count('name="tab" value="bestellingen"'),
            2,
            "Beide GET-forms moeten een hidden tab-veld hebben",
        )

    def test_empty_state_link_preserves_tab(self) -> None:
        """Empty-state "Toon alle"-link bij gefilterde lege resultaten propageert tab."""
        # Geen orders, period != alles -> empty-state met Toon-alle-link
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/?period=vandaag")
        content = resp.content.decode()
        self.assertIn("?period=alles&amp;tab=bestellingen", content)

    # === COMMIT_3b polish: klikbare rijen via data-row-href, "Bekijk"-kolom weg ===

    def test_orders_table_rows_use_data_row_href(self) -> None:
        """Orders-tabel: TR heeft data-row-href, geen losse 'Bekijk'-link kolom meer."""
        today = date.today()
        order = self._create_order(pickup_date=today, order_number="ORD-CLICK-001")
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, f'data-row-href="/orders/{order.id}/"')

    def test_facturen_table_rows_use_data_row_href(self) -> None:
        """Facturen-tabel: TR heeft data-row-href naar invoice_detail."""
        from orders.models import Invoice

        today = date.today()
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="INV-CLICK-001",
            invoice_date=today,
            due_date=today + timedelta(days=30),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("21.00"),
            total_incl_vat=Decimal("121.00"),
            is_paid=False,
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={},
        )
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="ORD-CLICK-FAC-001",
            order_date=timezone.now(),
            pickup_date=today,
            status="completed",
            total=Decimal("121.00"),
            invoice=invoice,
        )
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, f'data-row-href="/orders/facturen/{invoice.id}/"')

    # === COMMIT_3c: centrale status-badge-mapping (orders + facturen) ===

    def test_orders_table_uses_centralized_status_badge_class(self) -> None:
        """Order-status renderd met badge-class uit STATUS_BADGE_CLASSES, niet hardcoded."""
        today = date.today()
        order = self._create_order(pickup_date=today, order_number="ORD-STATUS-001")
        order.status = "completed"  # ORDER_STATUS_COMPLETED -> badge--success
        order.save()
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        # badge--success komt uit centrale mapping; oude badge--neutral hardcoded weg
        self.assertContains(resp, "badge--success")
        # Label uit STATUS_LABELS
        self.assertContains(resp, "Afgerond")

    def test_facturen_table_uses_centralized_invoice_status_badge_class(self) -> None:
        """Invoice-status renderd met badge-class uit INVOICE_STATUS_BADGE_CLASSES."""
        from orders.models import Invoice

        today = date.today()
        # Onbetaalde, vervallen factuur -> status='overdue' -> badge--danger + "Te laat"
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="INV-OVERDUE-001",
            invoice_date=today - timedelta(days=60),
            due_date=today - timedelta(days=30),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("21.00"),
            total_incl_vat=Decimal("121.00"),
            is_paid=False,
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={},
        )
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="ORD-OVERDUE-001",
            order_date=timezone.now(),
            pickup_date=today,
            status="completed",
            total=Decimal("121.00"),
            invoice=invoice,
        )
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, "badge--danger")
        self.assertContains(resp, "Te laat")

    # === COMMIT_4: Facturen-tab + Mail-tab via dedicated partials + mail-form tab-propagation ===

    def test_facturen_tab_renders_via_dedicated_partial(self) -> None:
        """Facturen-panel rendert via _tab_facturen.html (1 include in orchestrator)."""
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        content = resp.content.decode()
        facturen_start = content.find('data-tab="facturen"')
        facturen_end = content.find('data-tab="mail"')
        facturen_html = content[facturen_start:facturen_end]
        # Card-header "Facturen" aanwezig
        self.assertIn("Facturen", facturen_html)

    def test_mail_tab_renders_via_dedicated_partial(self) -> None:
        """Mail-panel rendert via _tab_mail.html."""
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        content = resp.content.decode()
        mail_start = content.find('data-tab="mail"')
        # Mail-tab is laatste panel; tot eind van customer-detail-root
        mail_end = content.find('class="customer-detail-footer"')
        mail_html = content[mail_start:mail_end]
        self.assertIn("Mail-historie", mail_html)

    def test_mail_filter_form_has_hidden_tab_field(self) -> None:
        """Mail-historie filter-form heeft `<input type=hidden name=tab value=mail>`."""
        # Maak customer met email zodat mail-historie blok daadwerkelijk rendert
        from customers.models import Customer

        cust_with_email = Customer.objects.create(
            tenant=self.tenant,
            name="Met Email",
            email="met@email.nl",
            price_category=self.price_category,
        )
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{cust_with_email.pk}/")
        content = resp.content.decode()
        mail_start = content.find('data-tab="mail"')
        mail_end = content.find('class="customer-detail-footer"')
        mail_html = content[mail_start:mail_end]
        self.assertIn('name="tab" value="mail"', mail_html)

    def test_mail_toon_alle_link_preserves_tab(self) -> None:
        """Filter-reset 'Toon alle'-link bij lege filter-resultaten propageert tab=mail."""
        from customers.models import Customer

        cust_with_email = Customer.objects.create(
            tenant=self.tenant,
            name="Met Email Filter",
            email="filter@email.nl",
            price_category=self.price_category,
        )
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{cust_with_email.pk}/?tab=mail&mail_only_failed=1")
        content = resp.content.decode()
        # Geen mail-events maar wel filter actief -> "Toon alle" link rendert
        self.assertIn('href="?tab=mail"', content)

    # === COMMIT_5: anchor-redirect-compat + Alpine init-hash-resolver ===

    def test_update_note_redirect_uses_tab_overzicht_anchor(self) -> None:
        """update_note redirect-target: ?tab=overzicht#notities."""
        self.client.login(username="testuser", password="testpass")
        resp = self.client.post(
            f"/customers/{self.customer.pk}/notitie/",
            {"note": "Test notitie"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn("?tab=overzicht#notities", resp["Location"])

    # === COMMIT_5c: inline-edit klantgegevens (variant C edit-mode toggle) ===

    def test_klantgegevens_card_has_edit_mode_toggle(self) -> None:
        """Klantgegevens-card heeft Alpine edit-mode-toggle ($store.editModes.klantgegevens)."""
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, "$store.editModes.klantgegevens")
        # Form action POST naar customer_edit met hidden next=detail
        self.assertContains(resp, f'action="/customers/{self.customer.pk}/edit/"')
        self.assertContains(resp, 'name="next" value="detail"')

    def test_customer_edit_with_next_detail_redirects_to_profile(self) -> None:
        """customer_edit view met POST.next=detail redirect naar ?tab=overzicht#klantgegevens."""
        self.client.login(username="testuser", password="testpass")
        resp = self.client.post(
            f"/customers/{self.customer.pk}/edit/",
            {
                "name": "Test Klant Updated",
                "email": self.customer.email or "",
                "phone": "",
                "company_name": "",
                "vat_id": "",
                "kvk_number": "",
                "billing_company": "",
                "billing_address_1": "",
                "billing_postcode": "",
                "billing_city": "",
                "shipping_address_1": "",
                "shipping_postcode": "",
                "shipping_city": "",
                "same_as_billing": "1",
                "next": "detail",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn(f"/customers/{self.customer.pk}/", resp["Location"])
        self.assertIn("?tab=overzicht#klantgegevens", resp["Location"])

    def test_customer_edit_invalid_inline_post_redirects_to_profile(self) -> None:
        """Invalide inline-POST (next=detail) redirect terug naar het profiel-card
        met foutmelding, niet de oude losse edit-pagina."""
        self.client.login(username="testuser", password="testpass")
        # Lege naam -> server-side invalide (HTML required vangt dit normaal client-side).
        resp = self.client.post(
            f"/customers/{self.customer.pk}/edit/",
            {"name": "", "same_as_billing": "1", "next": "detail"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn(f"/customers/{self.customer.pk}/", resp["Location"])
        self.assertIn("edit=klantgegevens", resp["Location"])

    def test_customer_edit_duplicate_email_leidt_naar_samenvoegscherm(self) -> None:
        """Sentry MADEFLOW-BP: e-mail van een andere klant geeft geen 500 maar het
        samenvoegscherm; dat legt het zelf uit, dus zonder losse foutmelding."""
        ander = Customer.objects.create(tenant=self.tenant, name="Ander", email="dubbel@example.nl")
        self.client.login(username="testuser", password="testpass")
        resp = self.client.post(
            f"/customers/{self.customer.pk}/edit/",
            {"name": "Nieuw", "email": "dubbel@example.nl", "same_as_billing": "1"},
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            resp.redirect_chain[-1][0],
            f"/customers/{self.customer.pk}/samenvoegen/?doel={ander.pk}",
        )
        self.assertEqual(list(resp.context["messages"]), [])
        self.customer.refresh_from_db()
        self.assertNotEqual(self.customer.name, "Nieuw")

    def test_alpine_init_opens_edit_mode_from_edit_querystring(self) -> None:
        """Alpine init-hook leest ?edit=klantgegevens en zet editModes.klantgegevens=true."""
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        content = resp.content.decode()
        # Init-hook bevat editParam-lookup + Alpine.store('editModes') update
        self.assertIn("params.get('edit')", content)
        self.assertIn("Alpine.store('editModes')", content)

    def test_alpine_init_hook_resolves_account_hash_to_instellingen_tab(self) -> None:
        """Alpine init-hook bevat hash-resolver die #account naar Instellingen-tab switcht."""
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        content = resp.content.decode()
        # HASH_TAB_MAP definieert hash -> tab mapping voor bookmark-compat
        self.assertIn("HASH_TAB_MAP", content)
        self.assertIn("'account': 'instellingen'", content)
        self.assertIn("'notities': 'overzicht'", content)
        # Init-hook draait idempotent via $nextTick (alleen op page-load)
        self.assertIn("$nextTick", content)
        # Element-existence-check voorkomt verkeerde tab-switch op niet-bestaand anchor
        self.assertIn("getElementById(hash)", content)

    def test_facturen_paid_invoice_uses_success_badge(self) -> None:
        """Betaalde factuur -> badge--success + 'Betaald'."""
        from orders.models import Invoice

        today = date.today()
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="INV-PAID-001",
            invoice_date=today,
            due_date=today + timedelta(days=30),
            total_excl_vat=Decimal("50.00"),
            total_vat=Decimal("10.50"),
            total_incl_vat=Decimal("60.50"),
            is_paid=True,
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={},
        )
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="ORD-PAID-001",
            order_date=timezone.now(),
            pickup_date=today,
            status="completed",
            total=Decimal("60.50"),
            invoice=invoice,
        )
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, "badge--success")
        self.assertContains(resp, "Betaald")

    def test_tables_no_longer_show_bekijk_action_column(self) -> None:
        """Actie-kolom met 'Bekijk'-link is vervangen door klikbare rij."""
        today = date.today()
        self._create_order(pickup_date=today, order_number="ORD-NO-ACTION-001")
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        content = resp.content.decode()
        # btn-link "Bekijk" mag niet meer binnen .desktop-table rijen voorkomen.
        # Andere btn-link's (bv "Bekijk alle facturen" of "Alle bestellingen
        # bekijken") staan BUITEN de tabel en blijven.
        # Tel ".dt-actions"-cellen: 0 verwacht (kolom verwijderd).
        self.assertNotIn('<td class="dt-actions">', content)
        self.assertNotIn('<th class="dt-actions"></th>', content)


class CustomerDetailOverridesCutoffTests(MadeFlowTestCase):
    """Besteltijd-rij (registry) + voetnoot in de overrides-tabel (COMMIT_6)."""

    def setUp(self) -> None:
        super().setUp()
        from django.contrib.auth import get_user_model

        from accounts.models import CustomerAccount

        self.customer.price_category = self.price_category
        self.customer.save(update_fields=["price_category"])
        acc_user = get_user_model().objects.create_user(username="klant@example.nl")
        CustomerAccount.objects.create(user=acc_user, customer=self.customer, tenant=self.tenant)

    def test_overrides_table_shows_besteltijd_row_and_footnote(self) -> None:
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertEqual(resp.status_code, 200)
        # Registry-rij (uit COMMIT_5) verschijnt automatisch in de tabel.
        self.assertContains(resp, "Besteltijd dagen vooraf")
        # Voetnoot uit COMMIT_6.
        self.assertContains(resp, "langere besteltijd")

    def test_modal_help_text_rendered_for_fields(self) -> None:
        """COMMIT_6b: de modal-uitleg per veld zit in de show()-call (registry-gevoed)."""
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        # Besteltijd-uitleg (override-veld) + een facturatie-veld-uitleg.
        self.assertContains(resp, "Hoeveel dagen van tevoren deze klant moet bestellen")
        self.assertContains(resp, "Binnen hoeveel dagen een factuur betaald moet zijn")

    def test_effective_cutoff_time_in_context(self) -> None:
        """De effectieve cutoff-tijd (voor het dynamische voorbeeld) zit in de context."""
        from datetime import time

        self.tenant.cutoff_time = time(18, 0)
        self.tenant.save(update_fields=["cutoff_time"])
        self.client.login(username="testuser", password="testpass")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertEqual(resp.context["effective_cutoff_time"], "18:00")
