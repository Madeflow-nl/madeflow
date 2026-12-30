"""Tests voor de uitstraling van de kassa per zaak (PLAN_KEUZELIJSTEN COMMIT_21)."""

from __future__ import annotations

from core.models import ActivityLog
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from kassa.models import KassaSettings
from kassa.services.uitstraling import Uitstraling, uitstraling_voor, zet_uitstraling


class ZetUitstralingTests(MadeFlowTestCase):
    def test_bewaart_per_zaak_en_logt(self) -> None:
        zet_uitstraling(
            tenant=self.tenant, actor=self.user, kleurset="kers", logo_tonen=False, tegels="tekst"
        )

        inst = KassaSettings.objects.get(tenant=self.tenant)
        self.assertEqual((inst.kleurset, inst.logo_tonen, inst.tegels), ("kers", False, "tekst"))
        log = ActivityLog.objects.get(tenant=self.tenant, action="kassa_uitstraling_gewijzigd")
        self.assertIn("kleurset", log.changes)

    def test_onbekende_kleurset_wordt_geweigerd(self) -> None:
        with self.assertRaises(ValueError):
            zet_uitstraling(
                tenant=self.tenant,
                actor=self.user,
                kleurset="#ff0000",
                logo_tonen=True,
                tegels="foto",
            )

    def test_onbekende_tegels_worden_geweigerd(self) -> None:
        with self.assertRaises(ValueError):
            zet_uitstraling(
                tenant=self.tenant, actor=self.user, kleurset="kers", logo_tonen=True, tegels="x"
            )


class UitstralingVoorTests(MadeFlowTestCase):
    def test_zonder_instellingen_de_standaard(self) -> None:
        self.assertEqual(uitstraling_voor(None), Uitstraling())

    def test_onbekende_waarde_in_de_database_wordt_de_standaard(self) -> None:
        KassaSettings.objects.filter(tenant=self.tenant).update(kleurset="paars", tegels="raar")
        inst, _ = KassaSettings.objects.get_or_create(tenant=self.tenant)

        self.assertEqual(uitstraling_voor(inst), Uitstraling())


class UitstralingPerZaakTests(TwoTenantTestCase):
    def test_zaak_a_raakt_zaak_b_niet(self) -> None:
        zet_uitstraling(
            tenant=self.tenant,
            actor=self.user,
            kleurset="pistache",
            logo_tonen=True,
            tegels="foto",
        )

        inst_b, _ = KassaSettings.objects.get_or_create(tenant=self.other_tenant)
        self.assertEqual(inst_b.kleurset, "huisstijl")


class KlassenTests(MadeFlowTestCase):
    def test_huisstijl_met_foto_geeft_geen_klassen(self) -> None:
        self.assertEqual(Uitstraling().klassen, "")

    def test_set_en_tekst(self) -> None:
        self.assertEqual(
            Uitstraling(kleurset="zee", tegels="tekst").klassen, "k-set-zee k-tegels-tekst"
        )
