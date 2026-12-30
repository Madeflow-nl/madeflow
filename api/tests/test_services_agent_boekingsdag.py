"""Service en formulier van de websitesleutel: dubbel boeken van beide kanten (workshopbon)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import patch

from django.core import mail
from django.utils import timezone

from api.models import AgentLogboek, AgentScope, AgentToken
from api.services.agent_boekingsdag import (
    WEBSHOP_TEGELIJK,
    BoekingsdagFout,
    bezette_dagen,
    dichtzetten,
)
from api.services.agent_token import geef_uit
from api.tests.agent_boekingsdag_basis import _Basis, _zondag
from core.models import ActivityLog, Tenant
from products.models import DailyCapacityOverride, Product
from products.services.availability import check_and_reserve


class BoekingsdagServiceTests(_Basis):
    def test_webshopboeking_maakt_de_dag_bezet_voor_de_website(self) -> None:
        z1, z2 = _zondag(2), _zondag(3)
        self.boek_webshop(z1)

        uit = bezette_dagen(self.token, self.workshop.pk, z1 - timedelta(days=6), z2)

        self.assertEqual(uit["bezet"], [z1.isoformat()])
        self.assertEqual(uit["vrij"], [z2.isoformat()])

    def test_geannuleerde_webshopboeking_telt_niet(self) -> None:
        z = _zondag(2)
        self.boek_webshop(z, status="cancelled")

        self.assertEqual(bezette_dagen(self.token, self.workshop.pk, z, z)["vrij"], [z.isoformat()])

    def test_dichtzetten_zet_daglimiet_0_en_webshop_ziet_hem_vol(self) -> None:
        z = _zondag(2)

        dichtzetten(self.token, self.workshop.pk, z, "Workshopbon KRS-TEST")

        self.assertEqual(
            DailyCapacityOverride.objects.get(product=self.workshop, date=z).capacity, 0
        )
        ok, _vrij = check_and_reserve(self.workshop, z, self.tenant, 1)
        self.assertFalse(ok)  # dezelfde muur als create_order
        self.assertEqual(
            bezette_dagen(self.token, self.workshop.pk, z, z)["bezet"], [z.isoformat()]
        )

    def test_dichtzetten_op_een_geboekte_dag_is_409_en_wijzigt_niets(self) -> None:
        z = _zondag(2)
        self.boek_webshop(z)

        with self.assertRaises(BoekingsdagFout) as ctx:
            dichtzetten(self.token, self.workshop.pk, z, "Workshopbon KRS-TEST")

        self.assertEqual(ctx.exception.status, 409)
        self.assertFalse(DailyCapacityOverride.objects.filter(product=self.workshop).exists())
        self.assertTrue(
            AgentLogboek.objects.filter(
                tool="boekingsdag_dicht", uitkomst=AgentLogboek.Uitkomst.GEWEIGERD
            ).exists()
        )

    def test_twee_keer_dichtzetten_tweede_is_409(self) -> None:
        z = _zondag(2)
        dichtzetten(self.token, self.workshop.pk, z, "Workshopbon een")

        with self.assertRaises(BoekingsdagFout) as ctx:
            dichtzetten(self.token, self.workshop.pk, z, "Workshopbon twee")

        self.assertEqual(ctx.exception.status, 409)

    def test_activiteit_en_logboek_bij_dichtzetten(self) -> None:
        z = _zondag(2)

        dichtzetten(self.token, self.workshop.pk, z, "Workshopbon KRS-TEST", ip="1.2.3.4")

        act = ActivityLog.objects.get(action="agent_boekingsdag_dicht")
        self.assertEqual(act.changes["sleutel"], "Website Korenschoof")
        self.assertEqual(act.changes["datum"], z.isoformat())
        regel = AgentLogboek.objects.get(
            tool="boekingsdag_dicht", uitkomst=AgentLogboek.Uitkomst.GELUKT
        )
        self.assertEqual(regel.object_id, f"{self.workshop.pk}:{z.isoformat()}")

    def test_geen_boekingsproduct_is_404(self) -> None:
        brood = Product.objects.create(tenant=self.tenant, name="Brood", is_active=True)

        with self.assertRaises(BoekingsdagFout) as ctx:
            dichtzetten(self.token, brood.pk, _zondag(2), "Workshopbon x")

        self.assertEqual(ctx.exception.status, 404)

    def test_product_van_andere_tenant_is_404(self) -> None:
        ander = Tenant.objects.create(name="Andere bakkerij", slug="andere-boekingsdag")
        vreemd = Product.objects.create(
            tenant=ander, name="Workshop", is_active=True, is_boeking=True, daily_capacity=1
        )

        for actie in (
            lambda: dichtzetten(self.token, vreemd.pk, _zondag(2), "Workshopbon x"),
            lambda: bezette_dagen(self.token, vreemd.pk, _zondag(2), _zondag(3)),
        ):
            with self.assertRaises(BoekingsdagFout) as ctx:
                actie()
            self.assertEqual(ctx.exception.status, 404)
        self.assertFalse(DailyCapacityOverride.objects.exists())

    def test_verleden_doordeweeks_en_te_ver_weg_is_400(self) -> None:
        for dag in (
            timezone.localdate(),
            _zondag(2) + timedelta(days=1),
            _zondag(60),
        ):
            with self.assertRaises(BoekingsdagFout) as ctx:
                dichtzetten(self.token, self.workshop.pk, dag, "Workshopbon x")
            self.assertEqual(ctx.exception.status, 400, dag)

    def test_venster_te_groot_is_400(self) -> None:
        with self.assertRaises(BoekingsdagFout):
            bezette_dagen(
                self.token, self.workshop.pk, _zondag(1), _zondag(1) + timedelta(days=401)
            )

    def test_webshopbestelling_net_na_de_grendel_geeft_409_en_dag_blijft_dicht(self) -> None:
        """Checkout passeerde de toets vlak voor onze daglimiet 0 en schrijft weg tijdens de pauze."""
        z = _zondag(2)

        with (
            patch(
                "api.services.agent_boekingsdag.time.sleep",
                side_effect=lambda _s: self.boek_webshop(z),
            ),
            self.assertRaises(BoekingsdagFout) as ctx,
        ):
            dichtzetten(self.token, self.workshop.pk, z, "Workshopbon KRS-TEST")

        self.assertEqual((ctx.exception.status, ctx.exception.reden), (409, WEBSHOP_TEGELIJK))
        self.assertEqual(
            DailyCapacityOverride.objects.get(product=self.workshop, date=z).capacity, 0
        )
        self.assertEqual(
            AgentLogboek.objects.filter(
                tool="boekingsdag_dicht", uitkomst=AgentLogboek.Uitkomst.GEWEIGERD
            ).count(),
            1,
        )

    def test_zonder_nieuwe_bestelling_na_de_pauze_blijft_het_200(self) -> None:
        z = _zondag(2)

        with patch("api.services.agent_boekingsdag.time.sleep") as slaap:
            uit = dichtzetten(self.token, self.workshop.pk, z, "Workshopbon KRS-TEST")

        slaap.assert_called_once()
        self.assertEqual(uit.datum, z)

    # --- H1: één boeking per dag, los van de daglimiet ---
    def test_zonder_cap_laag_is_een_geboekte_dag_bezet(self) -> None:
        Product.objects.filter(pk=self.workshop.pk).update(daily_capacity=None)
        self.workshop.refresh_from_db()
        z = _zondag(2)
        self.boek_webshop(z)

        self.assertEqual(
            bezette_dagen(self.token, self.workshop.pk, z, z)["bezet"], [z.isoformat()]
        )
        with self.assertRaises(BoekingsdagFout) as ctx:
            dichtzetten(self.token, self.workshop.pk, z, "Workshopbon x")
        self.assertEqual(ctx.exception.status, 409)
        self.assertFalse(DailyCapacityOverride.objects.exists())

    def test_zonder_cap_laag_een_vrije_dag_wel_dichtzetten(self) -> None:
        Product.objects.filter(pk=self.workshop.pk).update(daily_capacity=None)
        self.workshop.refresh_from_db()
        z = _zondag(2)

        dichtzetten(self.token, self.workshop.pk, z, "Workshopbon x")

        self.assertEqual(
            DailyCapacityOverride.objects.get(product=self.workshop, date=z).capacity, 0
        )

    def test_daglimiet_2_met_1_bestelling_is_bezet(self) -> None:
        Product.objects.filter(pk=self.workshop.pk).update(daily_capacity=2)
        self.workshop.refresh_from_db()
        z = _zondag(2)
        self.boek_webshop(z)

        self.assertEqual(
            bezette_dagen(self.token, self.workshop.pk, z, z)["bezet"], [z.isoformat()]
        )
        with self.assertRaises(BoekingsdagFout) as ctx:
            dichtzetten(self.token, self.workshop.pk, z, "Workshopbon x")
        self.assertEqual(ctx.exception.status, 409)

    # --- M2: één product, dagplafond, melding ---
    def test_ander_boekingsproduct_van_dezelfde_bakkerij_is_404(self) -> None:
        proeverij = Product.objects.create(
            tenant=self.tenant,
            name="Proeverij",
            is_active=True,
            is_boeking=True,
            available_days=[7],
        )

        with self.assertRaises(BoekingsdagFout) as ctx:
            dichtzetten(self.token, proeverij.pk, _zondag(2), "Workshopbon x")

        self.assertEqual(ctx.exception.status, 404)

    def test_vierde_dichtzetting_op_een_dag_is_429(self) -> None:
        for week in (2, 3, 4):
            dichtzetten(self.token, self.workshop.pk, _zondag(week), "Workshopbon x")

        with self.assertRaises(BoekingsdagFout) as ctx:
            dichtzetten(self.token, self.workshop.pk, _zondag(5), "Workshopbon x")

        self.assertEqual(ctx.exception.status, 429)
        self.assertFalse(
            DailyCapacityOverride.objects.filter(product=self.workshop, date=_zondag(5)).exists()
        )

    def test_elke_dichtzetting_mailt_de_eigenaren(self) -> None:
        z = _zondag(2)
        self.user.email = "eigenaar@voorbeeld.test"
        self.user.save()
        mail.outbox.clear()

        with self.captureOnCommitCallbacks(execute=True):
            dichtzetten(self.token, self.workshop.pk, z, "Workshopbon KRS-TEST")

        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("dichtgezet via je website", mail.outbox[0].subject)
        self.assertEqual(mail.outbox[0].to, ["eigenaar@voorbeeld.test"])
        self.assertIn(
            "Workshopbon KRS-TEST",
            mail.outbox[0].body + str(getattr(mail.outbox[0], "alternatives", "")),
        )

    def test_plafond_telt_onder_de_grendel_ook_bij_een_burst(self) -> None:
        """Drie verzoeken komen binnen terwijl dit verzoek op de grendel wacht: het vierde is 429."""
        from api.services import agent_boekingsdag
        from products.services.availability import _lock_capacity_row as echt

        def wacht_op_grendel(root: Product, pool_id: int | None) -> Any:
            for week in (3, 4, 5):
                agent_boekingsdag._log(
                    self.token, f"x:{week}", None, AgentLogboek.Uitkomst.GELUKT, None, "burst"
                )
            return echt(root, pool_id)

        with (
            patch.object(agent_boekingsdag, "_lock_capacity_row", wacht_op_grendel),
            self.assertRaises(BoekingsdagFout) as ctx,
        ):
            dichtzetten(self.token, self.workshop.pk, _zondag(2), "Workshopbon x")

        self.assertEqual(ctx.exception.status, 429)
        self.assertFalse(DailyCapacityOverride.objects.exists())


class GeefUitAtomairTests(_Basis):
    def test_falende_activiteitenregel_laat_geen_sleutel_achter(self) -> None:
        voor = AgentToken.objects.count()

        with (
            patch("api.services.agent_token.log_activity", side_effect=RuntimeError("kapot")),
            self.assertRaises(RuntimeError),
        ):
            geef_uit(
                tenant=self.tenant,
                door=self.user,
                label="Claude laptop",
                scopes=[AgentScope.BESTELLINGEN_LEZEN.value],
                dagen=30,
            )

        self.assertEqual(AgentToken.objects.count(), voor)
