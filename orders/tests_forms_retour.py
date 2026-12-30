"""RetourOntvangenForm: buitendeur van "Retour ontvangen" (COMMIT_27b)."""

from __future__ import annotations

from orders.forms_retour import RetourOntvangenForm
from orders.tests_services_retour_ontvangen import RetourOntvangenBasis


class RetourOntvangenFormTests(RetourOntvangenBasis):
    def test_form(self) -> None:
        sleutel = self.regel.pk
        form = RetourOntvangenForm(
            {f"ontvangen_{sleutel}": "1", f"terug_{sleutel}": "on"}, retour=self.retour
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.regel_waarden(), [(sleutel, 1, True)])
        self.assertFalse(
            RetourOntvangenForm({f"ontvangen_{sleutel}": "3"}, retour=self.retour).is_valid()
        )
        self.assertFalse(
            RetourOntvangenForm({f"ontvangen_{sleutel}": "-1"}, retour=self.retour).is_valid()
        )
        self.assertFalse(RetourOntvangenForm({}, retour=self.retour).is_valid())


class RetourCodeFormTests(RetourOntvangenBasis):
    def test_bericht(self) -> None:
        from orders.forms_retour import RetourCodeForm

        self.assertTrue(RetourCodeForm({"bericht": " Sorry. "}).is_valid())
        self.assertFalse(RetourCodeForm({"bericht": ""}).is_valid())
        self.assertFalse(RetourCodeForm({"bericht": "x" * 1001}).is_valid())
