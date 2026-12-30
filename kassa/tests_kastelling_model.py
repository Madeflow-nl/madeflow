"""Model-tests voor `Kastelling`: aanmaken, tenant-isolatie en de telmoment-grendel.

De service-, form- en view-tests van de kassatelling staan in eigen bestanden
(`kassa/tests_services_kastelling.py` en verder). Hier alleen het model zelf.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from django.db import IntegrityError, transaction

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from kassa.models import COUPURE_SLEUTELS, Kastelling

TELMOMENT = datetime(2026, 7, 7, 18, 30, tzinfo=UTC)


def maak_telling(tenant: Tenant, geteld_op: datetime = TELMOMENT) -> Kastelling:
    """Een telling met de cijfers van een proefweek over 1 t/m 7 juli 2026."""
    return Kastelling.objects.create(
        tenant=tenant,
        geteld_op=geteld_op,
        periode_start=date(2026, 7, 1),
        periode_eind=date(2026, 7, 7),
        coupures={"5000": 3, "2000": 5, "1000": 4},
        totaal_geteld=Decimal("690.83"),
        startbedrag=Decimal("134.80"),
        bankafdracht=Decimal("500.00"),
        restbedrag=Decimal("190.83"),
        systeem_kasgeld=Decimal("568.38"),
        verwacht_in_la=Decimal("703.18"),
        verschil=Decimal("-12.35"),
    )


class KastellingModelTests(MadeFlowTestCase):
    def test_telling_bewaart_de_bevroren_bedragen_en_de_coupures(self) -> None:
        telling = maak_telling(self.tenant)

        opnieuw = Kastelling.objects.get(pk=telling.pk)
        self.assertEqual(opnieuw.totaal_geteld, Decimal("690.83"))
        self.assertEqual(opnieuw.systeem_kasgeld, Decimal("568.38"))
        self.assertEqual(opnieuw.verwacht_in_la, Decimal("703.18"))
        self.assertEqual(opnieuw.verschil, Decimal("-12.35"))
        self.assertEqual(opnieuw.coupures["5000"], 3)
        self.assertEqual(opnieuw.reden, "")
        self.assertIsNone(opnieuw.aangemaakt_door)

    def test_coupure_sleutels_zijn_vijftien_centbedragen_van_groot_naar_klein(self) -> None:
        self.assertEqual(len(COUPURE_SLEUTELS), 15)
        self.assertEqual(COUPURE_SLEUTELS[0], "50000")
        self.assertEqual(COUPURE_SLEUTELS[-1], "1")
        centen = [int(sleutel) for sleutel in COUPURE_SLEUTELS]
        self.assertEqual(centen, sorted(centen, reverse=True))

    def test_tweede_telling_op_hetzelfde_telmoment_wordt_geweigerd(self) -> None:
        maak_telling(self.tenant)

        with self.assertRaises(IntegrityError), transaction.atomic():
            maak_telling(self.tenant)

    def test_zelfde_telmoment_bij_een_andere_tenant_mag_wel(self) -> None:
        andere = Tenant.objects.create(name="Andere Bakkerij", slug="andere-bakkerij")
        maak_telling(self.tenant)

        maak_telling(andere)

        self.assertEqual(Kastelling.objects.filter(geteld_op=TELMOMENT).count(), 2)

    def test_for_tenant_levert_alleen_de_eigen_telling(self) -> None:
        andere = Tenant.objects.create(name="Andere Bakkerij", slug="andere-bakkerij")
        eigen = maak_telling(self.tenant)
        maak_telling(andere)

        gevonden = list(Kastelling.objects.for_tenant(self.tenant))

        self.assertEqual(gevonden, [eigen])
