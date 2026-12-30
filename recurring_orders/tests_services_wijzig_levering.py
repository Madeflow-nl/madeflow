"""Wijzig geldt ook voor de klaarstaande bestelling (COMMIT_15, beslissing 8 van 29 sep 2026).

Fixtures uit `tests_services_extra_in_order`: FIXED_NOW woensdag 6 mei 2026 12:00, cutoff
18:00 + 2 dagen, vaste bestelling 2x Brood, klaarstaande bestelling voor vrijdag 8 mei
(2x Brood, nog te wijzigen).
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any
from unittest.mock import patch

from django.utils import timezone

from core.models import ActivityLog
from orders.models import Order
from recurring_orders import tests_api_extra_lines as api_tests
from recurring_orders.services.levering_wijzig import pas_regels_toe_op_klaarstaande
from recurring_orders.services.template_edit import update_template_lines
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

_ENQUEUE_EXTRA = "notifications.email_queue.enqueue.enqueue"


class _TemplateRegels:
    schedule: Any

    def _template_lines(self) -> Any:
        template = self.schedule.template
        assert template is not None
        return template.lines


class WijzigKlaarstaandTests(_TemplateRegels, _ExtraInOrderBase):
    def _wijzig(self, *regels: tuple[int, int]) -> None:
        update_template_lines(
            schedule=self.schedule,
            new_lines=[{"product_id": pid, "quantity": q} for pid, q in regels],
            actor_user=self.user,
        )

    def _aantal(self, product_id: int) -> int:
        return sum(r.quantity for r in self.klaar.lines.filter(product_id=product_id))

    def test_meer_van_hetzelfde(self) -> None:
        self._wijzig((self.brood.pk, 3))
        self.assertEqual(self._aantal(self.brood.pk), 3)

    def test_nieuw_product(self) -> None:
        self._wijzig((self.brood.pk, 2), (self.croissant.pk, 2))
        self.assertEqual(self._aantal(self.croissant.pk), 2)

    def test_minder_en_weg(self) -> None:
        self._wijzig((self.brood.pk, 1))
        self.assertEqual(self._aantal(self.brood.pk), 1)
        self._wijzig((self.croissant.pk, 1))
        self.assertEqual(self._aantal(self.brood.pk), 0)

    def test_eenmalig_deel_blijft_staan(self) -> None:
        with patch(_ENQUEUE_EXTRA):
            self._voeg_toe(self.croissant, 1)
        self._wijzig((self.brood.pk, 2), (self.croissant.pk, 2))
        self.assertEqual(self._aantal(self.croissant.pk), 3)
        self._wijzig((self.brood.pk, 2))
        self.assertEqual(self._aantal(self.croissant.pk), 1)

    def test_nieuwe_stand_niet_het_verschil(self) -> None:
        # Koude blik bevinding 4: de klaarstaande bestelling staat al op 1 brood (via Mijn
        # bestellingen). Wijzig van 2 naar 1 brood moet 1 opleveren, niet 0.
        self.klaar.lines.filter(product=self.brood).update(quantity=1)
        self._wijzig((self.brood.pk, 1))
        self.assertEqual(self._aantal(self.brood.pk), 1)

    def test_nieuwe_stand_ook_omhoog(self) -> None:
        self.klaar.lines.filter(product=self.brood).update(quantity=3)
        self._wijzig((self.brood.pk, 4))
        self.assertEqual(self._aantal(self.brood.pk), 4)

    def _generator_extra_brood(self) -> None:
        # De generator zette 1 brood eenmalig in de order (samengevoegd tot 3x), zonder
        # orderregel-verwijzing (koude blik ronde 2, bevinding 1).
        from recurring_orders.models import ScheduleExtraLine

        self.klaar.lines.filter(product=self.brood).update(quantity=3)
        ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            product=self.brood,
            quantity=1,
            created_by_actor="customer",
            consumed_at=timezone.now(),
            consumed_order=self.klaar,
        )

    def test_generator_extra_blijft_bij_meer(self) -> None:
        self._generator_extra_brood()
        self._wijzig((self.brood.pk, 3))
        self.assertEqual(self._aantal(self.brood.pk), 4)

    def test_generator_extra_blijft_bij_minder(self) -> None:
        self._generator_extra_brood()
        self._wijzig((self.brood.pk, 1))
        self.assertEqual(self._aantal(self.brood.pk), 2)

    def test_ordertotaal_volgt(self) -> None:
        voor = Order.objects.get(pk=self.klaar.pk).total
        self._wijzig((self.brood.pk, 4))
        self.assertGreater(Order.objects.get(pk=self.klaar.pk).total, voor)

    def test_na_de_cutoff_blijft_de_order_zoals_hij_was(self) -> None:
        self.klaar.delete()
        self.klaar = self._klaarstaand(date(2026, 5, 7))
        self._wijzig((self.brood.pk, 5))
        self.assertEqual(self._aantal(self.brood.pk), 2)
        self.assertEqual(self._template_lines().get().quantity, 5)

    def test_online_betaald_blijft_zoals_hij_was(self) -> None:
        Order.objects.filter(pk=self.klaar.pk).update(payment_method="mollie")
        self._wijzig((self.brood.pk, 5))
        self.assertEqual(self._aantal(self.brood.pk), 2)

    def test_capaciteit_vol_wijzigt_vaste_en_laat_order_staan(self) -> None:
        # Besluit (koude blik ronde 3): de vaste bestelling wordt wel opgeslagen,
        # de klaarstaande blijft zoals hij was en de klant krijgt de reden.
        from recurring_orders.services.levering_wijzig import wijzig_regels

        self.croissant.daily_capacity = 1
        self.croissant.save(update_fields=["daily_capacity"])
        resultaat = wijzig_regels(
            self.schedule,
            [
                {"product_id": self.brood.pk, "quantity": 2},
                {"product_id": self.croissant.pk, "quantity": 3},
            ],
            actor_user=self.user,
            actor_type="customer",
        )
        assert resultaat is not None
        self.assertFalse(resultaat.toegepast)
        self.assertTrue(resultaat.reden)
        self.assertEqual(self._aantal(self.croissant.pk), 0)
        self.assertEqual(self._aantal(self.brood.pk), 2)
        self.assertEqual(
            sorted(self._template_lines().values_list("product_id", "quantity")),
            sorted([(self.brood.pk, 2), (self.croissant.pk, 3)]),
        )

    def test_logt_activiteit(self) -> None:
        self._wijzig((self.brood.pk, 3))
        self.assertTrue(
            ActivityLog.objects.for_tenant(self.tenant)
            .filter(action="recurring_template_applied_to_order", target_id=self.klaar.pk)
            .exists()
        )

    def test_zonder_verschil_niets(self) -> None:
        self.assertIsNone(
            pas_regels_toe_op_klaarstaande(
                self.schedule,
                [{"product_id": self.brood.pk, "quantity": 2}],
                [{"product_id": self.brood.pk, "quantity": 2}],
                actor_user=self.user,
                actor_type="customer",
            )
        )


class WijzigApiTests(_TemplateRegels, api_tests.ExtraInKlaarstaandeBestellingApiTests):
    def test_capaciteit_vol_slaat_vaste_op_en_meldt_de_reden(self) -> None:
        self.croissant.daily_capacity = 1
        self.croissant.save(update_fields=["daily_capacity"])
        response = self.klant_client.post(
            f"{api_tests.ENDPOINT}{self.schedule.id}/wijzig/",
            data=json.dumps({"lines": [{"product_id": self.croissant.id, "quantity": 3}]}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertFalse(body["klaarstaande"]["toegepast"])
        self.assertEqual(body["klaarstaande"]["datum_tekst"], "vrijdag 08 mei")
        self.assertTrue(body["klaarstaande"]["reden"])
        self.assertFalse(self.klaar.lines.filter(product=self.croissant).exists())
        self.assertTrue(self._template_lines().filter(product=self.croissant).exists())

    def test_melding_klopt_niet_meer_geeft_409(self) -> None:
        from datetime import datetime

        from django.utils import timezone

        na_cutoff = timezone.make_aware(datetime(2026, 5, 6, 18, 1))
        with patch("django.utils.timezone.now", return_value=na_cutoff):
            response = self.klant_client.post(
                f"{api_tests.ENDPOINT}{self.schedule.id}/wijzig/",
                data=json.dumps(
                    {
                        "lines": [{"product_id": self.brood.id, "quantity": 5}],
                        "klaarstaande_order": self.klaar.order_number or "",
                    }
                ),
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(self._template_lines().get().quantity, 2)

    def test_locatie_melding_klopt_niet_meer_geeft_409(self) -> None:
        from datetime import datetime

        from django.utils import timezone

        from orders.models import PickupLocation

        nieuw = PickupLocation.objects.create(
            tenant=self.tenant, name="Markt", address="Markt 1, 1234 AB Teststad"
        )
        na_cutoff = timezone.make_aware(datetime(2026, 5, 6, 18, 1))
        with patch("django.utils.timezone.now", return_value=na_cutoff):
            response = self.klant_client.post(
                f"{api_tests.ENDPOINT}{self.schedule.id}/wijzig/",
                data=json.dumps(
                    {
                        "pickup_location_id": nieuw.id,
                        "klaarstaande_order": self.klaar.order_number or "",
                    }
                ),
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 409, response.content)


class VerhuisKlaarstaandTests(_ExtraInOrderBase):
    def setUp(self) -> None:
        super().setUp()
        from orders.models import PickupLocation

        self.nieuw = PickupLocation.objects.create(
            tenant=self.tenant, name="Markt", address="Markt 1, 1234 AB Teststad"
        )

    def _verhuis(self) -> None:
        from recurring_orders.services.template_edit import update_template_location

        update_template_location(
            schedule=self.schedule, new_location=self.nieuw, actor_user=self.user
        )

    def test_klaarstaande_verhuist_mee(self) -> None:
        self._verhuis()
        self.klaar.refresh_from_db()
        self.assertEqual(self.klaar.pickup_location, self.nieuw)
        self.assertTrue(
            ActivityLog.objects.for_tenant(self.tenant)
            .filter(action="recurring_template_location_applied_to_order", target_id=self.klaar.pk)
            .exists()
        )

    def test_na_de_cutoff_blijft_hij_staan(self) -> None:
        self.klaar.delete()
        vast = self._klaarstaand(date(2026, 5, 7))
        self._verhuis()
        vast.refresh_from_db()
        self.assertEqual(vast.pickup_location, self.location)

    def test_dicht_op_die_dag_verhuist_alleen_de_vaste(self) -> None:
        from recurring_orders.services.levering_wijzig import wijzig_locatie

        with patch("orders.services.available_dates.is_pickup_date_available", return_value=False):
            resultaat = wijzig_locatie(
                self.schedule, self.nieuw, actor_user=self.user, actor_type="customer"
            )
        assert resultaat is not None
        self.assertFalse(resultaat.toegepast)
        self.assertIn("niet open op de gekozen pickup-datum", resultaat.reden)
        self.klaar.refresh_from_db()
        self.schedule.refresh_from_db()
        assert self.schedule.template is not None
        self.assertEqual(self.klaar.pickup_location, self.location)
        self.assertEqual(self.schedule.template.pickup_location, self.nieuw)

    def test_verhuis_klaarstaande_naar_geeft_none_als_hij_vastligt(self) -> None:
        from recurring_orders.services.levering_wijzig import verhuis_klaarstaande_naar

        self.klaar.delete()
        self._klaarstaand(date(2026, 5, 7))
        self.assertIsNone(
            verhuis_klaarstaande_naar(
                self.schedule, self.nieuw, actor_user=self.user, actor_type="customer"
            )
        )


class ControleerVerwachteBestellingTests(_ExtraInOrderBase):
    def test_klopt_geen_fout(self) -> None:
        from recurring_orders.services.levering_wijzig import controleer_verwachte_bestelling

        controleer_verwachte_bestelling(self.schedule, self.klaar.order_number or "")
        controleer_verwachte_bestelling(self.schedule, None)

    def test_andere_bestelling_geeft_fout(self) -> None:
        from recurring_orders.services.levering import LeveringVeranderdError
        from recurring_orders.services.levering_wijzig import controleer_verwachte_bestelling

        with self.assertRaises(LeveringVeranderdError):
            controleer_verwachte_bestelling(self.schedule, "")
