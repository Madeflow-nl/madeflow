"""Geld dat alsnog binnenkomt op een afgeschreven CCV-pin (koude blik blok B, bevinding 4).

De eigenaar koos "Niet binnen" bij een niet bevestigde pin; de betaling is daarna dood.
Betaalt de klant toch nog (of zet de helpdesk van CCV de transactie alsnog op gelukt), dan
mag dat nooit stil blijven: de eigenaar krijgt de melding "Pinbetaling alsnog binnen".
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.utils import timezone

from alerts.models import Alert
from core.test_base import FrozenTimeMixin
from payments.ccv_cleanup import WRITTEN_OFF_WATCH, refresh_pending_ccv_payments
from payments.ccv_notifications import OUTCOME_IGNORED, handle_notification
from payments.models import Payment
from payments.pin_alerts import ALERT_PAID_AFTER_DEAD
from payments.tests_ccv_notification_handling import _PinBijCcv

_TIEN_SECONDEN = timedelta(seconds=10)


class _Afgeschreven(FrozenTimeMixin, _PinBijCcv):
    bedrag = "9.00"  # bij de nagebootste CCV gelukt na tien seconden

    def schrijf_af(self, *, niet_bevestigd: bool = True, dagen_geleden: int = 0) -> None:
        moment = timezone.now() - timedelta(days=dagen_geleden)
        Payment.objects.filter(pk=self.payment.pk).update(
            status="failed",
            pos_needs_human_at=moment if niet_bevestigd else None,
            updated_at=moment,
        )
        self.payment.refresh_from_db()

    def ronde(self) -> Any:
        return refresh_pending_ccv_payments(
            older_than=timezone.now() + timedelta(minutes=1), limit=50
        )

    def meldingen(self) -> int:
        return Alert.objects.filter(tenant=self.tenant, alert_type=ALERT_PAID_AFTER_DEAD).count()

    def lezingen(self) -> int:
        return sum(1 for methode, pad in self.ccv.requests if pad.startswith("/transaction"))


class OpruimtaakTests(_Afgeschreven):
    def test_klant_betaalt_na_afschrijven_en_de_eigenaar_krijgt_een_melding(self) -> None:
        self.schrijf_af()
        self.ccv.advance(_TIEN_SECONDEN)

        self.ronde()
        self.ronde()

        self.assertEqual(self.meldingen(), 1)  # één melding, ook na een tweede ronde
        self.assertEqual(self.stand(), ("failed", "pending"))  # niets stil op betaald gezet

    def test_nog_niet_betaald_bij_ccv_geeft_geen_melding_en_verandert_niets(self) -> None:
        self.schrijf_af()

        self.ronde()

        self.assertEqual(self.lezingen(), 1)
        self.assertEqual(self.meldingen(), 0)
        self.assertEqual(self.stand()[0], "failed")

    def test_gewoon_mislukte_pin_wordt_niet_nagelopen(self) -> None:
        """Alleen wat de eigenaar zonder zekerheid afschreef; een bewezen mislukte pin niet."""
        self.schrijf_af(niet_bevestigd=False)
        self.ccv.advance(_TIEN_SECONDEN)

        self.ronde()

        self.assertEqual(self.lezingen(), 0)
        self.assertEqual(self.meldingen(), 0)

    def test_na_de_wachttijd_wordt_er_niet_meer_gelezen(self) -> None:
        self.schrijf_af(dagen_geleden=WRITTEN_OFF_WATCH.days + 1)
        self.ccv.advance(_TIEN_SECONDEN)

        self.ronde()

        self.assertEqual(self.lezingen(), 0)

    def test_afgeschreven_pin_van_een_andere_bakkerij_meldt_daar_niet_hier(self) -> None:
        self.schrijf_af()
        self.ccv.advance(_TIEN_SECONDEN)

        self.ronde()

        self.assertFalse(Alert.objects.filter(tenant=self.other_tenant).exists())


class NotificatieTests(_Afgeschreven):
    def test_statuswijziging_op_een_afgeschreven_pin_leest_bij_ccv_en_meldt(self) -> None:
        self.schrijf_af()
        self.ccv.advance(_TIEN_SECONDEN)

        uitkomst = handle_notification(self.payment, self.status())

        self.assertEqual(uitkomst, OUTCOME_IGNORED)  # er landt niets, er wordt alleen gemeld
        self.assertEqual(self.lezingen(), 1)
        self.assertEqual(self.meldingen(), 1)
        self.assertEqual(self.stand()[0], "failed")

    def test_terminalmelding_op_een_afgeschreven_pin_kost_geen_aanroep(self) -> None:
        self.schrijf_af()

        handle_notification(self.payment, self.melding("Bied de kaart aan", 3))

        self.assertEqual(self.lezingen(), 0)
