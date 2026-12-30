"""Weigerteksten van de lade (levering/) in de taal van de klant (61T028).

Basis `_ExtraInOrderBase` (wekelijks 2x Brood vanaf vr 15 mei, klaarstaand vr 8 mei).
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client
from django.utils import translation
from django.utils.translation import gettext

from accounts.models import CustomerAccount
from core.models import TenantStaff
from customers.models import Customer
from orders.models import PickupLocation
from recurring_orders.models import OrderSchedule
from recurring_orders.services.levering import VERANDERD_MELDING
from recurring_orders.services.levering_scope import (
    GeenLeveringError,
    _toets_geplande_datum,
    wijzig_alleen_deze,
    wijzig_deze_en_volgende,
)
from recurring_orders.services.template_edit import InvalidProductForTemplateError
from recurring_orders.services.vaste_bestelling_wijzig import _voorwaarden
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

ENDPOINT = "/api/order-schedules/"


class LadeWeigertekstenTaalTests(_ExtraInOrderBase):
    def setUp(self) -> None:
        super().setUp()
        self.klant_user = User.objects.create_user(username="klanttaal", password="pw")
        TenantStaff.objects.filter(user=self.klant_user).delete()
        CustomerAccount.objects.filter(customer=self.customer).update(user=self.klant_user)
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        self.klant = Client()
        self.klant.login(username="klanttaal", password="pw")

    def _post(self, taal: str, data: dict[str, Any]) -> Any:
        # Ingelogd wint de profieltaal van de klant (COMMIT_21).
        Customer.objects.filter(pk=self.customer.pk).update(language_preference=taal)
        with patch("notifications.email_queue.enqueue.enqueue"):
            return self.klant.post(
                f"{ENDPOINT}{self.schedule.id}/levering/",
                data=json.dumps(data),
                content_type="application/json",
                HTTP_HOST=self.tenant.domain,
            )

    def test_geen_levering_in_het_duits_en_nl_ongewijzigd(self) -> None:
        data = {"run_date": "2026-05-23", "scope": "alleen_deze", "actie": "overslaan"}
        de = self._post("de", data)
        self.assertEqual(de.status_code, 400)
        self.assertEqual(
            de.json()["detail"],
            "An diesem Tag gibt es keine Lieferung deiner wiederkehrenden Bestellung.",
        )
        nl = self._post("nl", data)
        self.assertEqual(
            nl.json()["detail"], "Op die dag is er geen levering van je vaste bestelling."
        )

    def test_vaste_bestelling_loopt_niet_in_het_frans(self) -> None:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(is_active=False)
        fr = self._post(
            "fr", {"run_date": "2026-05-22", "scope": "alleen_deze", "actie": "overslaan"}
        )
        self.assertEqual(fr.status_code, 409)
        self.assertEqual(fr.json()["detail"], "Cette commande récurrente n’est pas active.")

    def test_service_weigert_in_de_actieve_taal(self) -> None:
        with translation.override("en"):
            with self.assertRaisesMessage(
                GeenLeveringError, "Choose at least one product for this delivery."
            ):
                wijzig_alleen_deze(
                    self.schedule, date(2026, 5, 22), actie="regels", regels=[], actor_user=None
                )
            with self.assertRaisesMessage(
                GeenLeveringError, "Choose at least one product for your recurring order."
            ):
                wijzig_deze_en_volgende(
                    self.schedule, date(2026, 5, 22), regels=[], actor_user=None
                )
            with self.assertRaisesMessage(
                InvalidProductForTemplateError, "A recurring order needs at least one product."
            ):
                _voorwaarden(self.schedule, [], None)
        with translation.override("de"):
            self.assertTrue(gettext(VERANDERD_MELDING).startswith("Inzwischen hat sich"))
        self.assertTrue(VERANDERD_MELDING.startswith("Er is intussen iets veranderd"))

    def test_dichte_locatie_met_naam_als_placeholder(self) -> None:
        assert self.schedule.template is not None
        self.schedule.template.fulfilment_type = "pickup"
        self.schedule.template.pickup_location = self.location
        self.schedule.template.save(update_fields=["fulfilment_type", "pickup_location"])
        PickupLocation.objects.filter(pk=self.location.pk).update(name="Winkel 100%")
        self.schedule.template.pickup_location.refresh_from_db()
        with (
            patch.object(PickupLocation, "is_open_on", return_value=False),
            patch("recurring_orders.services.ritme_start._toets_klantgrens"),
            translation.override("fr"),
        ):
            with self.assertRaisesMessage(
                GeenLeveringError,
                "Winkel 100% est fermé ce jour-là. Choisissez une livraison que vous pouvez retirer.",
            ):
                _toets_geplande_datum(self.schedule, date(2026, 5, 22))
