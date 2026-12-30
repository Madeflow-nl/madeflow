"""Tests voor het per-bakker conventie-profiel (kennisbank COMMIT_6).

Dekt: opslaan + ophalen, tenant-isolatie (A ziet B's profiel niet), fail-closed bij
een lege conventie-zin, upsert (een profiel per bakkerij, geen duplicaat), log_activity
bij bevestigen, en dat een niet-ingelogde actor geen confirmer wordt. log_activity wordt
gemockt zodat de tests niet afhangen van de audit-trail-implementatie.
"""

from __future__ import annotations

from unittest import mock

from django.contrib.auth.models import AnonymousUser, User

from core.test_base import TwoTenantTestCase
from recipes.models_convention import BakerRecipeConvention
from recipes.services.recipe_import.convention_profile import (
    ConventionError,
    get_convention,
    save_convention,
)

LOG = "recipes.services.recipe_import.convention_profile.log_activity"


class ConventionProfileTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.baker = User.objects.create_user("conv_baker", "b@x.nl", "pw123456")

    @mock.patch(LOG)
    def test_opslaan_en_ophalen(self, _log: mock.Mock) -> None:
        save_convention(
            self.tenant,
            summary="Jij rekent alle bloem als 100%, de desem telt mee.",
            data={"flour_basis": "total_flour"},
            actor=self.baker,
        )
        profile = get_convention(self.tenant)
        self.assertIsNotNone(profile)
        assert profile is not None  # mypy
        self.assertEqual(profile.summary, "Jij rekent alle bloem als 100%, de desem telt mee.")
        self.assertEqual(profile.data["flour_basis"], "total_flour")
        self.assertEqual(profile.confirmed_by, self.baker)
        self.assertIsNotNone(profile.confirmed_at)

    @mock.patch(LOG)
    def test_tenant_isolatie(self, _log: mock.Mock) -> None:
        save_convention(self.tenant, summary="Conventie A", actor=self.baker)
        # B heeft geen eigen profiel -> krijgt nooit dat van A te zien.
        self.assertIsNone(get_convention(self.other_tenant))
        self.assertEqual(BakerRecipeConvention.objects.for_tenant(self.other_tenant).count(), 0)

    @mock.patch(LOG)
    def test_lege_zin_fail_closed(self, log: mock.Mock) -> None:
        with self.assertRaises(ConventionError):
            save_convention(self.tenant, summary="   ", actor=self.baker)
        self.assertEqual(BakerRecipeConvention.objects.for_tenant(self.tenant).count(), 0)
        log.assert_not_called()

    @mock.patch(LOG)
    def test_tweede_save_werkt_bij_geen_duplicaat(self, _log: mock.Mock) -> None:
        save_convention(self.tenant, summary="Eerste", actor=self.baker)
        save_convention(self.tenant, summary="Bijgewerkt", actor=self.baker)
        self.assertEqual(BakerRecipeConvention.objects.for_tenant(self.tenant).count(), 1)
        profile = get_convention(self.tenant)
        assert profile is not None  # mypy
        self.assertEqual(profile.summary, "Bijgewerkt")

    @mock.patch(LOG)
    def test_log_activity_bij_bevestigen(self, log: mock.Mock) -> None:
        profile = save_convention(self.tenant, summary="Conventie X", actor=self.baker)
        log.assert_called_once()
        kwargs = log.call_args.kwargs
        self.assertEqual(kwargs["tenant"], self.tenant)
        self.assertEqual(kwargs["actor"], self.baker)
        self.assertEqual(kwargs["action"], "recipe_convention_confirmed")
        self.assertEqual(kwargs["target_id"], profile.pk)

    @mock.patch(LOG)
    def test_anonieme_actor_geen_confirmer(self, _log: mock.Mock) -> None:
        save_convention(self.tenant, summary="Conventie", actor=AnonymousUser())
        profile = get_convention(self.tenant)
        assert profile is not None  # mypy
        self.assertIsNone(profile.confirmed_by)

    def test_geen_profiel_geeft_none(self) -> None:
        self.assertIsNone(get_convention(self.tenant))
