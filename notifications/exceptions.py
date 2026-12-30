"""Exception-types voor de notifications app.

Worden gebruikt door `notifications.email_queue.tasks.send_email_task` om
Celery's autoretry-mechanisme te sturen: RateLimit en Transient triggeren
retry met exponential backoff, Permanent niet.

Provider-neutraal: dezelfde buckets gelden voor Mailgun én Postmark (beide
leveren Anymail's `AnymailRequestsAPIError` met een HTTP-status). De
`Mailgun*`-namen blijven als aliassen bestaan voor bestaande callers/renderers.
"""

from __future__ import annotations


class MailError(Exception):
    """Base voor alle provider-fouten in de email-queue."""


class MailRateLimit(MailError):
    """Provider gaf een rate-limit (Mailgun 420, standaard/Postmark 429). Wacht en retry."""


class MailTransient(MailError):
    """Tijdelijke fout (HTTP 5xx of network-glitch). Probeer opnieuw."""


class MailPermanent(MailError):
    """Permanente fout (overige 4xx incl. Postmark 422, of bounce). Geen retry."""


# Backwards-compat aliassen: bestaande imports (renderers, tests) blijven werken.
MailgunError = MailError
MailgunRateLimit = MailRateLimit
MailgunTransient = MailTransient
MailgunPermanent = MailPermanent
