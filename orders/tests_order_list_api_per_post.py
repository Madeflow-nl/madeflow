"""Orderlijst-API, filter "per post": alleen post-orders, stap per rij, tellers, vast budget."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant
from customers.models import Customer
from integrations.models import VervoerderKoppeling, Zending
from orders.models import Order
from orders.tests_order_list import OrderListTestBase
from products.models import PriceCategory


class OrderListApiPerPostTests(OrderListTestBase):
    def _post(self, **velden: Any) -> Order:
        data: dict[str, Any] = {
            "fulfilment_type": "delivery",
            "shipping_method": "pakket",
            "pickup_date": None,
            "pickup_location": None,
            "delivery_date": timezone.localdate(),
            "shipping_street": "Dorpsstraat",
            "shipping_house_number": "12",
            "shipping_postcode": "1234AB",
            "shipping_city": "Ergens",
        }
        data.update(velden)
        return self._create_order(**data)

    def test_alleen_post_orders(self) -> None:
        post = self._post()
        self._create_order()  # afhalen
        self._create_order(
            fulfilment_type="delivery", pickup_date=None, delivery_date=timezone.localdate()
        )
        onderweg = self._post(status="ready_shipping")
        data = self._api_get({"filter": "per_post"})
        self.assertEqual({i["id"] for i in data["items"]}, {post.id, onderweg.id})
        self.assertEqual(data["counts"]["per_post"], {"te_doen": 1, "onderweg": 1, "bezorgd": 0})

    def test_wat_nog_weg_moet_staat_bovenaan(self) -> None:
        gisteren = timezone.localdate() - timedelta(days=1)
        bezorgd = self._post(status="completed", delivery_date=gisteren)
        onderweg = self._post(status="ready_shipping", delivery_date=gisteren)
        te_doen = self._post(delivery_date=timezone.localdate() + timedelta(days=2))
        data = self._api_get({"filter": "per_post"})
        self.assertEqual([i["id"] for i in data["items"]], [te_doen.id, onderweg.id, bezorgd.id])

    def test_tab_post_start_op_het_filter_per_post(self) -> None:
        self._post()
        response = self.client.get(reverse("orders:post"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-start-filter="per_post"')
        self.assertContains(self.client.get(reverse("orders:list")), 'data-start-filter=""')

    def test_substap_onderweg_en_bezorgd(self) -> None:
        onderweg = self._post(status="ready_shipping")
        bezorgd = self._post(status="completed")
        self._post(status="completed", delivery_date=timezone.localdate() - timedelta(days=30))
        self.assertEqual(
            [i["id"] for i in self._api_get({"filter": "per_post", "stap": "onderweg"})["items"]],
            [onderweg.id],
        )
        self.assertEqual(
            [i["id"] for i in self._api_get({"filter": "per_post", "stap": "bezorgd"})["items"]],
            [bezorgd.id],
        )

    def test_substap_te_doen(self) -> None:
        post = self._post()
        self._post(status="ready_shipping")
        data = self._api_get({"filter": "per_post", "stap": "te_doen"})
        self.assertEqual([i["id"] for i in data["items"]], [post.id])

    def test_verzendstap_per_rij(self) -> None:
        order = self._post()
        koppeling = VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        Zending.objects.create(
            tenant=self.tenant,
            order=order,
            koppeling=koppeling,
            soort="pakket",
            referentie="r1",
            status="fout",
            fout_melding="Postcode onbekend.",
        )
        verzend = self._api_get({"filter": "per_post"})["items"][0]["verzend"]
        self.assertEqual(verzend["stap"], "label_fout")
        self.assertEqual(verzend["fout"], "Postcode onbekend.")
        self.assertEqual(verzend["acties"], ["adres", "label_maken"])
        self.assertEqual(len(verzend["stappen"]), 5)

    def test_gewone_rij_heeft_geen_verzendstap(self) -> None:
        self._create_order()
        self.assertIsNone(self._api_get({"show_all": "true"})["items"][0]["verzend"])

    def test_andere_bakkerij_nooit_zichtbaar(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander")
        PriceCategory.objects.create(tenant=ander, name="Retail", slug="retail")
        klant = Customer.objects.create(tenant=ander, name="X", email="x@example.com")
        Order.objects.create(
            tenant=ander,
            customer=klant,
            status="processing",
            order_date=timezone.now(),
            total=0,
            fulfilment_type="delivery",
            shipping_method="pakket",
            delivery_date=timezone.localdate(),
        )
        self.assertEqual(self._api_get({"filter": "per_post"})["items"], [])

    def test_aantal_queries_hangt_niet_af_van_het_aantal_orders(self) -> None:
        self._post()
        self._api_get({"filter": "per_post"})  # tenant-cache warm, telt niet mee
        with CaptureQueriesContext(connection) as een:
            self._api_get({"filter": "per_post"})
        for _ in range(15):
            self._post()
        with CaptureQueriesContext(connection) as veel:
            self._api_get({"filter": "per_post"})
        self.assertEqual(len(een), len(veel))


class OrderListPerPostSchakelaarTests(OrderListTestBase):
    def test_schakelaar_alleen_bij_een_bakkerij_die_per_post_verstuurt(self) -> None:
        url = reverse("orders:list")
        self.assertNotContains(self.client.get(url), "Alleen per post")
        self._create_order(
            fulfilment_type="delivery",
            shipping_method="pakket",
            pickup_date=None,
            pickup_location=None,
            delivery_date=timezone.localdate(),
        )
        response = self.client.get(url)
        self.assertContains(response, "Alleen per post")
        self.assertContains(response, "orders-list-verzenden.js")

    def test_oude_tab_stuurt_door_naar_per_post(self) -> None:
        response = self.client.get("/orders/verzenden/?next=https://evil.example/")
        self.assertRedirects(response, "/orders/post/", fetch_redirect_response=False)

    def test_melding_zonder_vervoerder_en_niet_met(self) -> None:
        from integrations.models import VervoerderKoppeling

        self._create_order(
            fulfilment_type="delivery",
            shipping_method="pakket",
            pickup_date=None,
            pickup_location=None,
            delivery_date=timezone.localdate(),
        )
        url = reverse("orders:list")
        self.assertContains(self.client.get(url), "Geen vervoerder gekoppeld.")
        VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        self.assertNotContains(self.client.get(url), "Geen vervoerder gekoppeld.")


class OrderListApiHerroepingTests(OrderListTestBase):
    """Herroepingsknop COMMIT_08: chip "Herroepen" zonder extra query per rij."""

    def _post(self) -> Order:
        return self._create_order(
            fulfilment_type="delivery",
            shipping_method="pakket",
            pickup_date=None,
            pickup_location=None,
            delivery_date=timezone.localdate(),
        )

    def _herroep(self, order: Order) -> None:
        from orders.models import Herroeping

        Herroeping.objects.create(
            tenant=self.tenant, order=order, naam="K", email="k@k.nl", voor_verzending=True
        )

    def test_chip_herroepen_in_de_lijst(self) -> None:
        order = self._post()
        self._herroep(order)
        (rij,) = self._api_get({"filter": "per_post"})["items"]
        self.assertTrue(rij["verzend"]["herroepen"])
        self.assertEqual(rij["verzend"]["tekst"], "Herroepen")

    def test_herroepingen_kosten_geen_extra_queries(self) -> None:
        self._herroep(self._post())
        self._api_get({"filter": "per_post"})
        with CaptureQueriesContext(connection) as een:
            self._api_get({"filter": "per_post"})
        for _ in range(10):
            self._herroep(self._post())
        with CaptureQueriesContext(connection) as veel:
            self._api_get({"filter": "per_post"})
        self.assertEqual(len(een), len(veel))
