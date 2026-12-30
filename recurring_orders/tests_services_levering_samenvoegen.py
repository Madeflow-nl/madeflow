"""Service `levering_samenvoegen`, direct aangeroepen (PLAN_LEVERING_ANDERE_DAG COMMIT_8).

Basis `_DatumBase`: wekelijks 2x Brood vanaf vr 15 mei, klaarstaand vr 8 mei, klok wo 6 mei
12:00. De losse bestelling heeft 1 Croissant, op rekening, op het afhaalpunt van de vaste.
"""

from __future__ import annotations

from decimal import Decimal

from orders.models import Order, PickupLocation
from recurring_orders.models import SOORT_OVERSLAAN, ScheduleExtraLine, ScheduleRunException
from recurring_orders.services.levering_datum import NieuweDagError
from recurring_orders.services.levering_samenvoegen import (
    SamenvoegVraag,
    kan_erbij,
    kies_bij_losse,
    losse_bestelling_op,
    voeg_geplande_samen,
    voeg_klaarstaande_samen,
)
from recurring_orders.tests_services_levering_datum import (
    DI_12,
    DO_14,
    DO_21,
    VR_8,
    VR_15,
    VR_22,
    _DatumBase,
)


class _LosseBase(_DatumBase):
    def setUp(self) -> None:
        super().setUp()
        self.locatie = self.location
        self.losse = self._order(DO_21)
        self._regel(self.losse, self.croissant, 1, Decimal("2.00"))
        self.losse.recalculate_totals()

    def _regels(self, order: Order) -> list[tuple[str, int]]:
        return sorted((str(r.product), r.quantity) for r in order.lines.select_related("product"))


class LosseBestellingKiezenTests(_LosseBase):
    def test_alleen_open_losse_bestellingen_op_hetzelfde_afhaalpunt(self) -> None:
        self.assertEqual(losse_bestelling_op(self.schedule, self.locatie, DO_21), self.losse)
        ander = PickupLocation.objects.create(tenant=self.tenant, name="Markt", address="Plein 1")
        Order.objects.filter(pk=self.losse.pk).update(pickup_location=ander)
        self.assertIsNone(losse_bestelling_op(self.schedule, self.locatie, DO_21))
        Order.objects.filter(pk=self.losse.pk).update(
            pickup_location=self.locatie, status="cancelled"
        )
        self.assertIsNone(losse_bestelling_op(self.schedule, self.locatie, DO_21))
        # Een bestelling uit de vaste bestelling zelf is nooit "los".
        self.assertIsNone(losse_bestelling_op(self.schedule, self.locatie, VR_8))

    def test_kan_erbij_alleen_op_rekening_en_niet_gefactureerd(self) -> None:
        self.assertTrue(kan_erbij(self.losse))
        for velden in ({"payment_method": "mollie"}, {"payment_method": "contant"}):
            with self.subTest(**velden):
                Order.objects.filter(pk=self.losse.pk).update(**velden)
                self.losse.refresh_from_db()
                self.assertFalse(kan_erbij(self.losse))

    def test_keuze_none_vraagt_false_is_apart_true_geeft_de_losse(self) -> None:
        with self.assertRaises(SamenvoegVraag) as vraag:
            kies_bij_losse(self.schedule, self.locatie, DO_21, None)
        self.assertEqual((vraag.exception.order, vraag.exception.kan_erbij), (self.losse, True))
        self.assertIn("al een bestelling", str(vraag.exception))
        self.assertIsNone(kies_bij_losse(self.schedule, self.locatie, DO_21, False))
        self.assertEqual(kies_bij_losse(self.schedule, self.locatie, DO_21, True), self.losse)
        self.assertIsNone(kies_bij_losse(self.schedule, self.locatie, DO_14, None))

    def test_ja_terwijl_het_niet_kan_vraagt_opnieuw_zonder_erbij(self) -> None:
        Order.objects.filter(pk=self.losse.pk).update(payment_method="mollie")
        with self.assertRaises(SamenvoegVraag) as vraag:
            kies_bij_losse(self.schedule, self.locatie, DO_21, True)
        self.assertFalse(vraag.exception.kan_erbij)


class VoegSamenTests(_LosseBase):
    def test_geplande_regels_bij_de_losse_en_ritmedag_overgeslagen(self) -> None:
        voor = self.losse.total
        self.assertEqual(
            voeg_geplande_samen(self.schedule, VR_22, self.losse, self.user, "customer"),
            self.losse,
        )
        self.assertEqual(self._regels(self.losse), [("Brood", 2), ("Croissant", 1)])
        self.losse.refresh_from_db()
        self.assertGreater(self.losse.total, voor)
        uitz = ScheduleRunException.objects.get(run_date=VR_22)
        self.assertEqual((uitz.soort, uitz.samengevoegd_met), (SOORT_OVERSLAAN, self.losse))
        self.assertIsNotNone(uitz.afgehandeld_op)

    def test_volgende_keer_neemt_extra_mee_en_schuift_door(self) -> None:
        Order.objects.filter(pk=self.losse.pk).update(pickup_date=DO_14)
        self.losse.refresh_from_db()
        extra = ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            product=self.croissant,
            quantity=3,
            created_by_actor="customer",
        )
        voeg_geplande_samen(self.schedule, VR_15, self.losse, self.user, "customer")
        self.assertEqual(self._regels(self.losse), [("Brood", 2), ("Croissant", 4)])
        extra.refresh_from_db()
        self.assertEqual(extra.consumed_order, self.losse)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, VR_22)

    def test_past_niet_dan_verandert_er_niets(self) -> None:
        self._capaciteit(1)
        with self.assertRaisesRegex(NieuweDagError, "past deze levering er niet meer bij"):
            voeg_geplande_samen(self.schedule, VR_22, self.losse, self.user, "customer")
        self.assertEqual(self._regels(self.losse), [("Croissant", 1)])
        self.assertFalse(ScheduleRunException.objects.exists())

    def test_klaarstaande_gaat_erbij_en_vervalt(self) -> None:
        Order.objects.filter(pk=self.losse.pk).update(pickup_date=DI_12)
        self.losse.refresh_from_db()
        voeg_klaarstaande_samen(self.schedule, self.klaar, VR_8, self.losse, self.user, "customer")
        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.status, "cancelled")
        self.assertIn(("Croissant", 1), self._regels(self.losse))
        self.assertEqual(
            ScheduleRunException.objects.get(run_date=VR_8).samengevoegd_met, self.losse
        )

    def test_losse_die_intussen_betaald_is_weigert(self) -> None:
        Order.objects.filter(pk=self.losse.pk).update(payment_method="mollie")
        with self.assertRaisesRegex(NieuweDagError, "kan er niets meer bij"):
            voeg_geplande_samen(self.schedule, VR_22, self.losse, self.user, "customer")
        self.assertFalse(ScheduleRunException.objects.exists())


class PlanSamenvoegMailTests(_LosseBase):
    def test_na_commit_een_mail_met_vaste_sleutel(self) -> None:
        from unittest.mock import patch

        from recurring_orders.services.levering_samenvoegen import plan_samenvoeg_mail

        with (
            patch("notifications.email_queue.enqueue.enqueue") as enqueue,
            self.captureOnCommitCallbacks(execute=True),
        ):
            plan_samenvoeg_mail(self.schedule, self.losse, VR_22)
        enqueue.assert_called_once()
        kwargs = enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], "recurring_levering_samengevoegd")
        self.assertEqual(kwargs["recipient"], self.customer.email)
        self.assertEqual(
            kwargs["idempotency_key"], f"levering-samengevoegd:{self.schedule.id}:2026-05-22"
        )


class SamenvoegenZonderPrijsTests(_LosseBase):
    """E2E test 4 dec 2026: een product zonder prijs voor de klant werd een regel van 0,00."""

    def test_product_zonder_prijs_voor_de_klant_weigert(self) -> None:
        from products.models import ProductPrice

        ProductPrice.objects.filter(product=self.brood).update(is_available=False)
        with self.assertRaisesRegex(NieuweDagError, "past deze levering er niet meer bij"):
            voeg_geplande_samen(self.schedule, VR_22, self.losse, self.user, "customer")
        self.assertEqual(self._regels(self.losse), [("Croissant", 1)])
        self.assertFalse(ScheduleRunException.objects.exists())
