"""De verwijderknop en zijn bevestiging via het werkelijke tenant-domein."""

from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from core.models import ActivityLog, TenantStaff
from core.test_base import TwoTenantTestCase
from orders.models import Order
from site_settings.models import BakerySettings


class BestellingVerwijderenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.host = self.tenant.get_backoffice_domain()
        self.client.defaults["HTTP_HOST"] = self.host
        self.instelling = BakerySettings.load(self.tenant)
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            payment_method="not_paid",
            status="processing",
            total=Decimal("3.45"),
        )
        self.detail = reverse("orders:detail", args=[self.order.pk])
        self.url = reverse("orders:verwijderen", args=[self.order.pk])

    def _nepal(self) -> None:
        self.client.post(
            "/settings/bedrijf/", {"name": "Bakkerij", "order_prefix": "TST", "country": "NP"}
        )

    def test_eigenaar_kiest_nepal_en_verwijdert_na_bevestigen(self) -> None:
        self.assertContains(
            self.client.get("/settings/bedrijf/"), '<option value="NP">Nepal</option>', html=True
        )
        self.assertNotContains(self.client.get(self.detail), self.url)
        assert self.client.post(self.url, {"bevestigd": "1"}).status_code == 404
        self._nepal()
        self.assertContains(self.client.get(self.detail), self.url)
        self.assertContains(self.client.get(self.url), str(self.order.order_number))
        self.client.post(self.url, {})
        assert Order.objects.filter(pk=self.order.pk).exists()
        aantal_logs = ActivityLog.objects.filter(tenant=self.tenant).count()
        self.assertRedirects(
            self.client.post(self.url, {"bevestigd": "1"}),
            reverse("orders:list"),
            fetch_redirect_response=False,
        )
        assert not Order.objects.filter(pk=self.order.pk).exists()
        assert self.client.post(self.url, {"bevestigd": "1"}).status_code == 404
        assert ActivityLog.objects.filter(tenant=self.tenant).count() == aantal_logs

    def test_land_of_rol_gewijzigd_na_bevestigingspagina(self) -> None:
        self._nepal()
        assert self.client.get(self.url).status_code == 200
        self.instelling.country = "NL"
        self.instelling.save(update_fields=["country"])
        assert self.client.post(self.url, {"bevestigd": "1"}).status_code == 404
        self._nepal()
        self.staff.role = TenantStaff.ROLE_EMPLOYEE
        self.staff.save(update_fields=["role"])
        self.client.force_login(self.user)
        self.assertNotContains(self.client.get(self.detail), self.url)
        assert self.client.post(self.url, {"bevestigd": "1"}).status_code == 403
        assert Order.objects.filter(pk=self.order.pk).exists()

    def test_twee_nepalese_eigenaren_kunnen_elkaars_bestelling_niet_verwijderen(self) -> None:
        self._nepal()
        BakerySettings.objects.update_or_create(
            tenant=self.other_tenant, defaults={"country": "NP"}
        )
        self.other_client.defaults["HTTP_HOST"] = self.other_tenant.get_backoffice_domain()
        assert self.other_client.get(self.url).status_code == 404
        assert self.other_client.post(self.url, {"bevestigd": "1"}).status_code == 404
        assert (
            self.other_client.post(self.url, {"bevestigd": "1"}, HTTP_HOST=self.host).status_code
            == 403
        )
        assert Order.objects.filter(pk=self.order.pk).exists()

    def test_platformbeheerder_zonder_eigenaarsrol_kan_niet_verwijderen(self) -> None:
        self._nepal()
        beheer = User.objects.create_superuser(username="beheer")
        self.client.force_login(beheer)
        self.assertNotContains(self.client.get(self.detail), self.url)
        assert self.client.post(self.url, {"bevestigd": "1"}).status_code == 403
        assert Order.objects.filter(pk=self.order.pk).exists()

    def test_oude_ingang_vervallen(self) -> None:
        assert not hasattr(settings, "KWARTEL_SEGMENT")
        with self.assertRaises(NoReverseMatch):
            reverse("kwartel:overzicht")

    def test_post_vereist_csrf(self) -> None:
        self._nepal()
        client = Client(enforce_csrf_checks=True, HTTP_HOST=self.host)
        client.force_login(self.user)
        assert client.post(self.url, {"bevestigd": "1"}).status_code == 403
        assert Order.objects.filter(pk=self.order.pk).exists()
