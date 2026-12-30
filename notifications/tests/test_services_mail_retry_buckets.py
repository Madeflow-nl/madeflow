"""Tests voor de provider-neutrale retry-classificatie (C6 Postmark-migratie).

`_classify_mail_error` mapt een provider HTTP-status naar een retry-bucket
(`MailRateLimit`/`MailTransient`/`MailPermanent`). Dezelfde buckets gelden voor
Mailgun én Postmark — beide leveren Anymail's `AnymailRequestsAPIError`. De
buckets sturen Celery's autoretry: rate-limit + transient retryen, permanent
niet (drop -> dead-letter).
"""

from __future__ import annotations

from anymail.exceptions import AnymailRequestsAPIError
from django.test import SimpleTestCase

from notifications.email_queue.tasks import _classify_mail_error, send_email_task
from notifications.exceptions import (
    MailPermanent,
    MailRateLimit,
    MailTransient,
)


def _exc(status_code: int | None) -> AnymailRequestsAPIError:
    """Bouw een AnymailRequestsAPIError met enkel een status_code (zoals Mailgun/Postmark)."""
    exc = AnymailRequestsAPIError.__new__(AnymailRequestsAPIError)
    exc.status_code = status_code
    exc.response = None
    return exc


class MailgunBucketTests(SimpleTestCase):
    """Mailgun-statussen -> buckets (420 = Mailgun's non-standaard rate-limit)."""

    def test_420_is_rate_limit(self) -> None:
        self.assertIs(_classify_mail_error(_exc(420)), MailRateLimit)

    def test_429_is_rate_limit(self) -> None:
        self.assertIs(_classify_mail_error(_exc(429)), MailRateLimit)

    def test_500_is_transient(self) -> None:
        self.assertIs(_classify_mail_error(_exc(500)), MailTransient)

    def test_400_is_permanent(self) -> None:
        self.assertIs(_classify_mail_error(_exc(400)), MailPermanent)


class PostmarkBucketTests(SimpleTestCase):
    """Postmark-statussen -> dezelfde buckets (429 rate-limit, 422 invalid-data permanent)."""

    def test_429_is_rate_limit(self) -> None:
        self.assertIs(_classify_mail_error(_exc(429)), MailRateLimit)

    def test_422_invalid_data_is_permanent(self) -> None:
        # Postmark verpakt invalid-recipient/inactive in HTTP 422 -> niet retryen.
        self.assertIs(_classify_mail_error(_exc(422)), MailPermanent)

    def test_500_is_transient(self) -> None:
        # Postmark-infra-fout (5xx) -> retry, niet droppen.
        self.assertIs(_classify_mail_error(_exc(500)), MailTransient)

    def test_503_is_transient(self) -> None:
        self.assertIs(_classify_mail_error(_exc(503)), MailTransient)


class FailClosedBucketTests(SimpleTestCase):
    """Onbekende/ontbrekende status -> permanent (fail-closed, niet eindeloos retryen)."""

    def test_no_status_is_permanent(self) -> None:
        self.assertIs(_classify_mail_error(_exc(None)), MailPermanent)

    def test_unexpected_4xx_is_permanent(self) -> None:
        self.assertIs(_classify_mail_error(_exc(418)), MailPermanent)


class AutoretryWiringTests(SimpleTestCase):
    """De Celery-task retryt rate-limit + transient, maar niet permanent."""

    def test_autoretry_includes_rate_limit_and_transient(self) -> None:
        autoretry = send_email_task.autoretry_for
        self.assertIn(MailRateLimit, autoretry)
        self.assertIn(MailTransient, autoretry)

    def test_autoretry_excludes_permanent(self) -> None:
        # Permanent mag NOOIT geautoretry'd worden -> drop naar dead-letter.
        self.assertNotIn(MailPermanent, send_email_task.autoretry_for)
