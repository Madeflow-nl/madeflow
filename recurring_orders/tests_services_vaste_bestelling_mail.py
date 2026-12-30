"""Mail "Je vaste bestelling is aangepast" (COMMIT_05, beslissing 2a: elke opslag één mail).

Fixtures uit `tests_services_extra_in_order`: FIXED_NOW woensdag 6 mei 2026 12:00, vaste
bestelling 2x Brood, klaarstaande bestelling voor vrijdag 8 mei (nog te wijzigen).
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from core.models.audit_log import ActorType
from notifications.email_queue._renderers_recurring import render_recurring_schedule_changed
from notifications.exceptions import MailgunPermanent
from orders.models import PickupLocation
from products.models import ProductOption
from recurring_orders.services.vaste_bestelling_mail import (
    MAIL_TYPE,
    plan_wijzig_mail,
    wijzig_mail_context_ids,
)
from recurring_orders.services.vaste_bestelling_wijzig import (
    Ritme,
    WijzigUitkomst,
    wijzig_vaste_bestelling,
)
from recurring_orders.tests_api_wijzig import _WijzigApiBase
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

_ENQUEUE = "notifications.email_queue.enqueue.enqueue"
_DATUM_MAIL = "recurring_orders.services.template_edit._mail_verhuisde_bestelling"


class _MailBase(_ExtraInOrderBase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])

    def _wijzig(self, **kwargs: Any) -> tuple[WijzigUitkomst, MagicMock]:
        kwargs.setdefault("actor_user", self.user)
        with (
            patch(_ENQUEUE) as enqueue,
            patch(_DATUM_MAIL),
            self.captureOnCommitCallbacks(execute=True),
        ):
            uitkomst = wijzig_vaste_bestelling(self.schedule, **kwargs)
        return uitkomst, enqueue


class PlanWijzigMailTests(_MailBase):
    def test_een_mail_per_opslag(self) -> None:
        uitkomst, enqueue = self._wijzig(
            mail=True, regels=[{"product_id": self.brood.pk, "quantity": 3}]
        )

        enqueue.assert_called_once()
        kwargs = enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], MAIL_TYPE)
        self.assertEqual(kwargs["recipient"], "klant@example.com")
        self.assertEqual(
            kwargs["idempotency_key"],
            f"recurring-schedule-changed:{self.schedule.pk}:{uitkomst.actie_id}",
        )

    def test_datum_en_regels_samen_geven_een_mail(self) -> None:
        """Geen losse datum-mail ernaast (tripwire dubbele mail)."""
        with patch(_DATUM_MAIL) as datum_mail:
            _uitkomst, enqueue = self._wijzig(
                mail=True,
                datum=date(2026, 5, 9),
                regels=[{"product_id": self.brood.pk, "quantity": 3}],
            )
        self.assertEqual(enqueue.call_count, 1)
        datum_mail.assert_not_called()

    def test_tweede_opslag_tweede_mail_met_eigen_sleutel(self) -> None:
        _a, eerste = self._wijzig(mail=True, regels=[{"product_id": self.brood.pk, "quantity": 3}])
        _b, tweede = self._wijzig(mail=True, regels=[{"product_id": self.brood.pk, "quantity": 4}])
        self.assertNotEqual(
            eerste.call_args.kwargs["idempotency_key"], tweede.call_args.kwargs["idempotency_key"]
        )

    def test_zonder_mail_vlag_geen_mail(self) -> None:
        _uitkomst, enqueue = self._wijzig(regels=[{"product_id": self.brood.pk, "quantity": 3}])
        enqueue.assert_not_called()

    def test_niets_veranderd_geen_mail(self) -> None:
        _uitkomst, enqueue = self._wijzig(
            mail=True, regels=[{"product_id": self.brood.pk, "quantity": 2}]
        )
        enqueue.assert_not_called()

    def test_klant_zonder_email_geen_mail(self) -> None:
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        uitkomst, enqueue = self._wijzig(
            mail=True, regels=[{"product_id": self.brood.pk, "quantity": 3}]
        )
        enqueue.assert_not_called()
        self.assertFalse(plan_wijzig_mail(uitkomst, door_bakkerij=False))


class WijzigMailContextIdsTests(_MailBase):
    def test_alleen_ids_geen_persoonlijke_tekst(self) -> None:
        template = self.schedule.template
        assert template is not None
        self.brood.allows_custom_text = True
        self.brood.save(update_fields=["allows_custom_text"])
        template.lines.update(custom_text="Voor Els")
        uitkomst, _enqueue = self._wijzig(regels=[{"product_id": self.brood.pk, "quantity": 3}])

        ids = wijzig_mail_context_ids(uitkomst, door_bakkerij=True)

        self.assertNotIn("Voor Els", json.dumps(ids))
        self.assertEqual(ids["door"], "bakkerij")
        self.assertEqual(ids["klaarstaande"]["order_id"], self.klaar.pk)
        self.assertTrue(ids["klaarstaande"]["toegepast"])


class RenderVasteBestellingAangepastTests(_MailBase):
    def _render(self, **kwargs: Any) -> tuple[str, str]:
        uitkomst, _enqueue = self._wijzig(**kwargs)
        ids = wijzig_mail_context_ids(
            uitkomst, door_bakkerij=kwargs.get("actor_type") == ActorType.STAFF
        )
        subject, html, _plain, _from = render_recurring_schedule_changed(self.tenant.id, ids)
        return subject, html

    def test_klant_ziet_wat_er_verandert_en_de_hele_bestelling(self) -> None:
        winkel = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", address="Markt 1, 1234 AB Teststad"
        )
        subject, html = self._render(
            locatie=winkel,
            ritme=Ritme("biweekly"),
            regels=[
                {"product_id": self.brood.pk, "quantity": 3},
                {"product_id": self.croissant.pk, "quantity": 1},
            ],
        )

        self.assertEqual(subject, "Je vaste bestelling is aangepast")
        self.assertIn("Je hebt je vaste bestelling aangepast. Dit is er veranderd:", html)
        self.assertIn(">2x</span>", html)
        self.assertIn("<strong>3x</strong>", html)
        self.assertIn("<strong>1x erbij</strong>", html)
        self.assertIn("<strong>Winkel</strong>", html)
        self.assertIn("<strong>Om de week</strong>", html)
        self.assertIn("is ook al aangepast.", html)
        # Mockup-volgorde: producten boven afhaalpunt en ritme.
        self.assertLess(html.index("1x erbij"), html.index("Om de week"))
        self.assertIn("Zo ziet je vaste bestelling er nu uit:", html)
        self.assertIn("/account/bestellingen/#vaste-bestelling", html)
        self.assertIn("Je vaste bestelling beheren", html)

    def test_bakkerij_variant_en_optie_in_het_label(self) -> None:
        optie = ProductOption.objects.create(
            product=self.brood, name="Gesneden", price_adjustment=Decimal("0.25")
        )
        _subject, html = self._render(
            actor_type=ActorType.STAFF,
            regels=[
                {"product_id": self.brood.pk, "quantity": 2},
                {"product_id": self.brood.pk, "quantity": 1, "selected_option_ids": [optie.pk]},
            ],
        )

        self.assertIn("We hebben je vaste bestelling voor je aangepast.", html)
        self.assertIn("Brood (gesneden)", html)

    def test_vastliggende_bestelling_blijft_zoals_hij_was(self) -> None:
        self.klaar.delete()
        self._klaarstaand(date(2026, 5, 7))

        _subject, html = self._render(regels=[{"product_id": self.brood.pk, "quantity": 3}])

        self.assertIn("lag al klaar en blijft zoals hij was", html)

    def test_andere_bakkerij_is_permanent(self) -> None:
        uitkomst, _enqueue = self._wijzig(regels=[{"product_id": self.brood.pk, "quantity": 3}])
        ids = wijzig_mail_context_ids(uitkomst, door_bakkerij=False)
        with self.assertRaises(MailgunPermanent):
            render_recurring_schedule_changed(self.other_tenant.id, ids)

    def test_zonder_veranderingen_is_permanent(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_recurring_schedule_changed(
                self.tenant.id, {"schedule_id": self.schedule.pk, "veranderingen": []}
            )


class WijzigEndpointMailTests(_WijzigApiBase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])

    def _post_en_tel(self, client: Any, **payload: object) -> int:
        with patch(_ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            response = self._post(
                client,
                self.schedule,
                lines=[{"product_id": self.brood.id, "quantity": 3}],
                **payload,
            )
        self.assertEqual(response.status_code, 200, response.content)
        return enqueue.call_count

    def test_klant_krijgt_altijd_een_mail(self) -> None:
        self.assertEqual(self._post_en_tel(self.klant_client, mail_klant=False), 1)

    def test_bakkerij_zonder_mail(self) -> None:
        self.assertEqual(self._post_en_tel(self.client, mail_klant=False), 0)

    def test_bakkerij_met_mail(self) -> None:
        self.assertEqual(self._post_en_tel(self.client, mail_klant=True), 1)
