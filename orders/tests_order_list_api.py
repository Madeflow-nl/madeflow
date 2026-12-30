"""Tests for order list JSON API specifics (split indicators, query budget).

Apart van tests_order_list.py om bestand-grootte onder default 400 te
houden (architecture baseline). De algemene sort/filter/tab tests blijven
daar; deze file dekt de split-context velden uit COMMIT_8c en de
query-baseline.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant
from customers.models import Customer
from orders.models import Invoice, Order, OrderLine, PickupLocation
from orders.tests_order_list import OrderListTestBase
from products.models import PriceCategory, Product
from recurring_orders.models import OrderSchedule, ScheduleOrderLink


class OrderListApiSplitIndicatorsTests(OrderListTestBase):
    """COMMIT_8c: backend levert split_parent_id, split_index, split_total."""

    def _create_child(self, parent: Order) -> Order:
        return parent.__class__.objects.create(
            tenant=parent.tenant,
            customer=parent.customer,
            split_parent=parent,
            status="pending",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            total=Decimal("10.00"),
        )

    def test_api_split_indicators_present_on_children(self) -> None:
        """Child-rows krijgen split_index + split_total (1/2, 2/2)."""
        parent = self._create_order(is_split_parent=True)
        child1 = self._create_child(parent)
        child2 = self._create_child(parent)

        data = self._api_get({"show_all": "true"})
        items_by_id = {item["id"]: item for item in data["items"]}

        self.assertIn(child1.id, items_by_id)
        self.assertEqual(items_by_id[child1.id]["split_parent_id"], parent.id)
        self.assertEqual(items_by_id[child1.id]["split_total"], 2)
        self.assertIn(items_by_id[child1.id]["split_index"], (1, 2))
        self.assertEqual(items_by_id[child2.id]["split_total"], 2)


class OrderListApiQueryBudgetTests(OrderListTestBase):
    """COMMIT_8 spec: query-baseline borging.

    5 orders waarvan 1 gesplitst met 3 children. assertNumQueries vangt
    regressies (extra select_related, vergeten prefetch_related) voordat
    ze in prod landen.
    """

    def test_query_count_baseline(self) -> None:
        # 4 regular + 1 split parent met 3 children (parent wordt
        # uitgefilterd door view, children blijven in de lijst).
        for _ in range(4):
            self._create_order()
        parent = self._create_order(is_split_parent=True)
        for _ in range(3):
            Order.objects.create(
                tenant=parent.tenant,
                customer=parent.customer,
                split_parent=parent,
                status="pending",
                order_date=timezone.now(),
                pickup_date=timezone.localdate(),
                total=Decimal("10.00"),
            )

        # Baseline observed bij het schrijven van deze test. Stijgt hij?
        # Onderzoek waarom (nieuwe select_related, vergeten prefetch,
        # serializer-loop die per item iets ophaalt). Bewuste stijging =
        # in dezelfde commit baseline bijwerken + rationale in commit-msg.
        # 13 -> 15: twee onafhankelijke +1's na de feature-kassa merge:
        # (a) voltooi-herinnering-teller count_for_tenant (los venster-onafhankelijk),
        # (b) prefetch_related("payments") voor de betaal-status-badge (COMMIT_5).
        # 15 -> 16: heen-zending-prefetch voor de verzendstap per rij (verzendflow
        # COMMIT_09): 1 begrensde prefetch voor de hele pagina, geen N+1.
        # Permanente intrekking: drie vaste generatiequeries, onafhankelijk van aantallen.
        with self.assertNumQueries(19):
            self._api_get({"show_all": "true"})


class OrderListApiPaymentStatusTests(OrderListTestBase):
    """COMMIT_5: betaal-status-badge per rij (betaald vs nog te betalen)."""

    def test_payment_status_paid_and_unpaid(self) -> None:
        paid = self._create_order(payment_method="contant")
        unpaid = self._create_order(payment_method="cod")

        data = self._api_get({"show_all": "true"})
        by_id = {item["id"]: item for item in data["items"]}

        self.assertTrue(by_id[paid.id]["payment_paid"])
        self.assertEqual(by_id[paid.id]["payment_label"], "Betaald")
        self.assertEqual(by_id[paid.id]["payment_badge"], "success")

        self.assertFalse(by_id[unpaid.id]["payment_paid"])
        self.assertEqual(by_id[unpaid.id]["payment_label"], "Nog te betalen")
        self.assertEqual(by_id[unpaid.id]["payment_badge"], "warning")
        self.assertTrue(by_id[unpaid.id]["payment_outstanding"])

    def test_is_on_account_flag(self) -> None:
        # Expliciete vlag voor de kassa-afhaal-UI: alleen on_account is True.
        on_account = self._create_order(payment_method="on_account")
        cod = self._create_order(payment_method="cod")

        data = self._api_get({"show_all": "true"})
        by_id = {item["id"]: item for item in data["items"]}

        self.assertTrue(by_id[on_account.id]["is_on_account"])
        self.assertFalse(by_id[cod.id]["is_on_account"])

    def test_is_invoiced_flag(self) -> None:
        # Kassa-afhaal: extra's bij een gefactureerde order worden een losse bon.
        today = timezone.localdate()
        gefactureerd = self._create_order(payment_method="mollie")
        gefactureerd.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="KRS-TEST-0111",
            invoice_date=today,
            due_date=today,
            total_excl_vat=Decimal("12.84"),
            total_vat=Decimal("1.16"),
            total_incl_vat=Decimal("14.00"),
            recipient_snapshot={"person": "Annemiek"},
        )
        gefactureerd.save(update_fields=["invoice"])
        los = self._create_order(payment_method="mollie")

        data = self._api_get({"show_all": "true"})
        by_id = {item["id"]: item for item in data["items"]}

        self.assertTrue(by_id[gefactureerd.id]["is_invoiced"])
        self.assertFalse(by_id[los.id]["is_invoiced"])


class OrderListApiVandaagAfhalenTests(OrderListTestBase):
    """COMMIT_5: filter "vandaag af te halen" (gesloten enum)."""

    def test_filter_only_today_pickups(self) -> None:
        from datetime import timedelta

        today = timezone.localdate()
        pickup_today = self._create_order(pickup_date=today)
        self._create_order(pickup_date=today + timedelta(days=3))
        self._create_order(fulfilment_type="delivery", pickup_date=None, delivery_date=today)

        data = self._api_get({"filter": "vandaag_afhalen", "show_all": "true"})
        ids = {item["id"] for item in data["items"]}

        self.assertEqual(ids, {pickup_today.id})

    def test_unknown_filter_ignored(self) -> None:
        self._create_order()
        data = self._api_get({"filter": "bestaat_niet", "show_all": "true"})
        # Onbekende filter = genegeerd, geen crash, lijst gewoon gevuld.
        self.assertGreaterEqual(len(data["items"]), 1)


class OrderListApiCodReadyOverdueTests(OrderListTestBase):
    """Voltooi-herinnering-filter (cod_ready_overdue) negeert het datumvenster.

    Regressie: de teller (pickup_reminder.count_for_tenant) is venster-
    onafhankelijk, maar de lijst-query erfde het standaard week-venster
    [vandaag..zondag]. Een contante order met afhaaldag in het verleden viel
    dan uit de lijst terwijl de balk (teller > 0) bleef staan; klikken toonde
    niks. De filter kijkt per definitie naar het verleden (afhaaldag voorbij),
    dus moet het venster overslaan (net als period=all).
    """

    def _overdue_cod_order(self) -> Order:
        past = timezone.localdate() - timedelta(days=8)
        return self._create_order(payment_method="cod", status="ready_pickup", pickup_date=past)

    def test_overdue_cod_order_outside_window_shown_by_filter(self) -> None:
        order = self._overdue_cod_order()

        # Zonder filter valt de order (verleden) buiten het week-venster.
        default_ids = {item["id"] for item in self._api_get()["items"]}
        self.assertNotIn(order.id, default_ids)

        # Met de voltooi-herinnering-filter is het venster genegeerd: order terug.
        data = self._api_get({"filter": "cod_ready_overdue"})
        ids = {item["id"] for item in data["items"]}
        self.assertIn(order.id, ids)
        self.assertEqual(data["counts"]["cod_ready_overdue"], 1)

    def test_current_cod_order_not_flagged_as_overdue(self) -> None:
        # Contante order die vandaag klaarstaat (afhaaldag niet voorbij): geen
        # herinnering. Bewijst de "overdue"-semantiek (alleen verleden telt).
        self._create_order(
            payment_method="cod", status="ready_pickup", pickup_date=timezone.localdate()
        )
        data = self._api_get({"filter": "cod_ready_overdue"})
        self.assertEqual(data["counts"]["cod_ready_overdue"], 0)
        self.assertEqual(len(data["items"]), 0)


class OrderListApiActionRequiredWindowTests(OrderListTestBase):
    """action_required-filter (admin-sidebar) negeert eveneens het datumvenster.

    Zelfde class bug als cod_ready_overdue: orders die aandacht vragen (klaar
    voor verzending / mislukte betaling / openstaande factuur) kunnen een datum
    in het verleden hebben en vielen dan uit de lijst terwijl de link ze juist
    moet tonen. "Vereist actie" is per definitie venster-onafhankelijk.
    """

    def test_action_required_order_outside_window_shown_by_filter(self) -> None:
        past = timezone.localdate() - timedelta(days=8)
        order = self._create_order(status="ready_shipping", pickup_date=past)

        # Zonder filter valt de order (verleden) buiten het week-venster.
        default_ids = {item["id"] for item in self._api_get()["items"]}
        self.assertNotIn(order.id, default_ids)

        # Met de action_required-filter is het venster genegeerd: order terug.
        data = self._api_get({"filter": "action_required"})
        ids = {item["id"] for item in data["items"]}
        self.assertIn(order.id, ids)


class OrderListApiGeschiedenisFilterTests(OrderListTestBase):
    """COMMIT_3: filter=geschiedenis = kassa-verkopen + afgehaalde voorbestellingen
    van de afgelopen week, nieuwste boven. De caller geeft period=all + show_all=true
    zodat dateloze counter-orders en past-week pickups niet wegvallen."""

    PARAMS = {"filter": "geschiedenis", "period": "all", "show_all": "true"}

    def _counter_sale(self, **kwargs: object) -> Order:
        defaults: dict[str, object] = {
            "fulfilment_type": "counter",
            "created_via": "kassa",
            "status": "completed",
            "pickup_date": None,
            "pickup_location": None,
            "order_date": timezone.now(),
        }
        defaults.update(kwargs)
        return self._create_order(**defaults)

    def _ids(self) -> list[int]:
        return [item["id"] for item in self._api_get(self.PARAMS)["items"]]

    def test_kassa_counter_sale_appears(self) -> None:
        sale = self._counter_sale()
        self.assertIn(sale.id, self._ids())

    def test_completed_pickup_appears(self) -> None:
        order = self._create_order(
            fulfilment_type="pickup", status="completed", pickup_date=timezone.localdate()
        )
        self.assertIn(order.id, self._ids())

    def test_pending_order_excluded(self) -> None:
        self.assertNotIn(self._create_order(status="pending").id, self._ids())

    def test_older_than_week_excluded(self) -> None:
        old = self._counter_sale(order_date=timezone.now() - timedelta(days=10))
        self.assertNotIn(old.id, self._ids())

    def test_newest_first(self) -> None:
        older = self._counter_sale(order_date=timezone.now() - timedelta(days=3))
        newer = self._counter_sale(order_date=timezone.now())
        ids = self._ids()
        self.assertLess(ids.index(newer.id), ids.index(older.id))

    def test_other_tenant_excluded(self) -> None:
        other = Tenant.objects.create(
            name="Andere Bakkerij",
            slug="andere",
            domain="andere.example.com",
            domain_verified=True,
        )
        PriceCategory.objects.get_or_create(
            tenant=other,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True},
        )
        other_customer = Customer.objects.create(
            tenant=other, name="Andere Klant", email="andere@example.com"
        )
        other_sale = Order.objects.create(
            tenant=other,
            customer=other_customer,
            status="completed",
            fulfilment_type="counter",
            created_via="kassa",
            order_date=timezone.now(),
            total=Decimal("5.00"),
        )
        self.assertNotIn(other_sale.id, self._ids())

    def test_no_n_plus_one(self) -> None:
        # 1 vs 21 orders: een echte N+1 zou ~+20 queries geven; een constante
        # kost blijft binnen een kleine marge (prefetch/select_related dekken alles).
        self._counter_sale()
        with CaptureQueriesContext(connection) as small:
            self._api_get(self.PARAMS)
        for _ in range(20):
            self._counter_sale()
        with CaptureQueriesContext(connection) as large:
            self._api_get(self.PARAMS)
        self.assertLessEqual(
            len(large),
            len(small) + 2,
            f"query-aantal groeit met orders ({len(small)} -> {len(large)}) -> N+1",
        )


class OrderListApiStatusLocationMultiTests(OrderListTestBase):
    """COMMIT_1: API accepteert meerdere status-/locatie-waarden (server-side).

    De filterpaneel-toggles sturen straks `status`/`pickup_location` als
    meervoud (`getlist`). De server filtert daarop met `status__in` /
    `pickup_location_id__in`, met een allowlist tegen Order.STATUS_CHOICES.
    Enkelvoud blijft werken; onbekende statuswaarden worden genegeerd zodat ze
    de DEFAULT-uitsluiting (cancelled/refunded/failed/pending verborgen) niet
    omzeilen.
    """

    def _get(self, params: dict[str, Any]) -> dict[str, Any]:
        url = reverse("orders:api_list")
        response = self.client.get(url, params)
        self.assertEqual(response.status_code, 200)
        data: dict[str, Any] = response.json()
        return data

    def _ids(self, data: dict[str, Any]) -> set[int]:
        return {item["id"] for item in data["items"]}

    def test_single_cancelled_status_shows_cancelled(self) -> None:
        """`?status=cancelled` toont de geannuleerde order (de bug-fix)."""
        cancelled = self._create_order(status="cancelled")
        active = self._create_order(status="processing")

        ids = self._ids(self._get({"status": "cancelled"}))

        self.assertIn(cancelled.id, ids)
        self.assertNotIn(active.id, ids)

    def test_multiple_statuses_use_status_in(self) -> None:
        """Meerdere statussen tegelijk: cancelled + refunded, niet processing."""
        cancelled = self._create_order(status="cancelled")
        refunded = self._create_order(status="refunded")
        active = self._create_order(status="processing")

        ids = self._ids(self._get({"status": ["cancelled", "refunded"]}))

        self.assertEqual(ids, {cancelled.id, refunded.id})
        self.assertNotIn(active.id, ids)

    def test_unknown_status_ignored_falls_back_to_default(self) -> None:
        """Verzonnen statuswaarde -> genegeerd, geen omzeiling van de DEFAULT.

        Met alleen een ongeldige status valt de lijst terug op het standaard-
        gedrag (actief + afgerond zichtbaar, cancelled verborgen).
        """
        cancelled = self._create_order(status="cancelled")
        active = self._create_order(status="processing")

        ids = self._ids(self._get({"status": "verzonnen_status"}))

        self.assertNotIn(cancelled.id, ids)
        self.assertIn(active.id, ids)

    def test_mixed_known_and_unknown_keeps_only_known(self) -> None:
        """Geldige + ongeldige status: alleen de geldige telt mee."""
        cancelled = self._create_order(status="cancelled")
        active = self._create_order(status="processing")

        ids = self._ids(self._get({"status": ["cancelled", "verzonnen"]}))

        self.assertEqual(ids, {cancelled.id})
        self.assertNotIn(active.id, ids)

    def test_empty_selection_keeps_default_behaviour(self) -> None:
        """Geen status-param = huidig default (cancelled verborgen, actief zichtbaar)."""
        cancelled = self._create_order(status="cancelled")
        active = self._create_order(status="processing")

        ids = self._ids(self._get({}))

        self.assertNotIn(cancelled.id, ids)
        self.assertIn(active.id, ids)

    def test_total_moves_with_status_set(self) -> None:
        """`total` telt over de gefilterde set, niet over de hele lijst."""
        for _ in range(2):
            self._create_order(status="cancelled")
        for _ in range(3):
            self._create_order(status="processing")

        self.assertEqual(self._get({"status": "cancelled"})["total"], 2)
        self.assertEqual(self._get({"status": "processing"})["total"], 3)

    def test_multiple_locations_filter(self) -> None:
        """Meerdere locaties tegelijk: status__in-equivalent voor pickup_location."""
        at_a = self._create_order(pickup_location=self.location_a)
        at_z = self._create_order(pickup_location=self.location_z)

        both = self._ids(
            self._get({"pickup_location": [str(self.location_a.id), str(self.location_z.id)]})
        )
        self.assertEqual(both, {at_a.id, at_z.id})

        only_a = self._ids(self._get({"pickup_location": str(self.location_a.id)}))
        self.assertIn(at_a.id, only_a)
        self.assertNotIn(at_z.id, only_a)

    def test_location_filter_stays_tenant_scoped(self) -> None:
        """Een locatie-id van een andere tenant matcht niets (basis-qs is for_tenant)."""
        own = self._create_order(pickup_location=self.location_a)

        other = Tenant.objects.create(
            name="Andere Bakkerij",
            slug="andere-loc",
            domain="andere-loc.example.com",
            domain_verified=True,
        )
        PriceCategory.objects.get_or_create(
            tenant=other,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True},
        )
        other_location = PickupLocation.objects.create(name="Geheim", tenant=other)
        other_customer = Customer.objects.create(
            tenant=other, name="Andere Klant", email="andere-loc@example.com"
        )
        other_order = Order.objects.create(
            tenant=other,
            customer=other_customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            pickup_location=other_location,
            fulfilment_type="pickup",
            total=Decimal("5.00"),
        )

        # Filteren op de locatie van de andere tenant levert niets uit de eigen lijst,
        # en de order van de andere tenant lekt sowieso niet binnen.
        ids = self._ids(self._get({"pickup_location": str(other_location.id)}))
        self.assertNotIn(other_order.id, ids)
        self.assertNotIn(own.id, ids)


class OrderListApiAfhaalLinesTests(OrderListTestBase):
    """COMMIT_1: de geprefetchte orderregels in de afhaal-payload.

    De kassa Afhalen-tab toont de inhoud van een klaarstaande order (naam,
    aantal, variant/opties, tekst-op-product, stored regelprijs). Read-only;
    de prijs komt uit de OrderLine-snapshot (display_total_incl_vat), geen
    ProductPrice-lookup en geen herberekening.
    """

    def _product(self, name: str) -> Product:
        return Product.objects.create(tenant=self.tenant, name=name)

    def _line(
        self,
        order: Order,
        product: Product,
        *,
        quantity: int,
        unit_price_incl: str,
        selected_options: list[dict[str, str]] | None = None,
        custom_text: str = "",
    ) -> OrderLine:
        unit_incl = Decimal(unit_price_incl)
        # display_total_incl_vat leest unit_price_incl; unit_price (excl) is hier
        # niet relevant voor het displaybedrag.
        return OrderLine.objects.create(
            order=order,
            product=product,
            quantity=quantity,
            unit_price=unit_incl,
            unit_price_incl=unit_incl,
            total_price=unit_incl * quantity,
            total_tax=Decimal("0.00"),
            tax_rate=Decimal("0.09"),
            selected_options=selected_options or [],
            custom_text=custom_text,
        )

    def _item_for(self, order: Order) -> dict[str, Any]:
        data = self._api_get({"show_all": "true"})
        by_id: dict[int, dict[str, Any]] = {item["id"]: item for item in data["items"]}
        return by_id[order.id]

    def test_lines_payload_fields(self) -> None:
        """Per regel: naam, aantal, variant/opties, tekst, stored displayprijs."""
        order = self._create_order()
        self._line(
            order,
            self._product("Desembrood wit"),
            quantity=2,
            unit_price_incl="4.50",
            selected_options=[{"name": "heel"}, {"name": "gesneden"}],
        )
        self._line(
            order,
            self._product("Slagroomtaart 12p"),
            quantity=1,
            unit_price_incl="24.50",
            custom_text="Gefeliciteerd Jan!",
        )
        self._line(order, self._product("Krentenbol"), quantity=6, unit_price_incl="0.90")

        lines = self._item_for(order)["lines"]
        self.assertEqual(len(lines), 3)
        by_name = {ln["name"]: ln for ln in lines}

        brood = by_name["Desembrood wit"]
        # id meegestuurd voor de kassa-edit (COMMIT_5: stepper POST't line_id).
        self.assertIsInstance(brood["id"], int)
        # image_url-veld aanwezig (leeg als het product geen foto heeft).
        self.assertIn("image_url", brood)
        self.assertEqual(brood["quantity"], 2)
        self.assertEqual(brood["options"], ["heel", "gesneden"])
        self.assertEqual(brood["custom_text"], "")
        self.assertEqual(brood["line_price_display"], "9.00")  # 4,50 incl x 2

        taart = by_name["Slagroomtaart 12p"]
        self.assertEqual(taart["custom_text"], "Gefeliciteerd Jan!")
        self.assertEqual(taart["options"], [])
        self.assertEqual(taart["line_price_display"], "24.50")

        self.assertEqual(by_name["Krentenbol"]["line_price_display"], "5.40")  # 0,90 x 6

    def test_lines_do_not_leak_across_tenants(self) -> None:
        """Een andere tenant zijn order + regels lekken niet in de payload."""
        order = self._create_order()
        self._line(order, self._product("Eigen brood"), quantity=1, unit_price_incl="3.00")

        other = Tenant.objects.create(
            name="Andere Bakkerij",
            slug="andere2",
            domain="andere2.example.com",
            domain_verified=True,
        )
        PriceCategory.objects.get_or_create(
            tenant=other,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True},
        )
        other_customer = Customer.objects.create(
            tenant=other, name="Andere Klant", email="andere2@example.com"
        )
        other_order = Order.objects.create(
            tenant=other,
            customer=other_customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            fulfilment_type="pickup",
            total=Decimal("3.00"),
        )
        OrderLine.objects.create(
            order=other_order,
            product=Product.objects.create(tenant=other, name="Geheim brood"),
            quantity=1,
            unit_price=Decimal("3.00"),
            unit_price_incl=Decimal("3.00"),
            total_price=Decimal("3.00"),
            total_tax=Decimal("0.00"),
            tax_rate=Decimal("0.09"),
        )

        data = self._api_get({"show_all": "true"})
        ids = {item["id"] for item in data["items"]}
        self.assertIn(order.id, ids)
        self.assertNotIn(other_order.id, ids)
        all_names = {ln["name"] for item in data["items"] for ln in item["lines"]}
        self.assertIn("Eigen brood", all_names)
        self.assertNotIn("Geheim brood", all_names)

    def test_more_lines_do_not_increase_queries(self) -> None:
        """De prefetch dekt de regels: 2 vs 20 regels kosten evenveel queries."""
        order = self._create_order()
        product = self._product("Brood")
        for _ in range(2):
            self._line(order, product, quantity=1, unit_price_incl="3.00")
        # Warm de proces-caches (content types, permissions) zodat de eerste
        # meting niet een eenmalige cold-start-query meetelt.
        self._api_get({"show_all": "true"})
        with CaptureQueriesContext(connection) as few:
            self._api_get({"show_all": "true"})

        for _ in range(18):
            self._line(order, product, quantity=1, unit_price_incl="3.00")
        with CaptureQueriesContext(connection) as many:
            self._api_get({"show_all": "true"})

        self.assertEqual(
            len(many),
            len(few),
            f"query-aantal groeit met regels ({len(few)} -> {len(many)}) -> N+1",
        )


class OrderListApiRecurringLabelTests(OrderListTestBase):
    """Tests voor het herhaling-label (tooltip) in de orderlijst-API."""

    def _attach_schedule(
        self, order: Order, *, is_active: bool, wachtend: bool = False
    ) -> OrderSchedule:
        schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=order.customer,
            frequency="weekly",
            start_date=date(2026, 6, 1),
            next_run_date=date(2026, 7, 11),
            is_active=is_active,
            awaiting_confirmation=wachtend,
        )
        ScheduleOrderLink.objects.create(schedule=schedule, order=order, run_date=date(2026, 7, 11))
        return schedule

    def test_active_schedule_shows_next_run_date(self) -> None:
        """Actieve herhaling toont 'volgende <datum>' in het label."""
        order = self._create_order()
        self._attach_schedule(order, is_active=True)
        by_id = {item["id"]: item for item in self._api_get()["items"]}
        self.assertTrue(by_id[order.id]["is_recurring"])
        self.assertEqual(by_id[order.id]["recurring_label"], "Wekelijks - volgende 11-07-2026")

    def test_stopped_schedule_shows_gestopt_not_a_date(self) -> None:
        """Gestopte herhaling (is_active=False) belooft geen 'volgende <datum>'."""
        order = self._create_order()
        self._attach_schedule(order, is_active=False)
        by_id = {item["id"]: item for item in self._api_get()["items"]}
        self.assertEqual(by_id[order.id]["recurring_label"], "Wekelijks - gestopt")
        self.assertNotIn("volgende", by_id[order.id]["recurring_label"])

    def test_wachtende_aanvraag_heet_niet_gestopt(self) -> None:
        """Wachtend is geen gestopt: hier komt nog brood zodra de klant bevestigt."""
        order = self._create_order()
        self._attach_schedule(order, is_active=False, wachtend=True)
        by_id = {item["id"]: item for item in self._api_get()["items"]}
        self.assertEqual(by_id[order.id]["recurring_label"], "Wekelijks - wacht op bevestiging")
