"""VervoerderKoppeling en Zending: tenant-isolatie, versleuteling, constraints (COMMIT_16b)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from integrations.models import VervoerderKoppeling, Zending
from orders.models import Order
from orders.services.invoice_pdf_naming import make_pdf_filename


class VervoerderModelTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.koppeling = VervoerderKoppeling.objects.create(
            tenant=self.tenant, provider="nep", api_key="geheim-123"
        )
        self.order = self._order(self.tenant, self.customer)

    def _order(self, tenant: Any, customer: Any) -> Order:
        return Order.objects.create(
            tenant=tenant,
            customer=customer,
            fulfilment_type="delivery",
            shipping_method="pakket",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )

    def _zending(self, **velden: object) -> Zending:
        data: dict[str, object] = {
            "tenant": self.tenant,
            "order": self.order,
            "koppeling": self.koppeling,
            "soort": "pakket",
            "referentie": "R-1",
        }
        data.update(velden)
        return Zending.objects.create(**data)

    def test_tenant_isolatie(self) -> None:
        ander = VervoerderKoppeling.objects.create(tenant=self.other_tenant, provider="nep")
        andere_order = self._order(self.other_tenant, self.other_customer)
        Zending.objects.create(
            tenant=self.other_tenant,
            order=andere_order,
            koppeling=ander,
            soort="pakket",
            referentie="B",
        )
        self._zending()
        self.assertEqual(
            list(VervoerderKoppeling.objects.for_tenant(self.tenant)), [self.koppeling]
        )
        self.assertEqual([z.referentie for z in Zending.objects.for_tenant(self.tenant)], ["R-1"])

    def test_api_key_versleuteld_en_niet_in_str(self) -> None:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT api_key, webhook_token FROM integrations_vervoerderkoppeling WHERE id = %s",
                [self.koppeling.pk],
            )
            api_key, token = cursor.fetchone()
        self.assertTrue(api_key.startswith("enc::"))
        self.assertTrue(token.startswith("enc::"))
        self.koppeling.refresh_from_db()
        self.assertEqual(self.koppeling.api_key, "geheim-123")
        self.assertGreaterEqual(len(self.koppeling.webhook_token), 40)
        self.assertNotIn("geheim", str(self.koppeling))
        self.assertNotIn("geheim", repr(self.koppeling))

    def test_een_heen_zending_per_order(self) -> None:
        self._zending()
        with transaction.atomic(), self.assertRaises(IntegrityError):
            self._zending(referentie="R-2")
        self._zending(referentie="R-3", richting="retour")

    def test_extern_id_uniek_per_koppeling_als_gevuld(self) -> None:
        self._zending(extern_id="X1")
        tweede_order = self._order(self.tenant, self.customer)
        Zending.objects.create(
            tenant=self.tenant,
            order=tweede_order,
            koppeling=self.koppeling,
            soort="pakket",
            referentie="R-4",
        )
        derde_order = self._order(self.tenant, self.customer)
        with transaction.atomic(), self.assertRaises(IntegrityError):
            Zending.objects.create(
                tenant=self.tenant,
                order=derde_order,
                koppeling=self.koppeling,
                soort="pakket",
                referentie="R-5",
                extern_id="X1",
            )

    def test_labelnaam_onraadbaar(self) -> None:
        naam = make_pdf_filename("KRS-1042", prefix="label")
        self.assertRegex(naam, r"^label-KRS-1042-[0-9a-f]{32}\.pdf$")
        self.assertEqual(Zending.soort_voor(self.order), "pakket")
