"""Formulieren en de extra open dag: order verplaatsen (backoffice) en het rijveld."""

from __future__ import annotations

from datetime import date

from django.http import QueryDict

from announcements.models import Announcement
from core.test_base import MadeFlowTestCase
from orders.forms import LocatieForm, OrderDetailEditForm, _RowsField
from orders.models import PickupLocation

WOENSDAG = date(2026, 12, 23)


class OrderDetailEditFormExtraDayTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.winkel = PickupLocation.objects.create(
            name="Bakkerij Voorbeeld",
            type="shop",
            tenant=self.tenant,
            open_days=[4, 5, 6, 7],
            extra_open_days={"2026-12-23": {"from": "08:00", "until": "13:00"}},
        )

    def _form(self, pickup_date: str) -> OrderDetailEditForm:
        data = {"pickup_date": pickup_date, "pickup_location": str(self.winkel.id)}
        return OrderDetailEditForm(data, tenant=self.tenant)

    def test_extra_dag_op_dichte_weekdag_is_geldig(self) -> None:
        form = self._form("2026-12-23")
        self.assertTrue(form.is_valid(), form.errors)

    def test_gewone_dichte_woensdag_blijft_geweigerd_met_dagnaam(self) -> None:
        form = self._form("2026-12-16")
        self.assertFalse(form.is_valid())
        self.assertIn("is gesloten op woensdag", str(form.errors["pickup_date"]))

    def test_sluiting_op_de_extra_dag_wint(self) -> None:
        Announcement.objects.create(
            tenant=self.tenant,
            title="Dicht",
            body="Dicht",
            start_date=WOENSDAG,
            end_date=WOENSDAG,
            blocks_orders=True,
        )
        form = self._form("2026-12-23")
        self.assertFalse(form.is_valid())
        self.assertIn("De bakkerij is gesloten op 23-12-2026", str(form.errors["pickup_date"]))

    def test_extra_dag_buiten_periode_blijft_geweigerd(self) -> None:
        self.winkel.available_until = date(2026, 12, 20)
        self.winkel.save(update_fields=["available_until"])
        form = self._form("2026-12-23")
        self.assertFalse(form.is_valid())
        self.assertIn("alleen beschikbaar", str(form.errors["pickup_date"]))


class RowsFieldTests(MadeFlowTestCase):
    """_RowsField: alle waarden met dezelfde naam, als lijst van strings."""

    def test_to_python_geeft_gestripte_strings_en_lege_lijst(self) -> None:
        field = _RowsField(required=False)
        self.assertEqual(field.clean([" 2026-12-23 ", ""]), ["2026-12-23", ""])
        self.assertEqual(field.clean(None), [])

    def test_locatieform_leest_elke_rij_uit_een_echte_post(self) -> None:
        # Een browser stuurt herhaalde velden; een QueryDict bewaart ze allemaal.
        post = QueryDict(mutable=True)
        post.update({"name": "Bakkerij Voorbeeld", "type": "shop"})
        post.setlist("extra_date", ["2027-01-06", "2027-01-13"])
        post.setlist("extra_from", ["08:00", "09:00"])
        post.setlist("extra_until", ["13:00", "12:00"])
        location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij Voorbeeld", open_days=[4, 5, 6, 7]
        )
        post["location_id"] = str(location.pk)

        form = LocatieForm(post, tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["extra_date"], ["2027-01-06", "2027-01-13"])
        self.assertEqual(
            form.cleaned_data["extra_open_days"],
            {
                "2027-01-06": {"from": "08:00", "until": "13:00"},
                "2027-01-13": {"from": "09:00", "until": "12:00"},
            },
        )


class PickupCardExtraDayTests(MadeFlowTestCase):
    """De afhaalkaart op de orderdetail kent de extra dag (koude blik 15 nov 2026).

    De kaart toetst de open dag ook in de browser en maakt Opslaan grijs. Zonder
    de extra dagen in de kaart weigerde de browser wat de server toestaat.
    """

    def test_locatie_optie_draagt_de_extra_dagen(self) -> None:
        from decimal import Decimal

        from django.urls import reverse
        from django.utils import timezone

        from orders.models import Order

        winkel = PickupLocation.objects.create(
            name="Bakkerij Voorbeeld",
            tenant=self.tenant,
            open_days=[4, 5, 6, 7],
            extra_open_days={"2026-12-23": {"from": "08:00", "until": "13:00"}},
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            fulfilment_type="pickup",
            pickup_date=WOENSDAG,
            pickup_location=winkel,
        )

        html = self.client.get(reverse("orders:detail", kwargs={"order_id": order.pk})).content
        page = html.decode()

        self.assertIn('data-open-days="4,5,6,7"', page)
        self.assertIn('data-extra-days="2026-12-23"', page)
        self.assertIn("extraDays.indexOf(dateField.value) === -1", page)
