"""Verliesreset en een nieuwe standaard via ``pas_toe`` (COMMIT_R13c). Verzonnen recepten."""

from __future__ import annotations

from decimal import Decimal as D

from recipes.models import Recipe
from recipes.services.batch_yield import herleid_batch_stuksgewichten
from recipes.services.recipe_loss import reset_recipe_loss_to_default
from recipes.tests.test_services_pas_toe_koppelen import _Deeg


class VerliesActieTests(_Deeg):
    def test_Volg_standaard_reset_houdt_de_batch_en_het_stuk_volgt_G6(self) -> None:
        Recipe.objects.filter(pk=self.wit.pk).update(production_loss=D("10"), bake_loss=D("0"))
        self.wit.refresh_from_db()
        namen = reset_recipe_loss_to_default(self.tenant, [self.wit.pk], actor=None)
        self.assertEqual(namen, ["V-wit"])
        self.wit.refresh_from_db()
        self.assertEqual(self.wit.batch_g, D("2000"))
        self.assertIsNone(self.wit.production_loss)
        # Per stuk naar rato van de verliesfactor (G6): 500 / 0,90 / standaard.
        productie, bak = self.tenant.default_production_loss, self.tenant.default_bake_loss
        factor = 1 / ((1 - productie / 100) * (1 - bak / 100))
        self.assertEqual(self.wit.final_weight, (D("500") / D("0.90") / factor).quantize(D("0.01")))

    def test_reset_negeert_een_andere_bakkerij(self) -> None:
        from core.models import Tenant

        ander = Tenant.objects.create(name="Ander", slug="ander-r13c")
        vreemd = Recipe.objects.create(tenant=ander, name="Vreemd", production_loss=D("9"))
        self.assertEqual(reset_recipe_loss_to_default(self.tenant, [vreemd.pk], actor=None), [])
        vreemd.refresh_from_db()
        self.assertEqual(vreemd.production_loss, D("9"))

    def test_G6_nieuwe_standaard_per_batch_houdt_batch_en_aantal(self) -> None:
        Recipe.objects.filter(pk=self.wit.pk).update(batch_invoer=True)
        self.tenant.default_production_loss = D("25")
        self.tenant.default_bake_loss = D("0")
        self.tenant.save(update_fields=["default_production_loss", "default_bake_loss"])
        herleid_batch_stuksgewichten(self.tenant, actor=None)
        self.wit.refresh_from_db()
        self.assertEqual((self.wit.batch_g, self.wit.default_quantity), (D("2000"), 4))
        self.assertEqual(self.wit.final_weight, D("375.00"))  # 2000 x 0,75 / 4
