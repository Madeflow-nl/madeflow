"""Tests for email retry with exponential backoff on Mailgun rate limits."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from anymail.exceptions import AnymailRequestsAPIError
from django.test import TestCase, override_settings

from notifications.services import (
    _RETRY_BASE_DELAY,
    _RETRY_MAX,
    send_email,
)


def _make_anymail_error(status_code: int) -> AnymailRequestsAPIError:
    """Create an AnymailRequestsAPIError with a given status_code."""
    response = MagicMock()
    response.status_code = status_code
    return AnymailRequestsAPIError(response=response)


_TEMPLATE = "emails/order_confirmed_pickup.html"
_CONTEXT = {"subject": "Test Subject"}
_RECIPIENT = "test@example.com"


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    DEFAULT_FROM_EMAIL="noreply@example.com",
)
@patch("notifications.services.render_to_string", return_value="<p>test</p>")
class SendEmailRetryTests(TestCase):
    """Tests for retry logic in send_email()."""

    @patch("notifications.services.time.sleep")
    @patch("notifications.services.EmailMultiAlternatives.send")
    def test_retries_on_status_420(
        self, mock_send: MagicMock, mock_sleep: MagicMock, _mock_render: MagicMock
    ) -> None:
        """send_email retries on HTTP 420 and succeeds on second attempt."""
        mock_send.side_effect = [_make_anymail_error(420), None]

        result = send_email(_TEMPLATE, _CONTEXT, _RECIPIENT)

        self.assertTrue(result)
        self.assertEqual(mock_send.call_count, 2)
        mock_sleep.assert_called_once_with(_RETRY_BASE_DELAY * (4**0))

    @patch("notifications.services.time.sleep")
    @patch("notifications.services.EmailMultiAlternatives.send")
    def test_retries_on_status_429(
        self, mock_send: MagicMock, mock_sleep: MagicMock, _mock_render: MagicMock
    ) -> None:
        """send_email retries on HTTP 429 and succeeds on second attempt."""
        mock_send.side_effect = [_make_anymail_error(429), None]

        result = send_email(_TEMPLATE, _CONTEXT, _RECIPIENT)

        self.assertTrue(result)
        self.assertEqual(mock_send.call_count, 2)
        mock_sleep.assert_called_once_with(_RETRY_BASE_DELAY * (4**0))

    @patch("notifications.services.time.sleep")
    @patch("notifications.services.EmailMultiAlternatives.send")
    def test_returns_false_after_max_retries(
        self, mock_send: MagicMock, mock_sleep: MagicMock, _mock_render: MagicMock
    ) -> None:
        """send_email returns False after exhausting all retry attempts."""
        mock_send.side_effect = [_make_anymail_error(429)] * _RETRY_MAX

        result = send_email(_TEMPLATE, _CONTEXT, _RECIPIENT)

        self.assertFalse(result)
        self.assertEqual(mock_send.call_count, _RETRY_MAX)
        # sleep called for all attempts except the last one
        self.assertEqual(mock_sleep.call_count, _RETRY_MAX - 1)

    @patch("notifications.services.time.sleep")
    @patch("notifications.services.EmailMultiAlternatives.send")
    def test_no_retry_on_status_400(
        self, mock_send: MagicMock, mock_sleep: MagicMock, _mock_render: MagicMock
    ) -> None:
        """send_email does not retry on non-retryable HTTP status (400)."""
        mock_send.side_effect = _make_anymail_error(400)

        result = send_email(_TEMPLATE, _CONTEXT, _RECIPIENT)

        self.assertFalse(result)
        self.assertEqual(mock_send.call_count, 1)
        mock_sleep.assert_not_called()

    @patch("notifications.services.time.sleep")
    @patch("notifications.services.EmailMultiAlternatives.send")
    def test_no_retry_on_non_anymail_exception(
        self, mock_send: MagicMock, mock_sleep: MagicMock, _mock_render: MagicMock
    ) -> None:
        """send_email does not retry on generic exceptions."""
        mock_send.side_effect = ConnectionError("connection refused")

        result = send_email(_TEMPLATE, _CONTEXT, _RECIPIENT)

        self.assertFalse(result)
        self.assertEqual(mock_send.call_count, 1)
        mock_sleep.assert_not_called()

    @patch("notifications.services.time.sleep")
    @patch("notifications.services.EmailMultiAlternatives.send")
    def test_exponential_backoff_delays(
        self, mock_send: MagicMock, mock_sleep: MagicMock, _mock_render: MagicMock
    ) -> None:
        """Retry delays follow exponential backoff: 1s, 4s."""
        mock_send.side_effect = [_make_anymail_error(429)] * _RETRY_MAX

        send_email(_TEMPLATE, _CONTEXT, _RECIPIENT)

        expected_delays = [_RETRY_BASE_DELAY * (4**i) for i in range(_RETRY_MAX - 1)]
        actual_delays = [call.args[0] for call in mock_sleep.call_args_list]
        self.assertEqual(actual_delays, expected_delays)

    @patch("notifications.services.time.sleep")
    @patch("notifications.services.EmailMultiAlternatives.send")
    def test_successful_send_no_retry(
        self, mock_send: MagicMock, mock_sleep: MagicMock, _mock_render: MagicMock
    ) -> None:
        """Successful send on first attempt does not trigger retry logic."""
        mock_send.return_value = None

        result = send_email(_TEMPLATE, _CONTEXT, _RECIPIENT)

        self.assertTrue(result)
        self.assertEqual(mock_send.call_count, 1)
        mock_sleep.assert_not_called()
