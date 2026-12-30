"""De machtiging-badge in de backoffice (PLAN_HERHALING_INCASSO COMMIT_15).

Vijf statussen, vijf labels, één bron. Twee labels voor dezelfde staat zou de
bakker onzeker maken over wat er met het geld gebeurt.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from payments.models import DirectDebitMandate
from payments.services_direct_debit import mandate_display


class MandateDisplayTests(FrozenTimeMixin, MadeFlowTestCase):
    """Label, kleur en tooltip per status."""

    def _mandate(self, status: str, **velden: object) -> DirectDebitMandate:
        DirectDebitMandate.objects.filter(customer=self.customer).delete()
        return DirectDebitMandate.objects.create(
            tenant=self.tenant, customer=self.customer, status=status, **velden
        )

    def test_zonder_machtiging_geen_badge(self) -> None:
        self.assertIsNone(mandate_display(self.customer))

    def test_wachtend_is_oranje_met_verzenddatum(self) -> None:
        self._mandate("pending", invite_sent_at=timezone.now())
        weergave = mandate_display(self.customer)
        assert weergave is not None
        self.assertEqual(weergave.label, "Wacht op bevestiging")
        self.assertEqual(weergave.badge_class, "badge--warning")
        self.assertIn("06-05-2026", weergave.tooltip)

    def test_actief_is_groen(self) -> None:
        self._mandate("valid", mollie_mandate_id="mdt_abc")
        weergave = mandate_display(self.customer)
        assert weergave is not None
        self.assertEqual(weergave.label, "Machtiging actief")
        self.assertEqual(weergave.badge_class, "badge--success")

    def test_mislukt_noemt_de_datum_in_de_tooltip(self) -> None:
        self._mandate("failed", last_failure_at=timezone.now() - timedelta(days=1))
        weergave = mandate_display(self.customer)
        assert weergave is not None
        self.assertEqual(weergave.badge_class, "badge--danger")
        self.assertIn("05-05-2026", weergave.tooltip)
        self.assertIn("mislukt", weergave.tooltip)

    def test_teruggeboekt_noemt_terugboeking(self) -> None:
        self._mandate("charged_back", last_failure_at=timezone.now())
        weergave = mandate_display(self.customer)
        assert weergave is not None
        self.assertEqual(weergave.label, "Teruggeboekt")
        self.assertIn("teruggeboekt", weergave.tooltip)

    def test_ingetrokken_is_rood(self) -> None:
        self._mandate("revoked")
        weergave = mandate_display(self.customer)
        assert weergave is not None
        self.assertEqual(weergave.label, "Machtiging ingetrokken")
        self.assertEqual(weergave.badge_class, "badge--danger")

    def test_laatste_machtiging_wint(self) -> None:
        """Na intrekken en opnieuw aanvragen telt de nieuwe stand."""
        self._mandate("revoked")
        DirectDebitMandate.objects.create(
            tenant=self.tenant, customer=self.customer, status="pending"
        )
        weergave = mandate_display(self.customer)
        assert weergave is not None
        self.assertEqual(weergave.status, "pending")
