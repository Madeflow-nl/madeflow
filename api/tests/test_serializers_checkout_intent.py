from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User

from accounts.models import CustomerAccount
from api.serializers.webshop_order import RecurringCheckoutIntentInputSerializer
from api.tests._base import OrderCreateEndpointTestBase
from orders.models import Order
from recurring_orders.models import RecurringCheckoutIntent


class RecurringCheckoutIntentInputSerializerApiTests(OrderCreateEndpointTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.user = User.objects.create_user(username="checkout@example.com")
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.existing_customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        self.existing_customer.price_category = self.retail
        self.existing_customer.save(update_fields=["price_category"])
        self.client.force_authenticate(user=self.user)  # type: ignore[attr-defined]
        turnstile = patch("api.views.webshop_order.verify_turnstile", return_value=True)
        turnstile.start()
        self.addCleanup(turnstile.stop)

    def _data(self) -> dict[str, object]:
        data = self._pickup_order_data()
        pickup_date = date.fromisoformat(str(data["pickup_date"]))
        data["idempotency_key"] = str(uuid4())
        data["recurring_intent"] = {
            "frequency": "weekly",
            "weekday_mask": [],
            "interval_days": None,
            "start_date": (pickup_date + timedelta(days=7)).isoformat(),
            "payment_method": "",
        }
        return data

    def test_zonder_intentie_blijft_checkout_ongewijzigd(self) -> None:
        self.client.force_authenticate(user=None)  # type: ignore[attr-defined]
        response = self.client.post("/api/orders/", self._pickup_order_data(), format="json")
        self.assertEqual(response.status_code, 201, response.json())
        self.assertEqual(RecurringCheckoutIntent.objects.count(), 0)

    def test_intentie_wordt_pending_aan_accountklant_en_order_gebonden(self) -> None:
        data = self._data()
        data["customer_email"] = "gemanipuleerd@example.com"
        response = self.client.post("/api/orders/", data, format="json")
        self.assertEqual(response.status_code, 201, response.json())
        order = Order.objects.get(pk=response.json()["order_id"])
        intent = RecurringCheckoutIntent.objects.get(source_order=order)
        self.assertEqual(order.customer_id, self.account.customer_id)
        self.assertEqual(intent.customer_id, self.account.customer_id)

    def test_clientgestuurde_klant_of_order_wordt_geweigerd(self) -> None:
        for forbidden in ("customer", "template_order"):
            with self.subTest(forbidden=forbidden):
                data = self._data()
                assert isinstance(data["recurring_intent"], dict)
                data["recurring_intent"][forbidden] = 99999
                response = self.client.post("/api/orders/", data, format="json")
                self.assertEqual(response.status_code, 400)
        self.assertEqual(Order.objects.count(), 0)

    def test_delivery_en_gelijke_startdatum_worden_geweigerd(self) -> None:
        delivery = self._delivery_order_data()
        delivery["recurring_intent"] = self._data()["recurring_intent"]
        self.assertEqual(self.client.post("/api/orders/", delivery, format="json").status_code, 400)

        same_date = self._data()
        assert isinstance(same_date["recurring_intent"], dict)
        same_date["recurring_intent"]["start_date"] = same_date["pickup_date"]
        self.assertEqual(
            self.client.post("/api/orders/", same_date, format="json").status_code,
            400,
        )
        self.assertEqual(Order.objects.count(), 0)

    def test_vaste_dag_waarop_het_afhaalpunt_dicht_is_wordt_geweigerd(self) -> None:
        """Koude blik 5 okt: weigeren vóór de betaling, niet stil bij het afrekenen."""
        data = self._data()
        pickup = date.fromisoformat(str(data["pickup_date"]))
        self.location.open_days = [pickup.isoweekday()]  # alleen de afhaaldag zelf
        self.location.save(update_fields=["open_days"])
        intent = data["recurring_intent"]
        assert isinstance(intent, dict)
        intent["start_date"] = (pickup + timedelta(days=8)).isoformat()  # dag erna: dicht
        response = self.client.post("/api/orders/", data, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("dicht", str(response.json()["recurring_intent"]["start_date"]))
        self.assertEqual(RecurringCheckoutIntent.objects.count(), 0)
        self.assertFalse(Order.objects.exists())

    def test_startdatum_in_het_verleden_wordt_geweigerd(self) -> None:
        data = self._data()
        intent = data["recurring_intent"]
        assert isinstance(intent, dict)
        intent["start_date"] = (date.today() - timedelta(days=1)).isoformat()

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 400, response.json())
        self.assertIn("verleden", str(response.json()["recurring_intent"]["start_date"]))
        self.assertEqual(RecurringCheckoutIntent.objects.count(), 0)

    def test_gelijke_checkoutreplay_geeft_dezelfde_order_en_intentie(self) -> None:
        data = self._data()
        # Inclusief server-side scheduleactivatie voor de direct geaccepteerde
        # COD-order. Het 9-querybudget bewijst dat replay dezelfde terminale
        # intentie leest zonder tweede activatiepoging of duplicaat. 81 -> 83 op
        # 14 sep 2026: de tijdelijke-locatiecheck (buitendeur + create_schedule-vangnet).
        # 83 -> 85 op 23 sep 2026: de boeking-vooraf-check bij COD (buitendeur + vangnet).
        # 85 -> 86 op 25 sep 2026: save_checkout_intent weigert een opgeslagen cadeauorder.
        # 86 -> 87 op 25 sep 2026: create_schedule weigert een cadeauorder als bron (spec 27).
        # 87 -> 89 op 28 sep 2026: create_schedule weigert een bron met een hoofdproduct
        # dat alleen via een variant te bestellen is (twee vaste queries per afspraak:
        # de regel-ids en de check).
        # 89 -> 90 op 5 okt 2026: create_schedule toetst of de eerste dag kan (afhaalpunt
        # open, producten te krijgen; één vaste query voor de regels met producten).
        # 90 -> 95 op 5 okt 2026 (koude blik): dezelfde toets aan de buitendeur (afhaalpunt
        # en producten), in het intentievangnet en bij het afrekenen (eerste haalbare
        # ritmedag), plus het afhaalpunt van de bron. Vijf vaste queries, niet per regel.
        # 95 -> 97 op 14 okt 2026: recepten per mail: buitendeur en vangnet kijken of er een digitaal
        # product in zit (orders/services/digitaal.py, 1 query per laag).
        # +1 op 14 okt 2026 (COMMIT_07): bij verwerken kijkt de order of er recepten
        # per mail in zitten (orders/services/recept_mail.py, 1 query).
        # 98 -> 99 op 19 nov 2026: een klant die zelf start komt op rekening; de COD-bron
        # zet de template van cod naar on_account (betaalwijze_afspraak, 1 UPDATE).
        with self.assertNumQueries(99):
            first = self.client.post("/api/orders/", data, format="json")
        # 9 -> 10: de buitendeur-check op een tijdelijke locatie draait ook bij replay.
        # 10 -> 11: de boeking-vooraf-check aan de buitendeur draait ook bij replay.
        # 11 -> 13: cadeaubinding van de opgeslagen order (replay + intentievangnet).
        # 13 -> 15 (5 okt 2026): de eerste-dag-toets aan de buitendeur draait ook bij replay.
        # 15 -> 16 op 14 okt 2026: de buitendeur-check op recepten per mail draait ook
        # bij replay (orders/services/digitaal.py, 1 query).
        with self.assertNumQueries(16):
            second = self.client.post("/api/orders/", data, format="json")
        self.assertEqual((first.status_code, second.status_code), (201, 200))
        self.assertEqual(second.json()["order_id"], first.json()["order_id"])
        self.assertEqual(RecurringCheckoutIntent.objects.count(), 1)

    def test_afwijkende_checkoutreplay_wordt_geweigerd(self) -> None:
        data = self._data()
        self.client.post("/api/orders/", data, format="json")
        assert isinstance(data["recurring_intent"], dict)
        data["recurring_intent"]["frequency"] = "monthly"
        second = self.client.post("/api/orders/", data, format="json")
        self.assertEqual(second.status_code, 400)
        self.assertEqual(RecurringCheckoutIntent.objects.count(), 1)


class RecurringCheckoutIntentConsentSerializerTests(OrderCreateEndpointTestBase):
    """Incasso vraagt een aangevinkte toestemming (PLAN_VASTE_BESTELLING_ALS_GAST COMMIT_04)."""

    def _intent(self, **overrides: object) -> dict[str, object]:
        data: dict[str, object] = {
            "frequency": "weekly",
            "start_date": (date.today() + timedelta(days=14)).isoformat(),
            "payment_method": "direct_debit",
        }
        data.update(overrides)
        return data

    def test_incasso_zonder_vinkje_wordt_geweigerd(self) -> None:
        serializer = RecurringCheckoutIntentInputSerializer(data=self._intent())

        self.assertFalse(serializer.is_valid())
        self.assertEqual(
            serializer.errors["direct_debit_consent"],
            ["Vink dit aan om je vaste bestelling te starten."],
        )

    def test_incasso_met_uitgevinkt_vinkje_wordt_geweigerd(self) -> None:
        serializer = RecurringCheckoutIntentInputSerializer(
            data=self._intent(direct_debit_consent=False)
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("direct_debit_consent", serializer.errors)

    def test_incasso_met_vinkje_is_geldig(self) -> None:
        serializer = RecurringCheckoutIntentInputSerializer(
            data=self._intent(direct_debit_consent=True)
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertIs(serializer.validated_data["direct_debit_consent"], True)

    def test_op_rekening_heeft_geen_vinkje_nodig(self) -> None:
        for payment_method in ("on_account", ""):
            with self.subTest(payment_method=payment_method):
                serializer = RecurringCheckoutIntentInputSerializer(
                    data=self._intent(payment_method=payment_method)
                )
                self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_api_geeft_nette_400_zonder_order(self) -> None:
        turnstile = patch("api.views.webshop_order.verify_turnstile", return_value=True)
        turnstile.start()
        self.addCleanup(turnstile.stop)
        data = self._pickup_order_data()
        data["recurring_intent"] = self._intent(
            start_date=(
                date.fromisoformat(str(data["pickup_date"])) + timedelta(days=7)
            ).isoformat()
        )

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 400, response.json())
        self.assertEqual(
            response.json()["recurring_intent"]["direct_debit_consent"],
            ["Vink dit aan om je vaste bestelling te starten."],
        )
        self.assertEqual(Order.objects.count(), 0)
