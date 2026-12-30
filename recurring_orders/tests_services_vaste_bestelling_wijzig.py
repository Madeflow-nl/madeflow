"""Service-tests: `wijzig_vaste_bestelling` wijzigt alles in één keer (COMMIT_02).

Fixtures uit `tests_services_extra_in_order`: FIXED_NOW woensdag 6 mei 2026 12:00, cutoff
18:00 + 2 dagen, vaste bestelling 2x Brood wekelijks, volgende keer vrijdag 15 mei,
klaarstaande bestelling voor vrijdag 8 mei (nog te wijzigen).
"""

from __future__ import annotations

from datetime import date
from typing import Any
from unittest.mock import patch

from core.models import ActivityLog
from core.models.audit_log import ActorType
from orders.models import PickupLocation
from recurring_orders.models import OrderSchedule
from recurring_orders.services.levering import LeveringVeranderdError
from recurring_orders.services.template_edit import (
    InvalidLocationForTenantError,
    InvalidProductForTemplateError,
    update_next_run_date,
)
from recurring_orders.services.vaste_bestelling_wijzig import (
    Ritme,
    WijzigUitkomst,
    wijzig_vaste_bestelling,
)
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

_DATUM_MAIL = "recurring_orders.services.template_edit._mail_verhuisde_bestelling"


class _WijzigBase(_ExtraInOrderBase):
    def setUp(self) -> None:
        super().setUp()
        self.winkel = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", address="Markt 1, 1234 AB Teststad"
        )

    def _wijzig(self, **kwargs: Any) -> WijzigUitkomst:
        kwargs.setdefault("actor_user", self.user)
        return wijzig_vaste_bestelling(self.schedule, **kwargs)

    def _vers(self) -> OrderSchedule:
        return OrderSchedule.objects.get(pk=self.schedule.pk)

    def _aantal_brood(self) -> int:
        template = self._vers().template
        assert template is not None
        return sum(r.quantity for r in template.lines.filter(product=self.brood))


class WijzigVasteBestellingTests(_WijzigBase):
    def test_alle_vier_in_een_aanroep(self) -> None:
        self.klaar.delete()

        uitkomst = self._wijzig(
            locatie=self.winkel,
            ritme=Ritme("biweekly"),
            datum=date(2026, 5, 23),
            regels=[{"product_id": self.brood.pk, "quantity": 3}],
        )

        self.assertEqual(uitkomst.onderdelen, ["afhaalpunt", "ritme", "regels", "volgende_keer"])
        vers = self._vers()
        assert vers.template is not None
        self.assertEqual(vers.template.pickup_location_id, self.winkel.pk)
        self.assertEqual(vers.frequency, "biweekly")
        self.assertEqual(vers.next_run_date, date(2026, 5, 23))
        self.assertEqual(self._aantal_brood(), 3)

    def test_fout_in_regels_draait_alles_terug(self) -> None:
        self.croissant.is_active = False
        self.croissant.save(update_fields=["is_active"])

        with self.assertRaises(InvalidProductForTemplateError):
            self._wijzig(
                locatie=self.winkel,
                ritme=Ritme("biweekly"),
                regels=[{"product_id": self.croissant.pk, "quantity": 1}],
            )

        vers = self._vers()
        assert vers.template is not None
        self.assertEqual(vers.template.pickup_location_id, self.location.pk)
        self.assertEqual(vers.frequency, "weekly")
        self.assertEqual(self._aantal_brood(), 2)
        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.pickup_location_id, self.location.pk)

    def test_alleen_echte_veranderingen(self) -> None:
        uitkomst = self._wijzig(
            locatie=self.location,
            ritme=Ritme("weekly", weekday_mask=[3]),
            datum=self.schedule.next_run_date,
            regels=[{"product_id": self.brood.pk, "quantity": 2}],
        )

        self.assertEqual(uitkomst.veranderingen, [])
        self.assertFalse(ActivityLog.objects.filter(action="recurring_schedule_changed").exists())

        uitkomst = self._wijzig(regels=[{"product_id": self.brood.pk, "quantity": 4}])
        self.assertEqual(uitkomst.onderdelen, ["regels"])
        oud, nieuw = uitkomst.veranderingen[0].oud, uitkomst.veranderingen[0].nieuw
        self.assertEqual((oud[0]["quantity"], nieuw[0]["quantity"]), (2, 4))

    def test_klaarstaande_gaat_mee_met_regels(self) -> None:
        uitkomst = self._wijzig(regels=[{"product_id": self.brood.pk, "quantity": 3}])

        assert uitkomst.klaarstaande is not None
        self.assertTrue(uitkomst.klaarstaande.toegepast)
        self.assertEqual(sum(r.quantity for r in self.klaar.lines.all()), 3)


class WijzigVasteBestellingMailTests(_WijzigBase):
    def test_datum_en_regels_geven_geen_losse_datum_mail(self) -> None:
        with patch(_DATUM_MAIL) as mailer, self.captureOnCommitCallbacks(execute=True):
            uitkomst = self._wijzig(
                datum=date(2026, 5, 9), regels=[{"product_id": self.brood.pk, "quantity": 3}]
            )

        self.assertIsNotNone(uitkomst.verhuisd, "de klaarstaande hoort mee te verhuizen")
        self.assertEqual(mailer.call_count, 0)

    def test_los_verzetten_mailt_nog_wel(self) -> None:
        """Controle op het patch-doel: het oude pad mailt nog."""
        with patch(_DATUM_MAIL) as mailer, self.captureOnCommitCallbacks(execute=True):
            update_next_run_date(self.schedule, date(2026, 5, 9), actor_user=self.user)

        self.assertEqual(mailer.call_count, 1)


class WijzigVasteBestellingWeigerTests(_WijzigBase):
    def test_verkeerde_verwachte_bestelling_is_409_en_wijzigt_niets(self) -> None:
        with self.assertRaises(LeveringVeranderdError):
            self._wijzig(
                verwacht_order="ANDERS",
                regels=[{"product_id": self.brood.pk, "quantity": 3}],
            )
        self.assertEqual(self._aantal_brood(), 2)

    def test_geen_lege_vaste_bestelling(self) -> None:
        with self.assertRaises(InvalidProductForTemplateError):
            self._wijzig(regels=[])
        self.assertEqual(self._aantal_brood(), 2)

    def test_locatie_van_andere_bakkerij(self) -> None:
        vreemd = PickupLocation.objects.create(
            tenant=self.other_tenant, name="Elders", address="Elders 1, 9999 ZZ Ergens"
        )

        with self.assertRaises(InvalidLocationForTenantError):
            self._wijzig(locatie=vreemd, regels=[{"product_id": self.brood.pk, "quantity": 3}])

        vers = self._vers()
        assert vers.template is not None
        self.assertEqual(vers.template.pickup_location_id, self.location.pk)
        self.assertEqual(self._aantal_brood(), 2)


class WijzigVasteBestellingLogTests(_WijzigBase):
    def _log(self) -> ActivityLog:
        log: ActivityLog = ActivityLog.objects.filter(action="recurring_schedule_changed").latest(
            "id"
        )
        return log

    def test_klant_in_log(self) -> None:
        self._wijzig(regels=[{"product_id": self.brood.pk, "quantity": 3}])

        log = self._log()
        self.assertEqual(log.target_id, self.schedule.pk)
        self.assertEqual(log.changes, {"onderdelen": ["regels"], "door": "klant"})

    def test_medewerker_in_log(self) -> None:
        self._wijzig(locatie=self.winkel, actor_type=ActorType.STAFF)

        self.assertEqual(self._log().changes, {"onderdelen": ["afhaalpunt"], "door": "medewerker"})
