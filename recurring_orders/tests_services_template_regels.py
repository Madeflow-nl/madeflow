"""Wijzig bewaart opties en tekst van vaste regels (vault-bug wist-opties-en-tekst).

`update_template_lines` wiste alle regels en maakte ze opnieuw zonder opties en
tekst. Nu werkt hij per product de bestaande regel bij (`template_regels`);
alleen wat expliciet meekomt vervangt de opties of de tekst.
"""

from __future__ import annotations

from decimal import Decimal

from core.models.audit_log import AuditLog
from products.models import Product, ProductOption
from recurring_orders.models import ScheduleTemplate, ScheduleTemplateLine
from recurring_orders.serializers_wijzig import ScheduleWijzigSerializer
from recurring_orders.services.template_edit import (
    InvalidProductForTemplateError,
    update_template_lines,
)
from recurring_orders.services.template_regels import nieuwe_regels, regels_snapshot
from recurring_orders.tests_template_edit import _BaseTemplateEditTestCase


class _BehoudBase(_BaseTemplateEditTestCase):
    """Brood-regel met optie "Gesneden" en tekst "Voor Els"."""

    def setUp(self) -> None:
        super().setUp()
        assert self.template is not None
        self.tpl: ScheduleTemplate = self.template
        self.product_a.allows_custom_text = True
        self.product_a.save(update_fields=["allows_custom_text"])
        self.gesneden = ProductOption.objects.create(
            product=self.product_a, name="Gesneden", price_adjustment=Decimal("0.25")
        )
        self.donker = ProductOption.objects.create(
            product=self.product_a, name="Donker", price_adjustment=Decimal("0.10")
        )
        self.regel = self.tpl.lines.get()
        self.regel.selected_options = [
            {"id": str(self.gesneden.pk), "name": "Gesneden", "price": "0.25"}
        ]
        self.regel.custom_text = "Voor Els"
        self.regel.save(update_fields=["selected_options", "custom_text"])

    def _wijzig(self, regels: list[dict[str, object]]) -> None:
        update_template_lines(self.schedule, regels, actor_user=self.user)


class TemplateLinesBehoudServiceTests(_BehoudBase):
    def test_aantal_wijzigen_houdt_optie_en_tekst(self) -> None:
        self._wijzig([{"product_id": self.product_a.pk, "quantity": 3}])

        regel = self.tpl.lines.get()
        self.assertEqual(regel.pk, self.regel.pk)
        self.assertEqual(regel.quantity, 3)
        self.assertEqual([o["id"] for o in regel.selected_options], [str(self.gesneden.pk)])
        self.assertEqual(regel.custom_text, "Voor Els")

    def test_nieuw_product_zonder_opties(self) -> None:
        self._wijzig(
            [
                {"product_id": self.product_a.pk, "quantity": 2},
                {"product_id": self.product_b.pk, "quantity": 4},
            ]
        )

        nieuw = self.tpl.lines.get(product=self.product_b)
        self.assertEqual(nieuw.quantity, 4)
        self.assertEqual(nieuw.selected_options, [])
        self.assertIsNone(nieuw.custom_text)
        self.assertEqual(self.tpl.lines.get(product=self.product_a).custom_text, "Voor Els")

    def test_weggehaald_product_verdwijnt(self) -> None:
        self._wijzig([{"product_id": self.product_b.pk, "quantity": 1}])

        self.assertFalse(self.tpl.lines.filter(product=self.product_a).exists())
        self.assertEqual(self.tpl.lines.count(), 1)

    def test_expliciete_optie_ids_vervangen_de_oude(self) -> None:
        self._wijzig(
            [
                {
                    "product_id": self.product_a.pk,
                    "quantity": 2,
                    "selected_option_ids": [self.donker.pk],
                    "custom_text": "",
                }
            ]
        )

        regel = self.tpl.lines.get()
        self.assertEqual([o["id"] for o in regel.selected_options], [str(self.donker.pk)])
        self.assertEqual(regel.selected_options[0]["name"], "Donker")
        self.assertIsNone(regel.custom_text)

    def test_twee_regels_zelfde_product_op_volgorde(self) -> None:
        """Twee regels Brood (met en zonder optie) blijven elk zichzelf."""
        tweede = ScheduleTemplateLine.objects.create(
            template=self.tpl, product=self.product_a, quantity=1, selected_options=[]
        )

        self._wijzig(
            [
                {"product_id": self.product_a.pk, "quantity": 5},
                {"product_id": self.product_a.pk, "quantity": 6},
            ]
        )

        eerste = ScheduleTemplateLine.objects.get(pk=self.regel.pk)
        self.assertEqual((eerste.quantity, eerste.custom_text), (5, "Voor Els"))
        tweede.refresh_from_db()
        self.assertEqual((tweede.quantity, tweede.selected_options), (6, []))

    def test_audit_snapshot_noemt_opties_en_tekst(self) -> None:
        self._wijzig([{"product_id": self.product_a.pk, "quantity": 3}])

        log = AuditLog.objects.filter(action="template_lines_changed").latest("id")
        nieuw = log.field_changes["lines"]["new"][0]
        self.assertEqual(nieuw["option_ids"], [self.gesneden.pk])
        self.assertEqual(nieuw["custom_text"], "Voor Els")


class TemplateRegelsHelperTests(_BehoudBase):
    """De helpers rechtstreeks, zonder de checks van `update_template_lines`."""

    def test_nieuwe_regels_en_snapshot(self) -> None:
        nieuwe_regels(self.tpl, [{"product_id": self.product_a.pk, "quantity": 7}])

        self.assertEqual(
            regels_snapshot(self.tpl),
            [
                {
                    "id": self.regel.pk,
                    "product_id": self.product_a.pk,
                    "quantity": 7,
                    "option_ids": [self.gesneden.pk],
                    "custom_text": "Voor Els",
                }
            ],
        )


class TemplateLinesBehoudFailClosedTests(_BehoudBase):
    """Service is het vangnet: foute optie of tekst wijzigt niets."""

    def _verwacht_weigering(self, regel: dict[str, object]) -> None:
        with self.assertRaises(InvalidProductForTemplateError):
            self._wijzig([regel])
        self.regel.refresh_from_db()
        self.assertEqual(self.regel.quantity, 2)
        self.assertEqual(self.regel.custom_text, "Voor Els")

    def test_optie_van_ander_product(self) -> None:
        vreemd = ProductOption.objects.create(
            product=self.product_b, name="Boter", price_adjustment=Decimal("0")
        )
        self._verwacht_weigering(
            {"product_id": self.product_a.pk, "quantity": 3, "selected_option_ids": [vreemd.pk]}
        )

    def test_optie_van_andere_tenant(self) -> None:
        from core.models import Tenant

        ander = Tenant.objects.create(name="Ander", slug="ander-behoud")
        vreemd_product = Product.objects.create(
            tenant=ander, name="Vreemd", vat_category=self.vat_laag, is_active=True
        )
        vreemd = ProductOption.objects.create(
            product=vreemd_product, name="X", price_adjustment=Decimal("0")
        )
        self._verwacht_weigering(
            {"product_id": self.product_a.pk, "quantity": 3, "selected_option_ids": [vreemd.pk]}
        )

    def test_tekst_op_product_zonder_tekst(self) -> None:
        self._verwacht_weigering(
            {"product_id": self.product_b.pk, "quantity": 1, "custom_text": "Hoi"}
        )


class TemplateLinesBehoudSerializerTests(_BehoudBase):
    def test_optie_ids_en_tekst_optioneel(self) -> None:
        s = ScheduleWijzigSerializer(
            context={"tenant": self.tenant},
            data={"lines": [{"product_id": self.product_a.pk, "quantity": 1}]},
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertNotIn("selected_option_ids", s.validated_data["lines"][0])
        self.assertNotIn("custom_text", s.validated_data["lines"][0])

    def test_optie_ids_moeten_getallen_zijn(self) -> None:
        s = ScheduleWijzigSerializer(
            context={"tenant": self.tenant},
            data={
                "lines": [
                    {"product_id": self.product_a.pk, "quantity": 1, "selected_option_ids": ["x"]}
                ]
            },
        )
        self.assertFalse(s.is_valid())

    def test_endpoint_weigert_vreemde_optie_met_400(self) -> None:
        vreemd = ProductOption.objects.create(
            product=self.product_b, name="Boter", price_adjustment=Decimal("0")
        )
        self.client.force_login(self.user)
        resp = self.client.post(
            f"/api/order-schedules/{self.schedule.pk}/wijzig/",
            {
                "lines": [
                    {
                        "product_id": self.product_a.pk,
                        "quantity": 3,
                        "selected_option_ids": [vreemd.pk],
                    }
                ]
            },
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)
        self.regel.refresh_from_db()
        self.assertEqual(self.regel.quantity, 2)
