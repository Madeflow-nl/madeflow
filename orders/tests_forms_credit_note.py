"""Forms voor creditfactuur aanmaken en terugbetaal-acties."""

from __future__ import annotations

from typing import Any

from django.test import SimpleTestCase

from orders.forms_credit_note import (
    MAX_CORRECTIONS,
    MAX_REASON_LENGTH,
    CreditNoteCreateForm,
    CreditRefundActionForm,
)


class CreditNoteCreateFormTest(SimpleTestCase):
    def _form(self, **data: Any) -> CreditNoteCreateForm:
        payload: dict[str, Any] = {"corrections": [{"line_index": 0, "new_quantity": 3}]}
        payload.update(data)
        return CreditNoteCreateForm(data=payload)

    def test_geldige_invoer(self) -> None:
        form = self._form(reason="Twee broden te veel", send_mail=False)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["corrections"], [{"line_index": 0, "new_quantity": 3}])
        self.assertEqual(form.cleaned_data["reason"], "Twee broden te veel")
        self.assertFalse(form.cleaned_data["send_mail"])

    def test_send_mail_standaard_aan(self) -> None:
        form = self._form()
        self.assertTrue(form.is_valid(), form.errors)
        self.assertTrue(form.cleaned_data["send_mail"])

    def test_send_mail_true(self) -> None:
        form = self._form(send_mail=True)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertTrue(form.cleaned_data["send_mail"])

    def test_lege_of_ontbrekende_correcties(self) -> None:
        empty: tuple[Any, ...] = ([], None, "", {"line_index": 0})
        for corrections in empty:
            with self.subTest(corrections=corrections):
                form = self._form(corrections=corrections)
                self.assertFalse(form.is_valid())
                self.assertIn("corrections", form.errors)

    def test_ongeldige_getallen(self) -> None:
        bad = [
            [{"line_index": "0", "new_quantity": 3}],
            [{"line_index": 0, "new_quantity": -1}],
            [{"line_index": 0, "new_quantity": 1.5}],
            [{"line_index": True, "new_quantity": 1}],
            [{"line_index": 0}],
            ["regel 0"],
        ]
        for corrections in bad:
            with self.subTest(corrections=corrections):
                self.assertFalse(self._form(corrections=corrections).is_valid())

    def test_dubbele_regel(self) -> None:
        form = self._form(
            corrections=[
                {"line_index": 0, "new_quantity": 3},
                {"line_index": 0, "new_quantity": 2},
            ]
        )
        self.assertFalse(form.is_valid())

    def test_te_veel_correcties(self) -> None:
        corrections = [{"line_index": i, "new_quantity": 0} for i in range(MAX_CORRECTIONS + 1)]
        self.assertFalse(self._form(corrections=corrections).is_valid())

    def test_reden_te_lang(self) -> None:
        self.assertFalse(self._form(reason="x" * (MAX_REASON_LENGTH + 1)).is_valid())


class CreditRefundActionFormTest(SimpleTestCase):
    def test_toegestane_acties(self) -> None:
        for action in ("terugbetaald", "opnieuw"):
            with self.subTest(action=action):
                form = CreditRefundActionForm(data={"action": action})
                self.assertTrue(form.is_valid(), form.errors)

    def test_onbekende_actie(self) -> None:
        for action in ("", "betaald", "refund", None):
            with self.subTest(action=action):
                self.assertFalse(CreditRefundActionForm(data={"action": action}).is_valid())
