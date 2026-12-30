"""Kolom eigen verkooppunten in het dagpaneel: welke namen de matrix meegeeft."""

from __future__ import annotations

from django.urls import reverse

from orders.models import PickupLocation
from orders.tests_services_interne_bestelling import ZATERDAG
from production.services import get_production_context
from production.services._production import eigen_punten_namen
from production.tests.test_dag_api_intern import _Basis


class EigenPuntenKolomTests(_Basis):
    def test_actieve_punten_op_naam(self) -> None:
        ctx = get_production_context(self.tenant, ZATERDAG, ZATERDAG)
        self.assertEqual(
            eigen_punten_namen(self.tenant, ctx), ["Markt Teststad", "Winkel Teststad"]
        )

    def test_geen_punten_geen_kolom(self) -> None:
        PickupLocation.objects.filter(tenant=self.tenant).update(is_eigen_verkooppunt=False)
        ctx = get_production_context(self.tenant, ZATERDAG, ZATERDAG)
        self.assertEqual(eigen_punten_namen(self.tenant, ctx), [])

    def test_gedeactiveerd_punt_met_aantallen_blijft(self) -> None:
        self._maak(ZATERDAG, 2)
        PickupLocation.objects.filter(pk__in=[self.punt.pk, self.winkel.pk]).update(is_active=False)
        ctx = get_production_context(self.tenant, ZATERDAG, ZATERDAG)
        self.assertEqual(eigen_punten_namen(self.tenant, ctx), ["Markt Teststad"])

    def test_andere_tenant_telt_niet(self) -> None:
        PickupLocation.objects.create(
            tenant=self.other_tenant, name="Markt Elders", is_eigen_verkooppunt=True
        )
        ctx = get_production_context(self.tenant, ZATERDAG, ZATERDAG)
        self.assertNotIn("Markt Elders", eigen_punten_namen(self.tenant, ctx))

    def test_matrix_geeft_de_namen_door(self) -> None:
        self.client.force_login(self.user)
        antwoord = self.client.get(reverse("production:matrix"))
        self.assertEqual(antwoord.context["eigen_punten"], ["Markt Teststad", "Winkel Teststad"])

    def test_knoppen_per_punt_gaan_naar_de_afhaaldag(self) -> None:
        """Koude blik 18 dec, punt 5: laadlijst en "over" filteren op de afhaaldag.

        Het dagpaneel staat op de productiedag; met levertijd 1 is de afhaaldag een dag later.
        """
        self.tenant.production_lead_days = 1
        self.tenant.save(update_fields=["production_lead_days"])
        self.client.force_login(self.user)
        html = self.client.get(reverse("production:matrix")).content.decode()
        for naam in ("orders:laadlijst_dag", "orders:interne_over_dag"):
            with self.subTest(naam=naam):
                self.assertIn(
                    f"{reverse(naam)}?datum=' + $store.limitsModal.addDays(selectedDay, 1)", html
                )


class MatrixJsonInternTests(_Basis):
    def test_besteld_klant_intern_en_punten_los(self) -> None:
        from production.services.matrix_context import build_matrix_json_data

        self._bestel(ZATERDAG, 3)
        self._maak(ZATERDAG, 5)
        self._maak(ZATERDAG, 2, punt=self.winkel)
        ctx = get_production_context(self.tenant, ZATERDAG, ZATERDAG)

        data = build_matrix_json_data(
            ctx,
            period="custom",
            date_from=ZATERDAG,
            date_to=ZATERDAG,
            selected_day=None,
            stock_levels={},
        )

        pid = self.brood.pk
        self.assertEqual(data["orderData"][pid], [3])  # type: ignore[index]
        self.assertEqual(data["internData"][pid], [7])  # type: ignore[index]
        self.assertEqual(
            data["puntenData"][pid],  # type: ignore[index]
            [[{"naam": "Markt Teststad", "aantal": 5}, {"naam": "Winkel Teststad", "aantal": 2}]],
        )
        self.assertNotIn(pid, data["buitenDeegData"])  # type: ignore[arg-type]

    def test_zonder_intern_geen_extra_sleutels_per_product(self) -> None:
        from production.services.matrix_context import build_matrix_json_data

        self._bestel(ZATERDAG, 3)
        ctx = get_production_context(self.tenant, ZATERDAG, ZATERDAG)
        data = build_matrix_json_data(
            ctx,
            period="custom",
            date_from=ZATERDAG,
            date_to=ZATERDAG,
            selected_day=None,
            stock_levels={},
        )
        self.assertEqual((data["internData"], data["puntenData"]), ({}, {}))
