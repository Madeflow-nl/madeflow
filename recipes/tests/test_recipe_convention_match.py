"""Tests voor het conventie-voorstel bij her-import (kennisbank COMMIT_7a + 7b).

7a (tenant-prive): het eigen bevestigde profiel wordt VOORGESTELD (source=eigen_profiel);
geen profiel -> geen voorstel; harde tenant-isolatie (bakker B krijgt NOOIT A's profiel);
build_review hangt het voorstel in de payload zonder de recepten te raken.
7b (platform-breed, GEANONIMISEERD): `record_golden_case` legt signatuur->type vast
(upsert/increment, fail-closed); `propose_from_library` matcht exact + levert een generiek
voorstel zonder lek (de tabel kent geen tenant-inhoud); eigen profiel wint van de bibliotheek.
De parse blijft buiten beeld (geen prompt-injectie, determinisme intact).
"""

from __future__ import annotations

from typing import Any
from unittest import mock

from django.contrib.auth.models import User

from core.test_base import TwoTenantTestCase
from recipes.models_convention import GoldenConventionCase
from recipes.models_import import RecipeImport
from recipes.services.recipe_import.convention_match import (
    confirm_convention,
    propose_convention,
    propose_from_library,
    record_golden_case,
)
from recipes.services.recipe_import.convention_profile import get_convention, save_convention
from recipes.services.recipe_import.review import build_review

LOG = "recipes.services.recipe_import.convention_profile.log_activity"


class ConventionProposalTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.baker = User.objects.create_user("match_baker", "m@x.nl", "pw123456")

    def _import(self, *, tenant: Any = None, raw: dict[str, Any] | None = None) -> RecipeImport:
        return RecipeImport.objects.create(
            tenant=tenant or self.tenant,
            source_filename="zaterdag.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="review",
            raw_parse=raw or {"recipes": [], "components": []},
        )

    def _confirm_profile(self, tenant: Any, summary: str, **data: Any) -> None:
        with mock.patch(LOG):
            save_convention(tenant, summary=summary, data=data, actor=self.baker)

    def test_eigen_profiel_voorgesteld(self) -> None:
        self._confirm_profile(
            self.tenant, "Alle bloem = 100%, desem telt mee", flour_basis="total_flour"
        )
        proposal = propose_convention(self._import())
        self.assertIsNotNone(proposal)
        assert proposal is not None  # mypy
        self.assertEqual(proposal.summary, "Alle bloem = 100%, desem telt mee")
        self.assertEqual(proposal.source, "eigen_profiel")
        self.assertEqual(proposal.data["flour_basis"], "total_flour")

    def test_geen_profiel_geen_voorstel(self) -> None:
        self.assertIsNone(propose_convention(self._import()))

    def test_tenant_isolatie_geen_lek(self) -> None:
        # Bakker A bevestigt een conventie; een import van bakker B krijgt die NOOIT.
        self._confirm_profile(self.tenant, "Conventie van A")
        self.assertIsNone(propose_convention(self._import(tenant=self.other_tenant)))

    def test_build_review_hangt_voorstel_erin(self) -> None:
        self._confirm_profile(self.tenant, "Conventie X")
        review = build_review(self._import())
        self.assertIsNotNone(review["convention_proposal"])
        self.assertEqual(review["convention_proposal"]["source"], "eigen_profiel")

    def test_build_review_zonder_profiel_none_en_recepten_intact(self) -> None:
        raw = {"recipes": [{"name": "Brood", "ingredients": []}], "components": []}
        review = build_review(self._import(raw=raw))
        self.assertIsNone(review["convention_proposal"])
        # Het voorstel raakt de recepten niet (parse/review-data ongewijzigd).
        self.assertEqual([r["name"] for r in review["recipes"]], ["Brood"])


def _ings(flour: int, other: int) -> list[dict[str, Any]]:
    return [{"ingredient_name": f"B{i}", "is_flour": True} for i in range(flour)] + [
        {"ingredient_name": f"O{i}", "is_flour": False} for i in range(other)
    ]


def _recipe(flour: int, other: int, *, voordeeg: bool = False) -> dict[str, Any]:
    node: dict[str, Any] = {"name": "R", "ingredients": _ings(flour, other)}
    if voordeeg:
        node["components"] = [{"child_name": "Voordeeg", "role": "voorbereiding"}]
    return node


class GoldenLibraryTests(TwoTenantTestCase):
    """De platform-brede, GEANONIMISEERDE bibliotheek (COMMIT_7b)."""

    def setUp(self) -> None:
        super().setUp()
        self.baker = User.objects.create_user("lib_baker", "l@x.nl", "pw123456")

    def _import(
        self, *, tenant: Any = None, recipes: list[dict[str, Any]] | None = None
    ) -> RecipeImport:
        return RecipeImport.objects.create(
            tenant=tenant or self.tenant,
            source_filename="x.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="review",
            raw_parse={"recipes": recipes or [], "components": []},
        )

    def test_record_legt_geanonimiseerde_case_vast(self) -> None:
        imp = self._import(recipes=[_recipe(2, 4, voordeeg=True)])
        n = record_golden_case(imp, flour_basis="total_flour", recipe_type="dough")
        self.assertEqual(n, 1)
        case = GoldenConventionCase.objects.get()
        self.assertEqual(case.signature, "flour=2;other=4;voordeeg=1")
        self.assertEqual(case.flour_basis, "total_flour")
        self.assertEqual(case.confirm_count, 1)

    def test_herhaling_verhoogt_confirm_count(self) -> None:
        record_golden_case(self._import(recipes=[_recipe(2, 4)]), flour_basis="total_flour")
        record_golden_case(self._import(recipes=[_recipe(2, 4)]), flour_basis="total_flour")
        case = GoldenConventionCase.objects.get()
        self.assertEqual(case.confirm_count, 2)

    def test_onbekende_basis_legt_niets_vast(self) -> None:
        imp = self._import(recipes=[_recipe(2, 4)])
        self.assertEqual(record_golden_case(imp, flour_basis="verzonnen"), 0)
        self.assertEqual(GoldenConventionCase.objects.count(), 0)

    def test_bibliotheek_stelt_type_voor_zonder_lek(self) -> None:
        # Bakker A bevestigt -> geanonimiseerde case. Bakker B met DEZELFDE structuur
        # krijgt het TYPE voorgesteld, maar nooit A's woorden/getallen.
        record_golden_case(
            self._import(tenant=self.tenant, recipes=[_recipe(2, 4, voordeeg=True)]),
            flour_basis="total_flour",
            recipe_type="dough",
        )
        b_import = self._import(tenant=self.other_tenant, recipes=[_recipe(2, 4, voordeeg=True)])
        proposal = propose_from_library(b_import)
        self.assertIsNotNone(proposal)
        assert proposal is not None  # mypy
        self.assertEqual(proposal.source, "bibliotheek")
        self.assertEqual(proposal.data["flour_basis"], "total_flour")
        # Hard: de bibliotheek-tabel kent geen tenant-inhoud-velden (geen lek mogelijk).
        field_names = {f.name for f in GoldenConventionCase._meta.get_fields()}
        self.assertNotIn("summary", field_names)
        self.assertNotIn("tenant", field_names)

    def test_geen_match_geen_voorstel(self) -> None:
        record_golden_case(self._import(recipes=[_recipe(2, 4)]), flour_basis="total_flour")
        # Andere structuur -> geen exacte match -> geen voorstel (geen schijn-precisie).
        self.assertIsNone(propose_from_library(self._import(recipes=[_recipe(1, 1)])))

    def test_eigen_profiel_wint_van_bibliotheek(self) -> None:
        record_golden_case(self._import(recipes=[_recipe(2, 4)]), flour_basis="total_flour")
        with mock.patch(LOG):
            save_convention(self.tenant, summary="Mijn eigen zin", actor=self.baker)
        proposal = propose_convention(self._import(recipes=[_recipe(2, 4)]))
        assert proposal is not None  # mypy
        self.assertEqual(proposal.source, "eigen_profiel")
        self.assertEqual(proposal.summary, "Mijn eigen zin")

    def test_gedetecteerd_voorstel_zonder_profiel_of_bibliotheek(self) -> None:
        # COMMIT_8b: geen profiel + geen bibliotheek-match -> val terug op de detectie
        # uit DIT bestand, zodat een eerste bevestiging mogelijk is.
        node = _recipe(2, 4)
        node["flour_basis"] = "total_flour"
        proposal = propose_convention(self._import(recipes=[node]))
        assert proposal is not None  # mypy
        self.assertEqual(proposal.source, "gedetecteerd")
        self.assertEqual(proposal.data["flour_basis"], "total_flour")

    def test_geen_gedetecteerde_basis_geen_voorstel(self) -> None:
        # Recepten zonder eenduidige bloem-basis -> niets voorstellen (niet raden).
        self.assertIsNone(propose_convention(self._import(recipes=[_recipe(2, 4)])))

    def test_confirm_convention_schrijft_profiel_en_voedt_bibliotheek(self) -> None:
        imp = self._import(recipes=[_recipe(2, 4, voordeeg=True)])
        with mock.patch(LOG):
            confirm_convention(
                imp,
                summary="Zo reken ik: alle bloem 100%",
                data={"flour_basis": "total_flour", "recipe_type": "dough"},
                actor=self.baker,
            )
        # Tenant-profiel opgeslagen.
        profile = get_convention(self.tenant)
        assert profile is not None  # mypy
        self.assertEqual(profile.summary, "Zo reken ik: alle bloem 100%")
        # Geanonimiseerde bibliotheek gevoed met signatuur->type.
        case = GoldenConventionCase.objects.get()
        self.assertEqual(case.flour_basis, "total_flour")
        self.assertEqual(case.signature, "flour=2;other=4;voordeeg=1")
