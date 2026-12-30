"""Herhaalorders met een gedeelde keuze (PLAN_KEUZELIJSTEN COMMIT_09, ADR-0025).

De generator en de sjabloonregels lopen via de resolver van de orderregel, die sinds COMMIT_04
de centrale bron gebruikt. Deze tests bewijzen dat een keuze zonder product (gedeelde lijst)
in een vaste bestelling en in de klaarstaande bestelling werkt.
"""

from __future__ import annotations

from decimal import Decimal

from orders.models.order_line import OrderLine
from orders.services.order_edit import OrderEditService
from products.models import Keuzelijst, ProductKeuzelijst, ProductOption
from recurring_orders.models import ScheduleTemplate
from recurring_orders.services.generate import _build_line_inputs, _extract_option_ids
from recurring_orders.services.template_edit import InvalidProductForTemplateError
from recurring_orders.services.template_regels import _optie_snapshot
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase


class GedeeldeKeuzeInHerhaalorderTests(_ExtraInOrderBase):
    def setUp(self) -> None:
        super().setUp()
        self.snijden = Keuzelijst.objects.create(tenant=self.tenant, naam="Snijden")
        self.gesneden = ProductOption.objects.create(
            lijst=self.snijden, name="Gesneden", price_adjustment=Decimal("0.25")
        )
        ProductKeuzelijst.objects.create(
            tenant=self.tenant, product=self.brood, lijst=self.snijden, max=1
        )
        template = self.schedule.template
        assert template is not None
        self.template: ScheduleTemplate = template

    def test_sjabloonregel_met_gedeelde_keuze(self) -> None:
        snapshot = _optie_snapshot(self.template, self.brood, [self.gesneden.pk])
        self.assertEqual([o["name"] for o in snapshot], ["Gesneden"])
        self.assertEqual(snapshot[0]["lijst"], "Snijden")

    def test_sjabloonregel_weigert_keuze_van_niet_gekoppelde_lijst(self) -> None:
        with self.assertRaises(InvalidProductForTemplateError):
            _optie_snapshot(self.template, self.croissant, [self.gesneden.pk])

    def test_generator_neemt_gedeelde_keuze_mee(self) -> None:
        snapshot = _optie_snapshot(self.template, self.brood, [self.gesneden.pk])
        self.template.lines.filter(product=self.brood).update(selected_options=snapshot)
        regels = _build_line_inputs(self.template)
        brood = [r for r in regels if r.product_id == self.brood.pk]
        self.assertEqual(brood[0].selected_option_ids, [self.gesneden.pk])
        self.assertEqual(_extract_option_ids(snapshot), [self.gesneden.pk])

    def test_klaarstaande_bestelling_krijgt_gedeelde_keuze(self) -> None:
        OrderEditService().add_order_line(
            self.klaar, self.brood.pk, 1, selected_option_ids=[self.gesneden.pk]
        )
        regel = OrderLine.objects.filter(order=self.klaar).order_by("-id").first()
        assert regel is not None
        self.assertEqual([o["name"] for o in regel.selected_options], ["Gesneden"])
