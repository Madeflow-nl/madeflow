"""Tests voor het annuleren van een open tafel zonder af te rekenen.

De aanleiding: twee KRS-tafels stonden weken open omdat de verkoop anders was
aangeslagen, en de kassa liet ze niet los. Annuleren is niet terug te draaien,
dus de weigeringen en de rol tellen hier zwaarder dan de happy path.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone

from core.middleware import TenantRoutingMiddleware
from core.models import ActivityLog, TenantStaff
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from kassa.models import Table
from kassa.services.tafel_annuleren import cancel_table
from kassa.services.tafelplan import (
    TableError,
    add_lines_to_table,
    open_table,
    save_floor_plan,
    split_pay_table,
)
from kassa.tests_services_tafelplan import _TafelFixtureMixin
from orders.models import Order
from payments.models import Payment


class _EenTafelMixin(_TafelFixtureMixin):
    """Eén getekende tafel, klaar om een gezelschap op te zetten."""

    def setUp(self) -> None:
        super().setUp()
        [self.tafel] = save_floor_plan(
            tenant=self.tenant,  # type: ignore[attr-defined]
            actor=self.user,  # type: ignore[attr-defined]
            tafels=self._plan("Tafel 1"),
        )

    def _open(self, qty: int = 2) -> Order:
        return open_table(
            tenant=self.tenant,  # type: ignore[attr-defined]
            actor=self.user,  # type: ignore[attr-defined]
            table_id=self.tafel.pk,
            lines=self._lines(qty=qty),
        )

    def _annuleer(
        self,
        reden: str = "Anders aangeslagen",
        order_id: int | None = None,
        bedrag: Decimal | None = None,
    ) -> Table:
        """Annuleer zoals het venster: met de bestelling en het bedrag die nu aan de tafel hangen."""
        self.tafel.refresh_from_db()
        order = self.tafel.current_order
        return cancel_table(
            tenant=self.tenant,  # type: ignore[attr-defined]
            actor=self.user,  # type: ignore[attr-defined]
            table_id=self.tafel.pk,
            order_id=order_id or (order.pk if order else 1),
            bedrag=(
                bedrag
                if bedrag is not None
                else (order.outstanding_balance if order else Decimal("0"))
            ),
            reden=reden,
        )


class TafelAnnulerenTests(_EenTafelMixin, MadeFlowTestCase):
    def test_annuleren_zet_de_bestelling_op_geannuleerd_en_de_tafel_vrij(self) -> None:
        order = self._open()

        self._annuleer()

        self.tafel.refresh_from_db()
        order.refresh_from_db()
        self.assertFalse(self.tafel.is_bezet)
        self.assertIsNone(self.tafel.last_order_at)
        self.assertEqual(order.status, "cancelled")
        self.assertFalse(order.at_open_table)
        self.assertEqual(order.cancellation_reason, "Anders aangeslagen")

    def test_annuleren_schrijft_een_auditregel_met_reden_en_bedrag(self) -> None:
        order = self._open(qty=2)

        self._annuleer("Verkoop ging via de toonbank")

        log = ActivityLog.objects.get(tenant=self.tenant, action="tafel_geannuleerd")
        self.assertEqual(log.target_id, self.tafel.pk)
        self.assertEqual(log.changes["reden"], "Verkoop ging via de toonbank")
        self.assertEqual(log.changes["bedrag"], str(order.total))
        self.assertEqual(log.changes["order"], order.order_number)

    def test_annuleren_mailt_niemand(self) -> None:
        order = self._open()
        # Met een echte klant zou de annuleermail afgaan als de service hem
        # niet onderdrukte. De mail hangt aan transaction.on_commit; zonder
        # captureOnCommitCallbacks draait die in een TestCase nooit en zou deze
        # test altijd groen zijn (koude blik 10 okt 2026).
        Order.objects.filter(pk=order.pk).update(customer=self.customer)

        with (
            patch("orders.services._order_status_email.enqueue") as mail,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self._annuleer()

        mail.assert_not_called()

    def test_annuleren_maakt_geen_dagomzet_correctie(self) -> None:
        self._open()

        with patch(
            "orders.services.daily_revenue_correction.handle_order_cancellation_for_daily_revenue"
        ) as correctie:
            self._annuleer()

        correctie.assert_not_called()

    def test_de_tafel_kan_daarna_opnieuw_geopend_worden(self) -> None:
        self._open()
        self._annuleer()

        nieuw = self._open(qty=1)

        self.tafel.refresh_from_db()
        self.assertEqual(self.tafel.current_order_id, nieuw.pk)


class TafelAnnulerenWeigeringTests(_EenTafelMixin, MadeFlowTestCase):
    """Elke weigering laat de bestelling en de tafel ongemoeid."""

    def _blijft_open(self, order: Order) -> None:
        order.refresh_from_db()
        self.tafel.refresh_from_db()
        self.assertNotEqual(order.status, "cancelled")
        self.assertEqual(self.tafel.current_order_id, order.pk)

    def test_lege_reden_weigert(self) -> None:
        order = self._open()

        for reden in ("", "   "):
            with self.assertRaises(TableError):
                self._annuleer(reden)

        self._blijft_open(order)

    def test_andere_bestelling_dan_in_het_venster_weigert(self) -> None:
        """Tafel is intussen afgerekend en opnieuw geopend: niet de nieuwe gasten annuleren."""
        oud = self._open()
        Order.objects.filter(pk=oud.pk).update(status="completed")
        Table.objects.filter(pk=self.tafel.pk).update(current_order=None)
        nieuw = self._open(qty=1)

        with self.assertRaises(TableError):
            self._annuleer(order_id=oud.pk)

        self._blijft_open(nieuw)

    def test_bijbesteld_na_het_openen_van_het_venster_weigert(self) -> None:
        """Zelfde bestelling, ander bedrag: een ander apparaat heeft bijbesteld."""
        order = self._open(qty=2)
        gezien = order.outstanding_balance
        add_lines_to_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            lines=self._lines(qty=1),
            idempotency_key=uuid4(),
        )

        with self.assertRaises(TableError):
            self._annuleer(bedrag=gezien)

        self._blijft_open(order)

    def test_bestelling_op_failed_geeft_een_nette_weigering(self) -> None:
        """Mislukte betaling: failed mag niet naar cancelled, dus TableError en geen 500."""
        order = self._open()
        Order.objects.filter(pk=order.pk).update(status="failed")

        with self.assertRaises(TableError) as ctx:
            self._annuleer()

        self.assertNotIn("(failed)", str(ctx.exception))
        order.refresh_from_db()
        self.assertEqual(order.status, "failed")
        self.assertEqual(order.cancellation_reason or "", "")

    def test_vrije_tafel_weigert(self) -> None:
        with self.assertRaises(TableError):
            self._annuleer()

    def test_deelbetaling_weigert(self) -> None:
        """Er is al geld binnen: annuleren zou dat geld uit beeld halen."""
        order = self._open(qty=4)
        split_pay_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            method="contant",
            amount=Decimal("2.00"),
        )

        with self.assertRaises(TableError):
            self._annuleer()

        self._blijft_open(order)
        self.assertEqual(order.amount_paid, Decimal("2.00"))

    def test_lopende_betaling_weigert(self) -> None:
        order = self._open()
        Payment.objects.create(
            order=order,
            amount=order.total,
            status="pending",
            method="ideal",
            mollie_payment_id=f"tr_{order.pk}",
        )

        with self.assertRaises(TableError):
            self._annuleer()

        self._blijft_open(order)

    def test_opzijgezette_pinpoging_wordt_mee_opgeruimd(self) -> None:
        """Een opzijgezette pin blokkeert niet, maar mag ook geen wees blijven."""
        order = self._open()
        pin = Payment.objects.create(
            order=order,
            amount=order.total,
            status="pending",
            method="pointofsale",
            mollie_payment_id=f"tr_pin_{order.pk}",
            pos_set_aside_at=timezone.now(),
        )

        self._annuleer()

        pin.refresh_from_db()
        self.assertEqual(pin.status, "cancelled")

    def test_bestelling_die_niet_meer_open_staat_weigert(self) -> None:
        order = self._open()
        Order.objects.filter(pk=order.pk).update(status="completed")

        with self.assertRaises(TableError):
            self._annuleer()

        self.tafel.refresh_from_db()
        self.assertEqual(self.tafel.current_order_id, order.pk)


class TafelAnnulerenTenantTests(_TafelFixtureMixin, TwoTenantTestCase):
    def test_tafel_van_een_andere_bakkerij_is_onbereikbaar(self) -> None:
        [vreemd] = save_floor_plan(
            tenant=self.other_tenant, actor=self.other_user, tafels=self._plan("Tafel A")
        )

        with self.assertRaises(TableError):
            cancel_table(
                tenant=self.tenant,
                actor=self.user,
                table_id=vreemd.pk,
                order_id=1,
                bedrag=Decimal("0"),
                reden="x",
            )


@override_settings(ALLOWED_HOSTS=["*"])
class TafelAnnulerenViewTests(_EenTafelMixin, TwoTenantTestCase):
    """Het HTTP-oppervlak: alleen de eigenaar, en een nette 400/409."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        self.medewerker = User.objects.create_user(
            username="medewerker", password="pw"
        )  # noqa: S106
        TenantStaff.objects.create(
            user=self.medewerker, tenant=self.tenant, role=TenantStaff.ROLE_BAKER
        )
        self.baas = User.objects.create_user(username="baas", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=self.baas, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)

    def _post(self, gebruiker: str, body: dict[str, Any]) -> Any:
        client = Client()
        client.login(username=gebruiker, password="pw")
        return client.post(
            "/api/tables/cancel/",
            data=json.dumps(body),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )

    def test_eigenaar_annuleert(self) -> None:
        order = self._open()

        resp = self._post(
            "baas",
            {
                "table_id": self.tafel.pk,
                "order_id": order.pk,
                "bedrag": str(order.outstanding_balance),
                "reden": "Anders aangeslagen",
            },
        )

        self.assertEqual(resp.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")

    def test_bakker_mag_niet_annuleren(self) -> None:
        order = self._open()

        resp = self._post(
            "medewerker",
            {
                "table_id": self.tafel.pk,
                "order_id": order.pk,
                "bedrag": str(order.outstanding_balance),
                "reden": "Anders aangeslagen",
            },
        )

        self.assertEqual(resp.status_code, 403)
        order.refresh_from_db()
        self.assertNotEqual(order.status, "cancelled")

    def test_zonder_reden_een_400(self) -> None:
        order = self._open()

        resp = self._post(
            "baas",
            {
                "table_id": self.tafel.pk,
                "order_id": order.pk,
                "bedrag": str(order.outstanding_balance),
                "reden": "  ",
            },
        )

        self.assertEqual(resp.status_code, 400)
        order.refresh_from_db()
        self.assertNotEqual(order.status, "cancelled")

    def test_weigering_geeft_409_met_melding(self) -> None:
        resp = self._post(
            "baas",
            {
                "table_id": self.tafel.pk,
                "order_id": 1,
                "bedrag": "0",
                "reden": "Anders aangeslagen",
            },
        )

        self.assertEqual(resp.status_code, 409)
        self.assertIn("al vrij", resp.json()["detail"])
