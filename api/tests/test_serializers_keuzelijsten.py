"""API voor keuzelijsten, keuzes en koppelingen (PLAN_KEUZELIJSTEN COMMIT_17, ADR-0025)."""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from api.serializers.keuzelijst import KeuzelijstSerializer, KeuzeSerializer, KoppelingSerializer
from core.models import ActivityLog, Tenant, TenantStaff
from products.models import Keuzelijst, Product, ProductKeuzelijst, ProductOption


class KeuzelijstenAPITests(TestCase):
    def setUp(self) -> None:
        self.api = APIClient()
        self.tenant = Tenant.objects.get(pk=1)
        self.user = User.objects.create_user(username="bakker", password="x")  # noqa: S106
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.api.force_authenticate(user=self.user)
        self.ijs = Product.objects.create(tenant=self.tenant, name="IJs 4 bollen", sku="IJS4")
        self.ander = Tenant.objects.create(name="Ander", slug="ander-k17")

    def test_lijst_maken_keuze_toevoegen_en_koppelen(self) -> None:
        resp = self.api.post("/api/keuzelijsten/", {"naam": "Smaken"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        lijst_id = resp.json()["id"]
        resp = self.api.post(
            f"/api/keuzelijsten/{lijst_id}/keuzes/",
            {"name": "Pistache", "price_adjustment": "0.50", "getal": None},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.api.post(
            f"/api/products/manage/{self.ijs.pk}/keuzelijsten/",
            {"lijst": lijst_id, "min": 4, "max": 4, "herhaling_mag": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        koppeling = ProductKeuzelijst.objects.get(product=self.ijs)
        self.assertEqual((koppeling.min, koppeling.max, koppeling.herhaling_mag), (4, 4, True))
        lijst = self.api.get("/api/keuzelijsten/").json()[0]
        self.assertEqual(lijst["producten"], ["IJs 4 bollen"])
        self.assertEqual([k["name"] for k in lijst["keuzes"]], ["Pistache"])
        self.assertTrue(ActivityLog.objects.filter(action="keuzelijst_gekoppeld").exists())

    def test_kleur_van_een_keuze_opslaan_en_weigeren(self) -> None:
        lijst = Keuzelijst.objects.create(tenant=self.tenant, naam="Smaken")
        url = f"/api/keuzelijsten/{lijst.pk}/keuzes/"
        resp = self.api.post(url, {"name": "Pistache", "kleur": "#9BBF5A"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(ProductOption.objects.get(name="Pistache").kleur, "#9BBF5A")
        self.assertEqual(resp.json()["kleur"], "#9BBF5A")
        fout = self.api.post(url, {"name": "Mango", "kleur": "oranje"}, format="json")
        self.assertEqual(fout.status_code, 400)
        self.assertFalse(ProductOption.objects.filter(name="Mango").exists())

    def test_min_boven_max_geweigerd(self) -> None:
        lijst = Keuzelijst.objects.create(tenant=self.tenant, naam="Smaken")
        resp = self.api.post(
            f"/api/products/manage/{self.ijs.pk}/keuzelijsten/",
            {"lijst": lijst.pk, "min": 3, "max": 2},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_gekoppelde_lijst_niet_te_verwijderen(self) -> None:
        lijst = Keuzelijst.objects.create(tenant=self.tenant, naam="Smaken")
        ProductKeuzelijst.objects.create(tenant=self.tenant, product=self.ijs, lijst=lijst)
        resp = self.api.delete(f"/api/keuzelijsten/{lijst.pk}/")
        self.assertEqual(resp.status_code, 400)
        self.assertTrue(Keuzelijst.objects.filter(pk=lijst.pk).exists())

    def test_ontkoppelen_dan_verwijderen(self) -> None:
        lijst = Keuzelijst.objects.create(tenant=self.tenant, naam="Smaken")
        koppeling = ProductKeuzelijst.objects.create(
            tenant=self.tenant, product=self.ijs, lijst=lijst
        )
        url = f"/api/products/manage/{self.ijs.pk}/keuzelijsten/{koppeling.pk}/"
        self.assertEqual(self.api.delete(url).status_code, 204)
        self.assertEqual(self.api.delete(f"/api/keuzelijsten/{lijst.pk}/").status_code, 204)

    def test_lijst_van_andere_zaak_onzichtbaar_en_niet_koppelbaar(self) -> None:
        vreemd = Keuzelijst.objects.create(tenant=self.ander, naam="Geheim")
        self.assertEqual(self.api.get("/api/keuzelijsten/").json(), [])
        resp = self.api.post(
            f"/api/products/manage/{self.ijs.pk}/keuzelijsten/",
            {"lijst": vreemd.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(self.api.delete(f"/api/keuzelijsten/{vreemd.pk}/").status_code, 404)

    def test_meerprijs_per_categorie_van_een_keuze(self) -> None:
        lijst = Keuzelijst.objects.create(tenant=self.tenant, naam="Extra")
        keuze = ProductOption.objects.create(lijst=lijst, name="Slagroom")
        resp = self.api.get(f"/api/keuzelijsten/{lijst.pk}/keuzes/{keuze.pk}/category-prices/")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_kassier_mag_niet_beheren(self) -> None:
        kassier = User.objects.create_user(username="kassier", password="x")  # noqa: S106
        TenantStaff.objects.create(user=kassier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        self.api.force_authenticate(user=kassier)
        self.assertEqual(self.api.post("/api/keuzelijsten/", {"naam": "X"}).status_code, 403)

    def test_anoniem_geweigerd(self) -> None:
        self.api.force_authenticate(user=None)
        self.assertIn(self.api.get("/api/keuzelijsten/").status_code, (401, 403))


class KeuzelijstSerializerVormTests(TestCase):
    def test_vormfouten(self) -> None:
        self.assertFalse(KeuzelijstSerializer(data={"naam": ""}).is_valid())
        self.assertFalse(KeuzeSerializer(data={"name": "X", "getal": -1}).is_valid())
        self.assertFalse(KoppelingSerializer(data={"lijst": 1, "max": 0}).is_valid())
        self.assertFalse(KeuzeSerializer(data={"name": "X", "kleur": "#12345"}).is_valid())
        self.assertTrue(KeuzeSerializer(data={"name": "X", "kleur": ""}).is_valid())
        ok = KeuzeSerializer(data={"name": "Twee", "getal": 2})
        self.assertTrue(ok.is_valid(), ok.errors)
        self.assertEqual(ok.validated_data["price_adjustment"], Decimal("0.00"))
