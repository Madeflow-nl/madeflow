"""Kaslades: standaardla, la per toestel en per locatie (PLAN_KASLADES COMMIT_1)."""

from __future__ import annotations

from core.test_base import TwoTenantTestCase
from kassa.models import KassaTrustedDevice
from kassa.models_kaslade import (
    Kaslade,
    KasladeLocatie,
    la_voor_locatie,
    la_voor_toestel,
    standaard_la,
)
from orders.models import PickupLocation


class StandaardLaTests(TwoTenantTestCase):
    def test_bestaat_na_eerste_gebruik_en_blijft_dezelfde(self) -> None:
        la = standaard_la(self.tenant)
        self.assertEqual((la.naam, la.standaard, la.actief), ("Kassalade", True, True))
        self.assertEqual(standaard_la(self.tenant).pk, la.pk)
        self.assertEqual(Kaslade.objects.filter(tenant=self.tenant).count(), 1)

    def test_per_bakkerij_een_eigen_standaardla(self) -> None:
        self.assertNotEqual(standaard_la(self.tenant).pk, standaard_la(self.other_tenant).pk)


class LaVoorToestelTests(TwoTenantTestCase):
    def _toestel(self, **kw: object) -> KassaTrustedDevice:
        return KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=self.user,
            device_token_hash=f"h{KassaTrustedDevice.objects.count()}",
            label="iPad",
            **kw,
        )

    def test_zonder_la_de_standaardla(self) -> None:
        self.assertEqual(la_voor_toestel(self._toestel()).pk, standaard_la(self.tenant).pk)

    def test_eigen_la(self) -> None:
        markt = Kaslade.objects.create(tenant=self.tenant, naam="Marktkraam")
        self.assertEqual(la_voor_toestel(self._toestel(kaslade=markt)).pk, markt.pk)

    def test_uitgezette_la_valt_terug_op_de_standaardla(self) -> None:
        oud = Kaslade.objects.create(tenant=self.tenant, naam="Oud", actief=False)
        self.assertEqual(
            la_voor_toestel(self._toestel(kaslade=oud)).pk, standaard_la(self.tenant).pk
        )

    def test_la_van_een_andere_bakkerij_telt_niet(self) -> None:
        vreemd = Kaslade.objects.create(tenant=self.other_tenant, naam="Vreemd")
        self.assertEqual(
            la_voor_toestel(self._toestel(kaslade=vreemd)).pk, standaard_la(self.tenant).pk
        )


class LaVoorLocatieTests(TwoTenantTestCase):
    def test_zonder_regel_de_standaardla_met_regel_de_eigen(self) -> None:
        winkel = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.assertEqual(la_voor_locatie(self.tenant, winkel).pk, standaard_la(self.tenant).pk)
        markt = Kaslade.objects.create(tenant=self.tenant, naam="Markt")
        KasladeLocatie.objects.create(tenant=self.tenant, location=winkel, kaslade=markt)
        self.assertEqual(la_voor_locatie(self.tenant, winkel).pk, markt.pk)

    def test_geen_locatie_de_standaardla(self) -> None:
        self.assertEqual(la_voor_locatie(self.tenant, None).pk, standaard_la(self.tenant).pk)


class BetalingLaTests(TwoTenantTestCase):
    """De la van een contante betaling (PLAN_KASLADES COMMIT_2)."""

    def setUp(self) -> None:
        super().setUp()
        from decimal import Decimal

        from products.models import Product, ProductPrice

        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )

    def _verkoop(self, toestel: KassaTrustedDevice | None, method: str = "contant"):  # type: ignore[no-untyped-def]
        from unittest.mock import patch
        from uuid import uuid4

        from kassa.services.checkout import checkout_counter_sale

        with patch("kassa.services.checkout.enqueue_receipt", return_value=True):
            return checkout_counter_sale(
                tenant=self.tenant,
                lines=[{"product_id": self.product.pk, "quantity": 1, "selected_option_ids": []}],
                method=method,
                idempotency_key=uuid4(),
                apparaat=toestel,
            )

    def test_kassaverkoop_contant_in_de_la_van_het_toestel(self) -> None:
        from kassa.services.kaslade_betaling import la_van_betaling

        markt = Kaslade.objects.create(tenant=self.tenant, naam="Markt")
        toestel = KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=self.user,
            device_token_hash="m",
            label="Sunmi markt",
            kaslade=markt,
        )
        result = self._verkoop(toestel)
        self.assertEqual(la_van_betaling(result.payment).pk, markt.pk)

    def test_pin_krijgt_geen_la(self) -> None:
        from kassa.models_kaslade import BetalingKaslade

        toestel = KassaTrustedDevice.objects.create(
            tenant=self.tenant, user=self.user, device_token_hash="p", label="iPad"
        )
        self._verkoop(toestel, method="pin")
        self.assertFalse(BetalingKaslade.objects.exists())

    def test_zonder_toestel_de_standaardla(self) -> None:
        from kassa.services.kaslade_betaling import la_van_betaling

        result = self._verkoop(None)
        self.assertEqual(la_van_betaling(result.payment).pk, standaard_la(self.tenant).pk)

    def test_zonder_vastlegging_de_la_van_de_afhaallocatie(self) -> None:
        from kassa.services.kaslade_betaling import la_van_betaling

        winkel = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        eigen = Kaslade.objects.create(tenant=self.tenant, naam="Winkella")
        KasladeLocatie.objects.create(tenant=self.tenant, location=winkel, kaslade=eigen)
        result = self._verkoop(None)
        result.order.pickup_location = winkel
        result.order.save(update_fields=["pickup_location"])
        result.payment.refresh_from_db()
        self.assertEqual(la_van_betaling(result.payment).pk, eigen.pk)

    def test_leg_la_vast_direct_eenmalig_en_niet_zonder_toestel(self) -> None:
        from kassa.services.kaslade_betaling import leg_la_vast

        result = self._verkoop(None)
        self.assertEqual(leg_la_vast(result.order, None), 0)
        toestel = KassaTrustedDevice.objects.create(
            tenant=self.tenant, user=self.user, device_token_hash="d", label="iPad"
        )
        self.assertEqual(leg_la_vast(result.order, toestel), 1)
        self.assertEqual(leg_la_vast(result.order, toestel), 0)


class InLaTests(BetalingLaTests):
    """Betalingen per la in één query (PLAN_KASLADES COMMIT_3)."""

    def test_verdeling_over_twee_lades(self) -> None:
        from kassa.services.kaslade_betaling import in_la
        from payments.models import Payment

        markt = Kaslade.objects.create(tenant=self.tenant, naam="Markt")
        markt_toestel = KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=self.user,
            device_token_hash="m2",
            label="Sunmi markt",
            kaslade=markt,
        )
        winkel = self._verkoop(None).payment  # geen toestel: standaardla
        op_markt = self._verkoop(markt_toestel).payment
        alle = Payment.objects.filter(pk__in=[winkel.pk, op_markt.pk])
        self.assertEqual(list(in_la(alle, markt).values_list("pk", flat=True)), [op_markt.pk])
        self.assertEqual(
            list(in_la(alle, standaard_la(self.tenant)).values_list("pk", flat=True)), [winkel.pk]
        )


class TellenPerLaTests(BetalingLaTests):
    """De kassatelling per la: eigen geld en eigen ketting (PLAN_KASLADES COMMIT_3)."""

    def _tel(self, la: Kaslade | None, geteld: str, wanneer, vanaf, start: str | None = "0.00"):  # type: ignore[no-untyped-def]
        from decimal import Decimal

        from kassa.services.kastelling import sla_telling_op, volgende_telling

        verwacht, _ = volgende_telling(self.tenant, la)
        return sla_telling_op(
            tenant=self.tenant,
            actor=self.user,
            geteld_op=wanneer,
            coupures={"1000": int(Decimal(geteld))},
            bankafdracht=Decimal("0"),
            reden="proef",
            meldgrens=Decimal("1000"),
            verwacht_vanaf_moment=verwacht,
            startbedrag=None if start is None else Decimal(start),
            beginmoment=vanaf,
            kaslade=la,
        )

    def test_elke_la_telt_alleen_zijn_eigen_geld_en_heeft_een_eigen_ketting(self) -> None:
        from datetime import timedelta
        from decimal import Decimal

        from django.utils import timezone

        from kassa.services.kastelling import systeem_kasgeld, volgende_telling

        begin = timezone.now() - timedelta(hours=1)
        markt = Kaslade.objects.create(tenant=self.tenant, naam="Markt")
        markt_toestel = KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=self.user,
            device_token_hash="mt",
            label="Sunmi markt",
            kaslade=markt,
        )
        self._verkoop(None)  # 3,27 in de standaardla
        self._verkoop(markt_toestel)
        self._verkoop(markt_toestel)  # 2 x 3,27 op de markt
        nu = timezone.now()
        winkel = standaard_la(self.tenant)
        self.assertEqual(systeem_kasgeld(self.tenant, begin, nu, markt), Decimal("6.54"))
        self.assertEqual(systeem_kasgeld(self.tenant, begin, nu, winkel), Decimal("3.27"))
        self.assertEqual(systeem_kasgeld(self.tenant, begin, nu), Decimal("9.81"))

        telling = self._tel(markt, "7", nu, begin)
        self.assertEqual((telling.kaslade_id, telling.systeem_kasgeld), (markt.pk, Decimal("6.54")))
        self.assertEqual(volgende_telling(self.tenant, markt)[0], nu)
        self.assertEqual(volgende_telling(self.tenant, winkel), (None, None))

    def test_oude_telling_zonder_la_hoort_bij_de_standaardla(self) -> None:
        from datetime import timedelta

        from django.utils import timezone

        from kassa.services.kastelling import volgende_telling

        begin = timezone.now() - timedelta(hours=1)
        oud = self._tel(None, "0", timezone.now(), begin)
        self.assertIsNone(oud.kaslade_id)
        self.assertEqual(volgende_telling(self.tenant, standaard_la(self.tenant))[0], oud.geteld_op)
        markt = Kaslade.objects.create(tenant=self.tenant, naam="Markt")
        self.assertEqual(volgende_telling(self.tenant, markt), (None, None))


class BeheerTests(TwoTenantTestCase):
    """Lades beheren (PLAN_KASLADES COMMIT_3b)."""

    def test_maak_la_ook_de_standaardla_en_lege_naam_geweigerd(self) -> None:
        from kassa.services.kaslades_beheer import KasladeFout, maak_la

        markt = maak_la(self.tenant, " Markt ")
        self.assertEqual(markt.naam, "Markt")
        self.assertTrue(Kaslade.objects.filter(tenant=self.tenant, standaard=True).exists())
        with self.assertRaises(KasladeFout):
            maak_la(self.tenant, "  ")

    def test_koppel_toestel_en_locatie_en_terug_naar_standaard(self) -> None:
        from kassa.services.kaslades_beheer import koppel, maak_la

        markt = maak_la(self.tenant, "Markt")
        toestel = KassaTrustedDevice.objects.create(
            tenant=self.tenant, user=self.user, device_token_hash="k", label="Sunmi"
        )
        winkel = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.assertEqual(koppel(self.tenant, {toestel.pk: markt.pk}, {winkel.pk: markt.pk}), 2)
        self.assertEqual(
            la_voor_toestel(KassaTrustedDevice.objects.get(pk=toestel.pk)).pk, markt.pk
        )
        self.assertEqual(la_voor_locatie(self.tenant, winkel).pk, markt.pk)
        self.assertEqual(koppel(self.tenant, {toestel.pk: None}, {winkel.pk: None}), 2)
        self.assertFalse(KasladeLocatie.objects.filter(location=winkel).exists())

    def test_koppel_negeert_toestel_van_een_andere_bakkerij(self) -> None:
        from kassa.services.kaslades_beheer import koppel, maak_la

        markt = maak_la(self.tenant, "Markt")
        vreemd = KassaTrustedDevice.objects.create(
            tenant=self.other_tenant, user=self.user, device_token_hash="v", label="Vreemd"
        )
        self.assertEqual(koppel(self.tenant, {vreemd.pk: markt.pk}, {}), 0)

    def test_standaardla_kan_niet_uit_lege_la_wel(self) -> None:
        from kassa.services.kaslades_beheer import KasladeFout, maak_la, zet_uit

        with self.assertRaises(KasladeFout):
            zet_uit(standaard_la(self.tenant))
        markt = maak_la(self.tenant, "Markt")
        zet_uit(markt)
        markt.refresh_from_db()
        self.assertFalse(markt.actief)

    def test_la_met_geld_erin_gaat_niet_uit(self) -> None:
        from decimal import Decimal

        from kassa.services.kaslades_beheer import KasladeFout, maak_la, zet_uit
        from kassa.tests_kastelling_model import maak_telling

        markt = maak_la(self.tenant, "Markt")
        telling = maak_telling(self.tenant)
        telling.kaslade = markt
        telling.restbedrag = Decimal("50.00")
        telling.save(update_fields=["kaslade", "restbedrag"])
        with self.assertRaisesMessage(KasladeFout, "€ 50,00"):
            zet_uit(markt)

    def test_geld_in_la_nul_zonder_telling_anders_restbedrag(self) -> None:
        from decimal import Decimal

        from kassa.services.kaslades_beheer import geld_in_la, maak_la
        from kassa.tests_kastelling_model import maak_telling

        markt = maak_la(self.tenant, "Markt")
        self.assertEqual(geld_in_la(markt), Decimal("0.00"))
        telling = maak_telling(self.tenant)
        telling.kaslade = markt
        telling.restbedrag = Decimal("12.50")
        telling.save(update_fields=["kaslade", "restbedrag"])
        self.assertEqual(geld_in_la(markt), Decimal("12.50"))


class DagomzetPerLaTests(BetalingLaTests):
    """Contant per la in de dagomzet en de boekingsregel (PLAN_KASLADES COMMIT_4)."""

    def test_contant_van_de_markt_apart_en_een_la_ongewijzigd(self) -> None:
        from decimal import Decimal

        from django.utils import timezone

        from orders.services.accounting_entries import _content_v1
        from orders.services.daily_revenue import generate_daily_revenue

        markt = Kaslade.objects.create(tenant=self.tenant, naam="Markt")
        markt_toestel = KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=self.user,
            device_token_hash="dm",
            label="Sunmi markt",
            kaslade=markt,
        )
        self._verkoop(None)
        self._verkoop(markt_toestel)
        self._verkoop(markt_toestel, method="pin")
        dag = generate_daily_revenue(self.tenant, timezone.localdate())
        regels = [r for d in dag for r in d.payment_breakdown]
        contant = sorted(
            (r.get("kaslade", ""), Decimal(r["amount"])) for r in regels if r["method"] == "contant"
        )
        self.assertEqual(contant, [("", Decimal("3.27")), (str(markt.pk), Decimal("3.27"))])
        betalingen = [p for d in dag for p in _content_v1(d)["payments"]]
        self.assertIn({"group": "contant", "amount": "3.27"}, betalingen)
        self.assertIn({"group": "contant", "amount": "3.27", "kaslade": str(markt.pk)}, betalingen)
        self.assertIn({"group": "pin", "amount": "3.27"}, betalingen)
