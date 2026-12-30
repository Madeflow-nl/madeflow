from __future__ import annotations

from typing import Any

from django.db import models

from core.managers import TenantQuerySet
from core.storage import tenant_upload_path
from core.validators import validate_uploaded_image


class EmailDeliveryLog(models.Model):
    """Logs Mailgun webhook events for email delivery tracking."""

    objects = TenantQuerySet.as_manager()

    class EventType(models.TextChoices):
        DELIVERED = "delivered", "Delivered"
        PERMANENT_FAIL = "permanent_fail", "Permanent fail"
        TEMPORARY_FAIL = "temporary_fail", "Temporary fail"
        COMPLAINED = "complained", "Complained"

    class AlertState(models.TextChoices):
        """Of er over deze bounce al gemeld is, en waarom wel of niet.

        Leeg = niet van toepassing (bezorging, klacht, of een rij van voor deze
        functie bestond). PENDING = tijdelijke bounce die nog kan worden
        ingehaald door een bezorging. SUPPRESSED = dat is ook gebeurd, dus er is
        bewust niet gemeld. ALERTED = gemeld.
        """

        PENDING = "pending", "Wacht op bevestiging"
        ALERTED = "alerted", "Gemeld"
        SUPPRESSED = "suppressed", "Onderdrukt, alsnog bezorgd"

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="email_delivery_logs",
    )
    event_type = models.CharField(max_length=20, choices=EventType.choices)
    recipient_email = models.EmailField()
    sender_domain = models.CharField(max_length=255)
    email_type = models.CharField(max_length=50, blank=True)
    order_id = models.IntegerField(null=True, blank=True)
    invoice_id = models.IntegerField(null=True, blank=True)
    # Mailgun-pad vult dit; Postmark-pad laat het leeg (en vult provider_event_id).
    # Partial-unique (i.p.v. kolom-unique) zodat meerdere lege waarden van het
    # Postmark-pad niet botsen; niet-lege Mailgun-ids blijven uniek.
    mailgun_event_id = models.CharField(max_length=255, blank=True, default="", db_index=True)
    # Provider-agnostisch event-id (Postmark e.a.). Additief naast mailgun_event_id:
    # het Postmark-pad vult dit, het Mailgun-pad laat het leeg.
    # Dedup via een partial-unique constraint (lege waarden mogen dubbel).
    provider_event_id = models.CharField(max_length=255, blank=True, default="", db_index=True)
    error_code = models.CharField(max_length=20, blank=True)
    error_message = models.TextField(blank=True)
    # Het bericht-id van de provider (Postmark `MessageID`). Anders dan
    # provider_event_id, dat per EVENT uniek is, is dit per MAIL gelijk: de
    # bounce en de bezorging van dezelfde mail dragen hetzelfde id. Daarmee is
    # achteraf te zien dat een "niet bezorgd" alsnog is afgeleverd (Outlook
    # weigert eerst op de ene MX en accepteert seconden later op de volgende).
    provider_message_id = models.CharField(max_length=255, blank=True, default="", db_index=True)
    # Vastgelegde taal en context van de mail (COMMIT_70), alleen als de providermetadata
    # een referentie droeg die bij deze tenant en ontvanger hoort. Oude events: leeg.
    communication_context = models.ForeignKey(
        "notifications.CommunicationContext",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="delivery_logs",
    )
    # De ruwe SMTP-respons van de ontvangende server (Postmark `Details`, door
    # Anymail aangeboden als `mta_response`). error_message bevat slechts de
    # boilerplate-omschrijving die bij het bounce-type hoort en is voor elke
    # SoftBounce identiek; de werkelijke reden staat alleen hier.
    mta_response = models.TextField(blank=True, default="")
    severity = models.CharField(max_length=20, blank=True)
    # Zie AlertState. Alleen gevuld voor bounce-events; leeg voor bezorgingen,
    # klachten en alle rijen van voor deze functie.
    alert_state = models.CharField(
        max_length=20, choices=AlertState.choices, blank=True, default="", db_index=True
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["tenant", "recipient_email"],
                name="edl_tenant_recipient_idx",
            ),
            models.Index(
                fields=["tenant", "event_type"],
                name="edl_tenant_event_idx",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["provider_event_id"],
                condition=~models.Q(provider_event_id=""),
                name="edl_provider_event_id_uniq",
            ),
            models.UniqueConstraint(
                fields=["mailgun_event_id"],
                condition=~models.Q(mailgun_event_id=""),
                name="edl_mailgun_event_id_uniq",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.event_type} → {self.recipient_email}"


class FailedOutboundEmail(models.Model):
    """Een uitgaande mail die NOOIT verstuurd is (pre-send mislukking).

    Tegenhanger van ``EmailDeliveryLog`` (dat is post-send/webhook). Hier landt
    een drop vóór Mailgun — render-fout, terminale retry, Redis-uitval — als een
    blijvende, tenant-gescoopte rij i.p.v. een vluchtige Sentry-fout (MADEFLOW-6J).
    ``idempotency_key`` is uniek zodat een dubbele capture geen tweede rij maakt.
    De vangnet-bedrading in de Celery-task volgt in COMMIT_2; lezers (digest,
    support-snapshot, herstel-UI) in COMMIT_5/COMMIT_6.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="failed_outbound_emails",
    )
    mail_type = models.CharField(max_length=50)
    recipient = models.EmailField()
    context_ids = models.JSONField(default=dict)
    idempotency_key = models.CharField(max_length=255, unique=True)
    failure_reason = models.TextField()
    attempts = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["tenant", "resolved_at"],
                name="foe_tenant_resolved_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.mail_type} → {self.recipient} (niet verstuurd)"


class BounceRetry(models.Model):
    """Ledger voor de auto-retry van transiente RBL/sender-block-bounces.

    Eén rij per logische mail (``retry_key`` = ``tenant:mail_type:subject_id``)
    houdt de retry-staat bij: hoeveel pogingen, wanneer de volgende, en of hij
    open/klaar/uitgeput is. ``next_attempt_at`` is tevens de durable wachtrij
    die de ``*/15``-sweep (COMMIT_6) afpelt — die overleeft een worker-restart,
    anders dan een lange Celery-countdown. Generiek op ``context_ids`` (zelfde
    vorm als ``FailedOutboundEmail``) zodat zowel een order-mail
    (``{"order_id": 42}``) als een klant-reminder (``{"account_id": 7}``) past.
    De scheduling-logica komt in COMMIT_4; dit is model + migratie only.
    """

    objects = TenantQuerySet.as_manager()

    class Status(models.TextChoices):
        SCHEDULED = "scheduled", "Scheduled"
        RESOLVED = "resolved", "Resolved"
        EXHAUSTED = "exhausted", "Exhausted"

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="bounce_retries",
    )
    mail_type = models.CharField(max_length=50)
    recipient = models.EmailField()
    context_ids = models.JSONField(default=dict)
    retry_key = models.CharField(max_length=255, unique=True)
    # Eigen identiteit per event en ontvanger (COMMIT_72); leeg bij oude rijen.
    communication_context = models.ForeignKey(
        "notifications.CommunicationContext",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="bounce_retries",
    )
    attempts = models.IntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.SCHEDULED,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["tenant", "status"],
                name="bounceretry_tenant_status_idx",
            ),
            models.Index(
                fields=["status", "next_attempt_at"],
                name="bounceretry_sweep_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.mail_type} → {self.recipient} ({self.status})"


class HeartbeatAlarm(models.Model):
    """Dedup-ledger voor het intraday-hartslagalarm (COMMIT_8).

    Eén record per (tenant, datum) zodra een afwijking is gemeld, zodat de
    11:00- en 17:00-check niet twee mails per dag sturen. ``get_or_create``
    op (tenant, date) -> created=True betekent: nog niet gemeld vandaag.
    """

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="heartbeat_alarms",
    )
    date = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)

    objects = TenantQuerySet.as_manager()

    class Meta:
        unique_together = [("tenant", "date")]
        indexes = [
            models.Index(fields=["tenant", "date"]),
        ]

    def __str__(self) -> str:
        return f"Hartslag-alarm {self.tenant_id} op {self.date}"


class BroadcastDelivery(models.Model):
    """Providerbericht bindt afmelding aan bakkerij, stream en echte ontvanger."""

    objects = TenantQuerySet.as_manager()
    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE)
    email = models.EmailField(max_length=255)
    stream = models.CharField(max_length=100)
    server_id = models.PositiveIntegerField()
    provider_message_id = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)
    unsubscribed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "provider_message_id"], name="broadcast_tenant_message"
            )
        ]


class NewsletterSend(models.Model):
    """Verzendlog per ontvanger en mailing (`send_newsletter --tag`); maakt herstart veilig.

    `bezig` wordt vóór de providercall vastgelegd. Blijft een rij op `bezig` staan (crash
    tijdens versturen), dan is onbekend of de mail weg is: nooit automatisch opnieuw.
    """

    class Status(models.TextChoices):
        BEZIG = "bezig", "Bezig"
        VERSTUURD = "verstuurd", "Verstuurd"
        OVERGESLAGEN = "overgeslagen", "Overgeslagen"
        MISLUKT = "mislukt", "Mislukt"

    objects = TenantQuerySet.as_manager()
    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE)
    tag = models.CharField(max_length=64)
    email = models.EmailField(max_length=255)
    status = models.CharField(max_length=12, choices=Status.choices)
    reason = models.CharField(max_length=255, blank=True)
    provider_message_id = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "tag", "email"], name="newsletter_send_tenant_tag_email"
            )
        ]


class LatestNewsletter(models.Model):
    """De laatst verstuurde nieuwsbrief per bakkerij; nieuwe lezers krijgen hem na bevestigen.

    Eén rij per bakkerij, die bij elke volgende editie wordt vervangen. HTML en tekst bevatten de
    afmeld-plaatshouder; afbeeldingen staan als https-links (geen bijlagen).
    """

    objects = TenantQuerySet.as_manager()
    tenant = models.OneToOneField("core.Tenant", on_delete=models.CASCADE)
    tag = models.CharField(max_length=64)
    subject = models.CharField(max_length=255)
    html = models.TextField()
    text = models.TextField()
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class Verzendmails(models.Model):
    """Per bakkerij: de mails bij verzenden per post (docs/features/verzendkoppeling.md).

    Leeg tekstveld = onze standaardtekst (``notifications/services/verzendmail_tekst.py``).
    De bakkerstekst wordt nooit als template uitgevoerd; alleen vaste invulvelden worden
    vervangen.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.OneToOneField(
        "core.Tenant", on_delete=models.CASCADE, related_name="verzendmails"
    )
    ingepakt_aan = models.BooleanField(
        default=True, help_text="Klant krijgt een mail als de bakker 'Ingepakt' meldt."
    )
    foto = models.ImageField(
        upload_to=tenant_upload_path("verzendmails/"),
        blank=True,
        validators=[validate_uploaded_image],
        help_text="Vaste foto bovenaan de verzendmails (bij upload bijgesneden tot een strook).",
    )
    foto_rond = models.ImageField(
        upload_to=tenant_upload_path("verzendmails/"),
        blank=True,
        validators=[validate_uploaded_image],
        help_text="Vierkant uit dezelfde foto, voor het ronde fotootje bij de groet.",
    )
    ondertekening = models.CharField(max_length=60, blank=True, default="")
    ingepakt_onderwerp = models.CharField(max_length=150, blank=True, default="")
    ingepakt_tekst = models.TextField(max_length=2000, blank=True, default="")
    onderweg_onderwerp = models.CharField(max_length=150, blank=True, default="")
    onderweg_tekst = models.TextField(max_length=2000, blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "verzendmails"
        verbose_name_plural = "verzendmails"

    def __str__(self) -> str:
        return f"Verzendmails {self.tenant_id}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        from core.translation_models import weiger_vertaalde_weergave

        # Een vertaalde weergave (COMMIT_75) mag nooit de NL-bron overschrijven.
        weiger_vertaalde_weergave(self)
        super().save(*args, **kwargs)


# Vertaalrecords en communicatiecontext (COMMIT_66) staan in eigen modules; hier geïmporteerd
# zodat Django ze registreert.
from notifications.communication_models import CommunicationContext  # noqa: E402, F401
from notifications.translation_models import VerzendmailsTranslation  # noqa: E402, F401
