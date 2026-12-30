"""Tests voor de held-cart service (opslaan/lijst/weggooien/hervatten).

Dekt happy paths, de fail-closed-weigeringen (lege lines/label, cross-tenant,
onbekend id), delete-on-resume en de activity-log-dekking per actie.
"""

from __future__ import annotations

from typing import Any

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from kassa.models import HeldCart
from kassa.services.held_cart import (
    ResumeResult,
    discard_held_cart,
    list_held_carts,
    resume_held_cart,
    save_held_cart,
)

_LINES: list[dict[str, Any]] = [{"productName": "Volkoren", "qty": 2}]


class SaveHeldCartTests(TwoTenantTestCase):
    """Opslaan: happy path + fail-closed."""

    def test_save_maakt_kladje_en_logt(self) -> None:
        kladje = save_held_cart(
            tenant=self.tenant, cashier=self.user, label="Tafel 3", lines=_LINES
        )

        self.assertEqual(kladje.label, "Tafel 3")
        self.assertEqual(kladje.lines, _LINES)
        self.assertEqual(kladje.tenant, self.tenant)
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="tafel_opgeslagen", target_id=kladje.pk
            ).exists()
        )

    def test_save_strikt_label(self) -> None:
        kladje = save_held_cart(
            tenant=self.tenant, cashier=self.user, label="  Tafel 5  ", lines=_LINES
        )
        self.assertEqual(kladje.label, "Tafel 5")

    def test_save_leeg_label_weigert(self) -> None:
        with self.assertRaises(ValueError):
            save_held_cart(tenant=self.tenant, cashier=self.user, label="   ", lines=_LINES)

    def test_save_lege_lines_weigert(self) -> None:
        with self.assertRaises(ValueError):
            save_held_cart(tenant=self.tenant, cashier=self.user, label="Tafel 3", lines=[])


class ListHeldCartTests(TwoTenantTestCase):
    """Lijst: tenant-gescoopt, alleen niet-hervatte, nieuwste eerst."""

    def test_list_alleen_eigen_tenant(self) -> None:
        eigen = save_held_cart(tenant=self.tenant, cashier=self.user, label="A", lines=_LINES)
        save_held_cart(tenant=self.other_tenant, cashier=self.other_user, label="B", lines=_LINES)

        result = list_held_carts(tenant=self.tenant)

        self.assertEqual([k.pk for k in result], [eigen.pk])

    def test_list_verbergt_hervatte(self) -> None:
        kladje = save_held_cart(tenant=self.tenant, cashier=self.user, label="A", lines=_LINES)
        HeldCart.objects.filter(pk=kladje.pk).update(resumed_at="2026-06-19T10:00:00Z")

        self.assertEqual(list_held_carts(tenant=self.tenant), [])


class DiscardHeldCartTests(TwoTenantTestCase):
    """Weggooien: happy path + fail-closed."""

    def test_discard_verwijdert_en_logt(self) -> None:
        kladje = save_held_cart(
            tenant=self.tenant, cashier=self.user, label="Tafel 3", lines=_LINES
        )

        discard_held_cart(tenant=self.tenant, held_cart_id=kladje.pk, actor=self.user)

        self.assertFalse(HeldCart.objects.filter(pk=kladje.pk).exists())
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="tafel_weggegooid", target_id=kladje.pk
            ).exists()
        )

    def test_discard_onbekend_id_weigert(self) -> None:
        with self.assertRaises(ValueError):
            discard_held_cart(tenant=self.tenant, held_cart_id=999999, actor=self.user)

    def test_discard_cross_tenant_weigert(self) -> None:
        vreemd = save_held_cart(
            tenant=self.other_tenant, cashier=self.other_user, label="B", lines=_LINES
        )

        with self.assertRaises(ValueError):
            discard_held_cart(tenant=self.tenant, held_cart_id=vreemd.pk, actor=self.user)

        self.assertTrue(HeldCart.objects.filter(pk=vreemd.pk).exists())


class ResumeHeldCartTests(TwoTenantTestCase):
    """Terugladen: geeft regels terug, verwijdert het kladje, logt."""

    def test_resume_geeft_lines_en_verwijdert(self) -> None:
        kladje = save_held_cart(
            tenant=self.tenant, cashier=self.user, label="Tafel 3", lines=_LINES
        )

        result = resume_held_cart(tenant=self.tenant, held_cart_id=kladje.pk, actor=self.user)

        self.assertIsInstance(result, ResumeResult)
        self.assertEqual(result.lines, _LINES)
        self.assertEqual(result.label, "Tafel 3")
        self.assertFalse(HeldCart.objects.filter(pk=kladje.pk).exists())
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="tafel_hervat", target_id=kladje.pk
            ).exists()
        )

    def test_resume_onbekend_id_weigert(self) -> None:
        with self.assertRaises(ValueError):
            resume_held_cart(tenant=self.tenant, held_cart_id=999999, actor=self.user)

    def test_resume_cross_tenant_weigert(self) -> None:
        vreemd = save_held_cart(
            tenant=self.other_tenant, cashier=self.other_user, label="B", lines=_LINES
        )

        with self.assertRaises(ValueError):
            resume_held_cart(tenant=self.tenant, held_cart_id=vreemd.pk, actor=self.user)

        self.assertTrue(HeldCart.objects.filter(pk=vreemd.pk).exists())
