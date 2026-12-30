"""Inrichting per kasla (PLAN_KASLADES COMMIT_5)."""

from __future__ import annotations

from core.test_base import MadeFlowTestCase
from kassa.models import Kaslade
from kassa.models_kaslade import standaard_la
from orders.services.accounting_setup_facts import SetupFacts, setup_facts
from orders.services.accounting_setup_kasla import gekozen, lades_voor_inrichting, rows


class LadesVoorInrichtingTests(MadeFlowTestCase):
    def test_alleen_actieve_lades_naast_de_standaardla(self) -> None:
        standaard_la(self.tenant)
        markt = Kaslade.objects.create(tenant=self.tenant, naam="Markt")
        Kaslade.objects.create(tenant=self.tenant, naam="Oud", actief=False)
        self.assertEqual(lades_voor_inrichting(self.tenant), ((str(markt.pk), "Markt"),))
        self.assertEqual(setup_facts(self.tenant).lades, ((str(markt.pk), "Markt"),))

    def test_een_la_niets_te_kiezen(self) -> None:
        standaard_la(self.tenant)
        self.assertEqual(lades_voor_inrichting(self.tenant), ())

    def test_gekozen_en_rijen(self) -> None:
        facts = SetupFacts(lades=(("7", "Markt"),))
        self.assertEqual(gekozen({"7": "a", "8": "b", "9": ""}, facts), {"7": "a"})
        self.assertEqual(rows(None, facts), [{"la": "7", "naam": "Markt", "value": ""}])
