"""Tests voor het massabalans-scherm (sourcing C8c).

Twee lagen: de pure presentatie-helpers (status -> badge, grammen -> kg) zonder DB, en
een integratie-render van de pagina met een echte binnen-marge-opstelling. Bevroren
"vandaag" = 2026-05-06 (FrozenTimeMixin), dus de default-periode = mei 2026.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase
from django.urls import reverse

from core.test_base import AgendaEnBioAanMixin, FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from recipes.models import Ingredient
from sourcing.models import Levering, Leveringsregel, LeveringStatus, Supplier, Voorraadtelling
from sourcing.services.massabalans import DriftStatus, MassabalansRegel
from sourcing.views_massabalans import _fmt_kg, _fmt_kg_signed, _regel_display, _stats


def _regel(**overrides: object) -> MassabalansRegel:
    """Bouw een MassabalansRegel met redelijke defaults (binnen-marge-achtig)."""
    base: dict[str, object] = {
        "ingredient_id": 1,
        "naam": "Bio Tarwebloem",
        "ingekocht_g": Decimal("50000"),
        "verbruikt_g": Decimal("36000"),
        "verwacht_g": Decimal("14000"),
        "geteld_g": Decimal("13800"),
        "drift_g": Decimal("-200"),
        "meetbaar": True,
        "drift_status": DriftStatus.BINNEN_MARGE,
    }
    base.update(overrides)
    return MassabalansRegel(**base)  # type: ignore[arg-type]


class MassabalansDisplayTests(SimpleTestCase):
    """De pure presentatie-mapping (geen DB)."""

    def test_fmt_kg_nl_komma(self) -> None:
        self.assertEqual(_fmt_kg(Decimal("50000")), "50,0 kg")
        self.assertEqual(_fmt_kg(Decimal("12500")), "12,5 kg")

    def test_fmt_kg_signed_toont_teken(self) -> None:
        self.assertEqual(_fmt_kg_signed(Decimal("100")), "+0,1 kg")
        self.assertEqual(_fmt_kg_signed(Decimal("-1500")), "-1,5 kg")
        self.assertEqual(_fmt_kg_signed(Decimal("0")), "0,0 kg")  # geen '-0,0'

    def test_binnen_marge_badge(self) -> None:
        d = _regel_display(_regel(drift_status=DriftStatus.BINNEN_MARGE))
        self.assertEqual(d["badge_class"], "mb-badge-groen")
        self.assertEqual(d["badge_label"], "Binnen marge")
        self.assertFalse(d["is_rode_vlag"])

    def test_rode_vlag_badge_en_drift_class(self) -> None:
        d = _regel_display(
            _regel(
                drift_status=DriftStatus.RODE_VLAG,
                ingekocht_g=Decimal("3000"),
                verbruikt_g=Decimal("5400"),
                verwacht_g=Decimal("-2400"),
                geteld_g=None,
                drift_g=None,
            )
        )
        self.assertEqual(d["badge_class"], "mb-badge-rood")
        self.assertEqual(d["badge_label"], "Controleer")
        self.assertTrue(d["is_rode_vlag"])

    def test_geen_telling_toont_lege_kolommen(self) -> None:
        d = _regel_display(
            _regel(drift_status=DriftStatus.GEEN_TELLING, geteld_g=None, drift_g=None)
        )
        self.assertEqual(d["badge_label"], "Niet geteld")
        self.assertIsNone(d["geteld"])
        self.assertIsNone(d["drift"])

    def test_niet_meetbaar_heeft_geen_verwacht(self) -> None:
        d = _regel_display(
            _regel(
                drift_status=DriftStatus.NIET_MEETBAAR,
                meetbaar=False,
                verwacht_g=None,
                geteld_g=None,
                drift_g=None,
            )
        )
        self.assertEqual(d["badge_label"], "Niet meetbaar")
        self.assertIsNone(d["verwacht"])

    def test_stats_telt_per_status(self) -> None:
        regels = [
            _regel(drift_status=DriftStatus.BINNEN_MARGE, geteld_g=Decimal("1")),
            _regel(drift_status=DriftStatus.BINNEN_MARGE, geteld_g=Decimal("1")),
            _regel(drift_status=DriftStatus.RODE_VLAG, geteld_g=None),
            _regel(drift_status=DriftStatus.GEEN_TELLING, geteld_g=None),
        ]
        stats = _stats(regels)
        self.assertEqual(stats["in_orde"], 2)
        self.assertEqual(stats["controleer"], 1)
        self.assertEqual(stats["geteld"], 2)
        self.assertEqual(stats["totaal"], 4)


class MassabalansPageTests(AgendaEnBioAanMixin, FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ingredient = Ingredient.objects.create(
            tenant=self.tenant, name="Bio Tarwebloem", is_organic=True
        )
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Bio Molen")
        levering = Levering.objects.create(
            tenant=self.tenant,
            supplier=self.supplier,
            leveringsdatum=date(2026, 5, 2),
            status=LeveringStatus.BEVESTIGD,
        )
        Leveringsregel.objects.create(
            levering=levering,
            ingredient=self.ingredient,
            ruwe_naam="Tarwebloem 25kg",
            hoeveelheid=Decimal("25"),
            eenheid="kg",
            is_organic=True,
        )
        # Nulpunt vóór de periode: de massabalans rekent van telling naar telling.
        Voorraadtelling.objects.create(
            tenant=self.tenant,
            ingredient=self.ingredient,
            teldatum=date(2026, 4, 30),
            getelde_hoeveelheid=Decimal("0"),
        )
        Voorraadtelling.objects.create(
            tenant=self.tenant,
            ingredient=self.ingredient,
            teldatum=date(2026, 5, 30),
            getelde_hoeveelheid=Decimal("25000"),
        )
        self.url = reverse("sourcing:massabalans_page")

    def test_page_renders(self) -> None:
        resp = self.client.get(self.url)

        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, "sourcing/massabalans.html")

    def test_toont_ingredient_binnen_marge_en_telstaat_input(self) -> None:
        # 25 kg ingekocht, 25 kg geteld, geen verbruik -> drift 0 -> binnen marge.
        resp = self.client.get(self.url)

        self.assertContains(resp, "Bio Tarwebloem")
        self.assertContains(resp, "Binnen marge")
        self.assertContains(resp, "Voorraad tellen")
        self.assertContains(resp, 'aria-label="Geteld gewicht voor Bio Tarwebloem"')
        self.assertContains(resp, "25,0 kg")

    def test_begin_met_teldatum_en_drift_sinds_telling(self) -> None:
        resp = self.client.get(self.url)

        self.assertContains(resp, "Begin")
        self.assertContains(resp, "telling 30 apr")
        self.assertContains(resp, "sinds telling 30 apr")

    def test_zonder_telling_is_het_begin_onbekend_met_teluitleg(self) -> None:
        Ingredient.objects.create(tenant=self.tenant, name="Bio Roggemeel", is_organic=True)

        resp = self.client.get(self.url)

        self.assertContains(resp, "onbekend")
        self.assertContains(resp, "Tel één keer je voorraad, dan rekent de massabalans vanaf daar.")

    def test_preset_kwartaal_in_label(self) -> None:
        resp = self.client.get(self.url, {"preset": "kwartaal"})

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Q2 2026")

    def test_ongeldige_periode_valt_terug_zonder_crash(self) -> None:
        resp = self.client.get(self.url, {"van": "2026-05-20", "tot": "2026-05-10"})

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Mei 2026")  # terugval op de huidige maand

    def test_export_knop_op_scherm(self) -> None:
        resp = self.client.get(self.url)

        self.assertContains(resp, "Exporteer (PDF / CSV)")

    def test_telstaat_toont_teldatum_bulk_url_en_periodegrenzen(self) -> None:
        resp = self.client.get(self.url)

        self.assertContains(resp, "Geteld op")
        self.assertContains(resp, "Fysieke teldatum voor alle ingevulde regels.")
        self.assertContains(
            resp,
            "massabalansScherm('/leveringen/api/voorraadtellingen/', '2026-05-01', "
            "'2026-05-31', '/leveringen/massabalans/archiveer/')",
        )

    def test_historische_telling_telt_alleen_in_haar_periode(self) -> None:
        rogge = Ingredient.objects.create(tenant=self.tenant, name="Bio Roggemeel", is_organic=True)
        Voorraadtelling.objects.create(
            tenant=self.tenant,
            ingredient=rogge,
            teldatum=date(2026, 4, 15),
            getelde_hoeveelheid=Decimal("12000"),
        )

        april = self.client.get(self.url, {"van": "2026-04-01", "tot": "2026-04-30"})
        mei = self.client.get(self.url, {"van": "2026-05-01", "tot": "2026-05-31"})

        self.assertContains(april, "Bio Roggemeel")
        self.assertContains(april, "12,0 kg")
        self.assertContains(mei, "Bio Roggemeel")
        self.assertContains(mei, "niet geteld")

    def test_export_csv_download(self) -> None:
        resp = self.client.get(
            reverse("sourcing:massabalans_export_csv"), {"van": "2026-05-01", "tot": "2026-05-31"}
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn("attachment", resp["Content-Disposition"])
        tekst = resp.content.decode("utf-8")
        self.assertIn("Bio Tarwebloem", tekst)
        self.assertIn("Binnen marge", tekst)

    def test_export_pdf_download(self) -> None:
        resp = self.client.get(
            reverse("sourcing:massabalans_export_pdf"), {"van": "2026-05-01", "tot": "2026-05-31"}
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertEqual(
            resp["Content-Disposition"],
            'inline; filename="massabalans-2026-05-01-2026-05-31.pdf"',
        )
        self.assertTrue(resp.content.startswith(b"%PDF"))


class MassabalansTenantIsolatieTests(AgendaEnBioAanMixin, FrozenTimeMixin, TwoTenantTestCase):
    def test_andermans_bio_ingredient_niet_zichtbaar(self) -> None:
        Ingredient.objects.create(
            tenant=self.other_tenant, name="Geheime Bio Spelt", is_organic=True
        )

        resp = self.client.get(reverse("sourcing:massabalans_page"))

        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "Geheime Bio Spelt")
