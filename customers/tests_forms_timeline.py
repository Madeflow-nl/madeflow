"""Forms van de tijdlijn.

``TimelineFilterForm``: whitelist op soort, pagina begrensd, ongeldig valt terug op alles.
``BeoordelingVerwijderForm``: alleen een beoordeling van deze klant binnen deze bakkerij.
"""

from __future__ import annotations

from django.test import SimpleTestCase

from customers.forms_timeline import (
    MAX_PAGINA,
    BeoordelingVerwijderForm,
    TimelineFilterForm,
)
from customers.tests_services_customer_timeline import TijdlijnBasis, _om

STANDAARD = {"soort": None, "alleen_misging": False, "pagina": 1}


class TimelineFilterFormTests(SimpleTestCase):
    def _filters(self, data: dict[str, str]) -> dict[str, object]:
        return TimelineFilterForm(data).filters()

    def test_leeg_is_alles_pagina_een(self) -> None:
        self.assertEqual(self._filters({}), STANDAARD)

    def test_geldige_waarden(self) -> None:
        self.assertEqual(
            self._filters({"soort": "mails", "alleen_misging": "1", "pagina": "3"}),
            {"soort": "mails", "alleen_misging": True, "pagina": 3},
        )

    def test_onbekende_soort_valt_terug_op_alles(self) -> None:
        self.assertIsNone(self._filters({"soort": "<script>"})["soort"])

    def test_ongeldige_pagina_wordt_een(self) -> None:
        for waarde in ("0", "-2", "abc", "1.5", "", "²", "١٢"):
            with self.subTest(waarde=waarde):
                self.assertEqual(self._filters({"pagina": waarde})["pagina"], 1)

    def test_pagina_is_begrensd(self) -> None:
        self.assertEqual(self._filters({"pagina": "999999"})["pagina"], MAX_PAGINA)

    def test_te_lange_invoer_geeft_standaard(self) -> None:
        self.assertEqual(self._filters({"pagina": "1234567"}), STANDAARD)


class BeoordelingVerwijderFormTests(TijdlijnBasis):
    """Wat hier doorheen komt, gaat echt weg: de poort staat dicht bij twijfel."""

    def setUp(self) -> None:
        super().setUp()
        self.rating = self._beoordeling(_om(5, 9, 0), 1, product=self.desem)

    def _form(self, beoordeling_id: object, **kwargs: object) -> BeoordelingVerwijderForm:
        return BeoordelingVerwijderForm(
            {"beoordeling_id": beoordeling_id},
            tenant=kwargs.pop("tenant", self.tenant),
            customer=kwargs.pop("customer", self.customer),
        )

    def test_eigen_beoordeling_komt_er_doorheen(self) -> None:
        form = self._form(self.rating.pk)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["beoordeling_id"], self.rating)

    def test_beoordeling_van_een_andere_bakkerij_bestaat_niet(self) -> None:
        self.assertFalse(self._form(self.rating.pk, tenant=self.other_tenant).is_valid())

    def test_beoordeling_van_een_andere_klant_bestaat_niet(self) -> None:
        self.assertFalse(self._form(self.rating.pk, customer=self.other_customer).is_valid())

    def test_onbekend_nul_negatief_en_rommel_worden_geweigerd(self) -> None:
        for waarde in (999999, 0, -1, "", "abc", "1; DROP TABLE"):
            with self.subTest(waarde=waarde):
                self.assertFalse(self._form(waarde).is_valid())
