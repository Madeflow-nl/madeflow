"""Lijst Mislukte bestelpogingen (orders/services/mislukte_pogingen.py)."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order
from orders.services.mislukte_pogingen import mislukte_pogingen
from products.models import Product


def _om(dag: int, uur: int, minuut: int = 0) -> datetime.datetime:
    return timezone.make_aware(datetime.datetime(2026, 10, dag, uur, minuut))


class MisluktePogingenBasis(FrozenTimeMixin, TwoTenantTestCase):
    """Dinsdag 6 okt 2026, 17:30; de week begon maandag 5 okt."""

    FIXED_NOW = datetime.datetime(2026, 10, 6, 17, 30, 0)

    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Boerderij De Wilg"
        self.customer.email = "wout@boer.example"
        self.customer.phone = "0611111111"
        self.customer.save(update_fields=["name", "email", "phone"])
        self.brood = Product.objects.create(
            tenant=self.tenant, name="Zondagsbrood", sku="Z1", vat_category=self.vat_laag
        )

    def _poging(self, tijd: datetime.datetime, **changes: Any) -> None:
        tenant = changes.pop("tenant", self.tenant)
        klant = changes.pop("klant", None)
        log = ActivityLog.objects.create(
            tenant=tenant,
            action="bestelpoging_geweigerd",
            target_type="customer" if klant else "bestelpoging",
            target_id=klant.pk if klant else None,
            changes={"reden": "botcontrole", **changes},
        )
        ActivityLog.objects.filter(pk=log.pk).update(created_at=tijd)

    def _bot(self, tijd: datetime.datetime, tenant: Any = None) -> None:
        log = ActivityLog.objects.create(
            tenant=tenant or self.tenant,
            action="bestelpoging_bot",
            target_type="bestelpoging",
            changes={"reden": "botcontrole"},
        )
        ActivityLog.objects.filter(pk=log.pk).update(created_at=tijd)

    def _order(self, tijd: datetime.datetime, klant: Customer, tenant: Any = None) -> None:
        order = Order.objects.create(
            tenant=tenant or self.tenant,
            customer=klant,
            order_date=tijd,
            total=Decimal("10"),
            fulfilment_type="pickup",
        )
        Order.objects.filter(pk=order.pk).update(created_at=tijd)


class MisluktePogingenTests(MisluktePogingenBasis):
    def test_bekende_klant_en_gast_met_bots_alleen_geteld(self) -> None:
        self._poging(
            _om(5, 10, 1),
            klant=self.customer,
            fulfilment="delivery",
            datum="2026-10-08",
            regels=[{"product_id": self.brood.pk, "aantal": 13}],
        )
        self._poging(
            _om(6, 9, 0),
            reden="capaciteit",
            melding="Deze dag is vol voor Zondagsbrood.",
            email="anna@example.nl",
            naam="Anna",
            telefoon="0622222222",
        )
        self._bot(_om(6, 3, 0))
        self._bot(_om(6, 4, 0))

        overzicht = mislukte_pogingen(self.tenant, periode="week")

        self.assertEqual(overzicht.bots, 2)
        anna, sil = overzicht.pogingen
        self.assertFalse(anna.bekende_klant)
        self.assertEqual(anna.naam, "Anna")
        self.assertEqual(anna.reden, "Deze dag is vol voor Zondagsbrood.")
        self.assertEqual(anna.tijdlijn_url, "")
        self.assertEqual(anna.regel, "di 6 okt 09:00")
        self.assertTrue(sil.bekende_klant)
        self.assertEqual(sil.naam, "Boerderij De Wilg")
        self.assertEqual(sil.email, "wout@boer.example")
        self.assertEqual(sil.telefoon, "0611111111")
        self.assertEqual(sil.reden, "De beveiligingscontrole lukte niet.")
        self.assertEqual(
            sil.regel, "ma 5 okt 10:01 · In het mandje: 13 producten, bezorgen do 8 okt."
        )
        self.assertEqual(sil.producten, ("13x Zondagsbrood",))
        self.assertEqual(sil.tijdlijn_url, f"/customers/{self.customer.pk}/?tab=tijdlijn")

    def test_periode(self) -> None:
        self._poging(_om(6, 9, 0), email="a@x.nl")
        self._poging(_om(5, 9, 0), email="b@x.nl")
        self._poging(_om(1, 9, 0), email="c@x.nl")
        self._bot(_om(1, 9, 0))
        aantallen = {
            p: (len(o.pogingen), o.bots)
            for p in ("vandaag", "week", "alles")
            if (o := mislukte_pogingen(self.tenant, periode=p))
        }
        self.assertEqual(aantallen, {"vandaag": (1, 0), "week": (2, 0), "alles": (3, 1)})

    def test_onbekende_periode_is_week(self) -> None:
        self._poging(_om(1, 9, 0), email="c@x.nl")
        self.assertEqual(mislukte_pogingen(self.tenant, periode="evil").pogingen, [])

    def test_daarna_alsnog_besteld_binnen_een_uur(self) -> None:
        self._poging(_om(6, 9, 0), email="WOUT@boer.example")
        self._order(_om(6, 9, 40), self.customer)
        self.assertTrue(mislukte_pogingen(self.tenant).pogingen[0].alsnog_besteld)

    def test_niet_alsnog_na_twee_uur_of_ervoor(self) -> None:
        self._poging(_om(6, 9, 0), email="wout@boer.example")
        # Een latere poging van iemand anders verbreedt het zoekvenster tot 13:00, zodat
        # de order van 11:00 wel opgehaald wordt en de 1-uur-regel zelf moet weigeren.
        self._poging(_om(6, 12, 0), email="ander@x.nl")
        self._order(_om(6, 8, 30), self.customer)
        self._order(_om(6, 11, 0), self.customer)
        pogingen = mislukte_pogingen(self.tenant).pogingen
        self.assertEqual([p.alsnog_besteld for p in pogingen], [False, False])

    def test_geannuleerde_of_mislukte_order_is_niet_alsnog_besteld(self) -> None:
        self._poging(_om(6, 9, 0), email="wout@boer.example")
        self._order(_om(6, 9, 20), self.customer)
        Order.objects.filter(tenant=self.tenant).update(status="failed")
        self._order(_om(6, 9, 30), self.customer)
        Order.objects.filter(tenant=self.tenant).exclude(status="failed").update(status="cancelled")
        self.assertFalse(mislukte_pogingen(self.tenant).pogingen[0].alsnog_besteld)

    def test_alsnog_bij_andere_tenant_telt_niet(self) -> None:
        self.other_customer.email = "wout@boer.example"
        self.other_customer.save(update_fields=["email"])
        self._poging(_om(6, 9, 0), email="wout@boer.example")
        self._order(_om(6, 9, 30), self.other_customer, tenant=self.other_tenant)
        self.assertFalse(mislukte_pogingen(self.tenant).pogingen[0].alsnog_besteld)

    def test_tenant_isolatie(self) -> None:
        self._poging(_om(6, 9, 0), tenant=self.other_tenant, email="x@y.nl")
        self._bot(_om(6, 9, 0), tenant=self.other_tenant)
        overzicht = mislukte_pogingen(self.tenant)
        self.assertEqual((overzicht.pogingen, overzicht.bots), ([], 0))

    def test_hooguit_vijf_queries_voor_vijftig_pogingen(self) -> None:
        for i in range(50):
            klant = Customer.objects.create(tenant=self.tenant, name=f"K{i}", email=f"k{i}@x.nl")
            self._poging(
                _om(6, 9, i),
                klant=klant if i % 2 else None,
                email=f"k{i}@x.nl",
                regels=[{"product_id": self.brood.pk, "aantal": 1}],
            )
            self._order(_om(6, 10, i), klant)
        with CaptureQueriesContext(connection) as ctx:
            overzicht = mislukte_pogingen(self.tenant)
        self.assertEqual(len(overzicht.pogingen), 50)
        self.assertLessEqual(len(ctx.captured_queries), 5)
