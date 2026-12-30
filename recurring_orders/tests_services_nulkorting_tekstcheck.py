"""Persoonlijke tekst in de vaste bestelling: getoetst, en nooit stil weg (koude blik 5, punt 2).

Bij het aanmaken toetst ``ensure_template_for_schedule`` de tekst met ``schone_custom_text``
(zelfde vloer als het wijzigpad); een ongeldige tekst gaat niet mee, de regel wel. Kan de
generator een tekst niet meer gebruiken (product staat geen tekst meer toe, of hij is te
lang), dan maakt hij de bestelling zonder die tekst en krijgt de bakker een melding.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from alerts.models import Alert
from products.models import Product
from recurring_orders.services import generate_due_order
from recurring_orders.tests_services_nulkorting import _NulklantBron


class TekstBijAanmakenTests(_NulklantBron):
    def setUp(self) -> None:
        super().setUp()
        self.regel.custom_text = "Voor Els"
        self.regel.save(update_fields=["custom_text"])

    def test_tekst_op_product_zonder_tekst_gaat_niet_mee_de_regel_wel(self) -> None:
        schedule = self._maak(created_by_tenant=True)
        assert schedule.template is not None
        regel = schedule.template.lines.get()
        self.assertEqual(regel.quantity, 2)
        self.assertFalse(regel.custom_text)

    def test_geldige_tekst_gaat_mee(self) -> None:
        Product.objects.filter(pk=self.product.pk).update(allows_custom_text=True)
        schedule = self._maak(created_by_tenant=True)
        assert schedule.template is not None
        self.assertEqual(schedule.template.lines.get().custom_text, "Voor Els")


@patch("recurring_orders.services.generate.enqueue")
class TekstBijGenererenTests(_NulklantBron):
    def setUp(self) -> None:
        super().setUp()
        Product.objects.filter(pk=self.product.pk).update(allows_custom_text=True)
        self.regel.custom_text = "Voor Els"
        self.regel.save(update_fields=["custom_text"])

    def test_tekst_die_niet_meer_mag_geeft_order_zonder_tekst_en_een_melding(
        self, _e: MagicMock
    ) -> None:
        schedule = self._maak(created_by_tenant=True)
        Product.objects.filter(pk=self.product.pk).update(allows_custom_text=False)
        schedule.refresh_from_db()

        order = generate_due_order(schedule)

        assert order is not None
        self.assertFalse(order.lines.get().custom_text)
        melding = Alert.objects.for_tenant(self.tenant).get()
        self.assertEqual(melding.alert_type, "recurring_tekst_niet_meegenomen")
        self.assertIn("Voor Els", melding.message)

    def test_geldige_tekst_gaat_gewoon_mee_zonder_melding(self, _e: MagicMock) -> None:
        schedule = self._maak(created_by_tenant=True)
        order = generate_due_order(schedule)
        assert order is not None
        self.assertEqual(order.lines.get().custom_text, "Voor Els")
        self.assertFalse(Alert.objects.for_tenant(self.tenant).exists())
