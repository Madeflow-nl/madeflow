"""plan_retourmail: retourmails in de wachtrij (COMMIT_30)."""

from __future__ import annotations

from unittest.mock import patch

from notifications.tests_retour_mails import RetourMailBasis
from orders.services.retour_mail import plan_retourmail

ENQUEUE = "notifications.email_queue.enqueue.enqueue"


class PlanRetourmailTests(RetourMailBasis):
    def test_plan_idempotency_key_en_geen_email(self) -> None:
        with patch(ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            plan_retourmail(self.retour, "retour_aangemeld")
        self.assertEqual(
            enqueue.call_args.kwargs["idempotency_key"], f"retour-aangemeld-{self.retour.pk}"
        )
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        self.retour.order.customer.refresh_from_db()
        with patch(ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            plan_retourmail(self.retour, "retour_terugbetaald")
        enqueue.assert_not_called()
