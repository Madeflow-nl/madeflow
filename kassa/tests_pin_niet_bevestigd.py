"""De kassa en een niet bevestigde pin (CCV_9c): eigen staat, nooit betaald vanuit de kassa."""

from __future__ import annotations

from pathlib import Path

from django.conf import settings

from kassa.services.checkout import qr_sale_state
from kassa.tests_pin_ccv import CcvKassaFixture
from orders.models import Order
from payments.models import Payment

_ONBEKEND = "8.00"  # dit bedrag laat de nagebootste CCV "weet ik niet" antwoorden


class NietBevestigdStaatTests(CcvKassaFixture):
    def niet_bevestigd(self) -> Payment:
        payment = self.gestart(_ONBEKEND)
        self.assertEqual(self.status(payment), "unconfirmed")
        return payment

    def test_statuscheck_geeft_een_eigen_staat_en_blijft_die_geven(self) -> None:
        payment = self.niet_bevestigd()

        self.assertEqual(self.status(payment), "unconfirmed")
        self.assertEqual(payment.status, "pending")
        self.assertNotEqual(self.bestelling(payment).status, "completed")

    def test_lopende_pin_blijft_wachten(self) -> None:
        payment = self.gestart("11.00")  # CCV antwoordt pas na een vertraging

        self.assertEqual(self.status(payment), "waiting")

    def test_betaalde_pin_blijft_betaald(self) -> None:
        self.assertEqual(self.status(self.gestart("20.00")), "paid")

    def test_mislukte_pin_blijft_mislukt(self) -> None:
        self.assertEqual(self.status(self.gestart("5.00")), "failed")

    def test_afhaal_en_tafel_krijgen_dezelfde_staat(self) -> None:
        """Die orders blijven zelf leven; de laatste pin bepaalt wat de kassa toont."""
        payment = self.niet_bevestigd()
        order = self.bestelling(payment)

        for status in ("ready_pickup", "processing"):
            with self.subTest(status=status):
                Order.objects.filter(pk=order.pk).update(status=status)
                order.refresh_from_db()
                self.assertEqual(qr_sale_state(order), "unconfirmed")

    def test_opnieuw_pinnen_start_een_nieuwe_poging_en_de_oude_blijft_opzij(self) -> None:
        oud = self.niet_bevestigd()

        nieuw = self.gestart("20.00")

        self.assertNotEqual(nieuw.pk, oud.pk)
        self.assertEqual(self.status(nieuw), "paid")
        oud.refresh_from_db()
        self.assertEqual(oud.status, "pending")
        self.assertIsNotNone(oud.pos_set_aside_at)
        self.assertIsNotNone(oud.pos_needs_human_at)

    def test_nieuwe_poging_op_dezelfde_order_is_leidend(self) -> None:
        oud = self.niet_bevestigd()
        order = self.bestelling(oud)
        Payment.objects.create(order=order, amount=oud.amount, method="cash", status="pending")

        self.assertEqual(qr_sale_state(order), "waiting")

    def test_afbreken_vanuit_de_kassa_maakt_hem_niet_betaald(self) -> None:
        payment = self.niet_bevestigd()

        self.annuleer(payment)

        payment.refresh_from_db()
        self.assertNotEqual(payment.status, "paid")
        self.assertNotEqual(self.bestelling(payment).status, "completed")


class MeldingVanafDeKassaTests(CcvKassaFixture):
    def test_statuscheck_op_de_kassa_host_maakt_de_melding_voor_de_eigenaar(self) -> None:
        """Koude blik 22 nov 2026: op de kassa-host bestaat de namespace ``orders`` niet."""
        from alerts.models import Alert

        payment = self.gestart(_ONBEKEND)

        self.assertEqual(self.status(payment), "unconfirmed")

        melding = Alert.objects.get(tenant=self.tenant, alert_type="pin_unconfirmed")
        self.assertEqual(melding.link, "/orders/pin-niet-bevestigd/")
        self.assertEqual(melding.related_object_id, payment.pk)


class KassaKanNietBevestigenTests(CcvKassaFixture):
    def test_geen_kassacode_roept_het_bevestigen_van_de_eigenaar_aan(self) -> None:
        """Bevestigen is van de eigenaar (backoffice); de kassa heeft er geen weg naartoe."""
        kassa = Path(settings.BASE_DIR) / "kassa"
        verdacht = [
            str(pad.relative_to(settings.BASE_DIR))
            for pad in kassa.rglob("*.py")
            if "tests" not in pad.name
            and (
                "confirm_unconfirmed_pin" in pad.read_text()
                or "mark_pin_attempt_paid" in pad.read_text()
            )
        ]

        self.assertEqual(verdacht, [])

    def test_het_scherm_heeft_geen_knop_om_op_betaald_te_zetten(self) -> None:
        html = (Path(settings.BASE_DIR) / "templates/kassa/verkoop.html").read_text()
        paneel = html[html.index("checkoutStep === 'pin_unconfirmed'") :]
        paneel = paneel[: paneel.index("pin_timeout")]

        self.assertIn("Reken dit niet als betaald.", paneel)
        self.assertEqual(paneel.count("<button"), 3)
        for woord in ("betaald zetten", "Toch betaald", "Gelukt", "<input", "<textarea"):
            with self.subTest(woord=woord):
                self.assertNotIn(woord, paneel)
