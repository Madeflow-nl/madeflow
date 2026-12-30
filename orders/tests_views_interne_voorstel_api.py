"""GET /orders/api/interne-voorstel/: voorstel van vorige week en ruimte per product."""

from __future__ import annotations

from typing import Any

from django.contrib.auth.models import User
from django.urls import reverse

from core.models import Tenant, TenantStaff
from orders.models import PickupLocation
from orders.serializers_interne_voorstel import MAX_PRODUCTEN, InterneVoorstelQuerySerializer
from orders.services.interne_voorstel import sla_retour_op
from orders.tests_services_interne_bestelling import ZATERDAG, _InternBasis
from products.models import Product

VOLGENDE_ZATERDAG = "2026-05-16"


class InterneVoorstelApiTests(_InternBasis):
    def setUp(self) -> None:
        super().setUp()
        self.client.force_login(self.user)

    def _get(self, **params: Any) -> Any:
        params.setdefault("punt", self.punt.pk)
        params.setdefault("datum", VOLGENDE_ZATERDAG)
        return self.client.get(reverse("orders:interne_voorstel"), params)

    def test_voorstel_en_ruimte(self) -> None:
        order = self._maak(ZATERDAG, 10).order
        sla_retour_op(order, {self.brood.pk: 3}, tenant=self.tenant, user=self.user)

        data = self._get().json()

        self.assertEqual(
            data["voorstel"],
            [{"product_id": self.brood.pk, "naam": self.brood.name, "aantal": 7}],
        )
        ruimte = data["ruimte"][str(self.brood.pk)]
        self.assertEqual(set(ruimte), {"nog", "deeg_vast", "deegpot", "naam"})

    def test_geen_vorige_week_leeg_voorstel(self) -> None:
        data = self._get().json()
        self.assertEqual(data, {"voorstel": [], "ruimte": {}})

    def test_ruimte_voor_gevraagde_producten(self) -> None:
        data = self._get(product=[self.brood.pk]).json()
        self.assertEqual(data["voorstel"], [])
        self.assertIn(str(self.brood.pk), data["ruimte"])

    def test_product_van_andere_bakkerij_valt_weg(self) -> None:
        ander = Tenant.objects.create(name="Andere Bakkerij", slug="andere-test")
        vreemd = Product.objects.create(tenant=ander, name="Testbrood elders", is_active=True)
        data = self._get(product=[vreemd.pk]).json()
        self.assertEqual(data["ruimte"], {})

    def test_punt_van_andere_bakkerij_404(self) -> None:
        ander = Tenant.objects.create(name="Andere Bakkerij", slug="andere-test")
        vreemd = PickupLocation.objects.create(
            tenant=ander, name="Markt Elders", is_eigen_verkooppunt=True
        )
        self.assertEqual(self._get(punt=vreemd.pk).status_code, 404)

    def test_gewone_locatie_404(self) -> None:
        gewoon = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.assertEqual(self._get(punt=gewoon.pk).status_code, 404)

    def test_inactief_punt_404(self) -> None:
        self.punt.is_active = False
        self.punt.save(update_fields=["is_active"])
        self.assertEqual(self._get().status_code, 404)

    def test_foute_datum_400(self) -> None:
        self.assertEqual(self._get(datum="gisteren").status_code, 400)

    def test_zonder_rechten_403(self) -> None:
        User.objects.create_user(username="geenstaf", password="x")
        self.client.logout()
        self.client.login(username="geenstaf", password="x")
        self.assertEqual(self._get().status_code, 403)

    def test_kassamedewerker_mag(self) -> None:
        kassa = User.objects.create_user(username="kassa", password="x")
        TenantStaff.objects.create(user=kassa, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        self.client.force_login(kassa)
        self.assertEqual(self._get().status_code, 200)


class InterneVoorstelQuerySerializerTests(_InternBasis):
    def test_geldig(self) -> None:
        s = InterneVoorstelQuerySerializer(
            data={"punt": "3", "datum": VOLGENDE_ZATERDAG, "product": ["4", "5"]}
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["product"], [4, 5])

    def test_product_optioneel(self) -> None:
        s = InterneVoorstelQuerySerializer(data={"punt": "3", "datum": VOLGENDE_ZATERDAG})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["product"], [])

    def test_punt_verplicht_en_positief(self) -> None:
        self.assertFalse(
            InterneVoorstelQuerySerializer(data={"datum": VOLGENDE_ZATERDAG}).is_valid()
        )
        self.assertFalse(
            InterneVoorstelQuerySerializer(
                data={"punt": "0", "datum": VOLGENDE_ZATERDAG}
            ).is_valid()
        )

    def test_te_veel_producten(self) -> None:
        s = InterneVoorstelQuerySerializer(
            data={
                "punt": "3",
                "datum": VOLGENDE_ZATERDAG,
                "product": [str(i) for i in range(1, MAX_PRODUCTEN + 2)],
            }
        )
        self.assertFalse(s.is_valid())
