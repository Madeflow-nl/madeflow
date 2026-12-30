"""Datamodel voor automatische incasso op vaste bestellingen.

Eigen module (en geen extra klasse in ``payments/models.py``) omdat dat bestand
al tegen de grens van 400 regels aan zit; ``payments/models.py`` re-exporteert
``DirectDebitMandate`` zodat ``from payments.models import DirectDebitMandate``
blijft werken, precies zoals de rest van de app importeert.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from django.db import models
from django.utils import timezone

from core.managers import TenantQuerySet

MANDATE_STATUS_PENDING = "pending"
MANDATE_STATUS_VALID = "valid"
MANDATE_STATUS_FAILED = "failed"
MANDATE_STATUS_REVOKED = "revoked"
MANDATE_STATUS_CHARGED_BACK = "charged_back"
#: Eerste incassobetaling van een gast in de checkout: de machtiging bestaat (of
#: ontstaat) bij Mollie, maar de klik in de mail ontbreekt nog. Staat bewust NIET
#: in ``MANDATE_OPEN_STATUSES``: telt niet mee in de unique en schrijft nooit af.
#: Zie ``docs/features/vaste-bestelling-als-gast.md``.
MANDATE_STATUS_AWAITING_ACTIVATION = "awaiting_activation"

MANDATE_STATUS_CHOICES = [
    (MANDATE_STATUS_PENDING, "Wacht op bevestiging"),
    (MANDATE_STATUS_VALID, "Actief"),
    (MANDATE_STATUS_FAILED, "Mislukt"),
    (MANDATE_STATUS_REVOKED, "Ingetrokken"),
    (MANDATE_STATUS_CHARGED_BACK, "Teruggeboekt"),
    (MANDATE_STATUS_AWAITING_ACTIVATION, "Wacht op activatie"),
]

#: Statussen waarin een mandaat "loopt": aangevraagd of geldig. Precies deze twee
#: vallen onder de partial unique-constraint. Op moduleniveau omdat een genest
#: ``class Meta`` de namen van het omhullende klasse-blok niet ziet.
MANDATE_OPEN_STATUSES = (MANDATE_STATUS_PENDING, MANDATE_STATUS_VALID)


class DirectDebitMandate(models.Model):
    """De machtiging van een klant om het maandbedrag automatisch af te schrijven.

    Ontstaat wanneer de bakker een vaste bestelling op "Automatische incasso"
    zet (``pending``) en wordt geldig zodra de klant de eerste bestelling via
    iDEAL betaalt: die eerste betaling is bij Mollie de machtiging. Het
    daadwerkelijke ``mollie_mandate_id`` komt uit het bij Mollie opgehaalde
    payment-object, nooit uit de webhook-body.

    Eén lopende machtiging per klant: de partial unique-constraint staat maar
    één rij toe met status ``pending`` of ``valid``. Een afgesloten mandaat
    (``failed``, ``revoked``, ``charged_back``) blijft staan als spoor en
    blokkeert een nieuwe aanvraag niet.

    Tenant-isolatie via ``objects.for_tenant(tenant)``. Het mandaat draagt de
    tenant zelf, want ``Payment`` doet dat niet (die resolvet zijn tenant via
    order of factuur, zie ``payments/payment_target.py``).
    """

    objects = TenantQuerySet.as_manager()

    STATUS_PENDING = MANDATE_STATUS_PENDING
    STATUS_VALID = MANDATE_STATUS_VALID
    STATUS_FAILED = MANDATE_STATUS_FAILED
    STATUS_REVOKED = MANDATE_STATUS_REVOKED
    STATUS_CHARGED_BACK = MANDATE_STATUS_CHARGED_BACK
    STATUS_AWAITING_ACTIVATION = MANDATE_STATUS_AWAITING_ACTIVATION

    STATUS_CHOICES = MANDATE_STATUS_CHOICES
    OPEN_STATUSES = MANDATE_OPEN_STATUSES

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="direct_debit_mandates",
    )
    customer = models.ForeignKey(
        "customers.Customer",
        on_delete=models.CASCADE,
        related_name="direct_debit_mandates",
    )
    schedule = models.ForeignKey(
        "recurring_orders.OrderSchedule",
        on_delete=models.SET_NULL,
        related_name="direct_debit_mandates",
        null=True,
        blank=True,
        help_text=(
            "De vaste bestelling waarvoor de machtiging is aangevraagd. Leeg als "
            "de herhaling later verdwijnt; het mandaat blijft dan bestaan als spoor."
        ),
    )
    status = models.CharField(
        max_length=20,
        choices=MANDATE_STATUS_CHOICES,
        default=MANDATE_STATUS_PENDING,
        db_index=True,
        help_text="Waar de machtiging staat in haar levensloop.",
    )
    mollie_mandate_id = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text=(
            "Mollie mandate-id (bv. mdt_h3gAaD5zP). Gevuld zodra de eerste betaling "
            "geslaagd is; uitsluitend uit het opgehaalde payment-object, nooit uit "
            "de webhook-body."
        ),
    )
    first_payment = models.OneToOneField(
        "payments.Payment",
        on_delete=models.SET_NULL,
        related_name="mandate_request",
        null=True,
        blank=True,
        help_text=(
            "De iDEAL-betaling van de eerste bestelling. De webhook herkent via het "
            "omgekeerde pad (payment.mandate_request) dat een betaling een machtiging is."
        ),
    )
    attempt = models.PositiveIntegerField(
        default=1,
        help_text=(
            "Pogingnummer van de eerste bestelling. Loopt op als een eerdere poging "
            "verviel of mislukte; zit in de idempotency-key van die order."
        ),
    )
    requested_at = models.DateTimeField(
        default=timezone.now,
        help_text="Wanneer de bakker de machtiging aanvroeg.",
    )
    invite_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Wanneer de bevestigmail (opnieuw) verstuurd is. Zit in de token-payload, "
            "zodat 'mail opnieuw sturen' een nieuw token oplevert."
        ),
    )
    confirmed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Wanneer de machtiging geldig werd (eerste betaling geslaagd).",
    )
    confirmed_ip = models.GenericIPAddressField(
        null=True,
        blank=True,
        help_text="IP-adres waarvandaan de klant bevestigde; bewijs bij een geschil.",
    )
    confirmation_snapshot = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "Wat de klant zag op het moment van bevestigen: regels, weekbedrag, "
            "beloftetekst en tijdstip. Vastgelegd, niet herberekend."
        ),
    )
    last_failure_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Wanneer de laatste afschrijving of machtiging mislukte.",
    )
    revoke_attempts = models.PositiveSmallIntegerField(
        default=0,
        help_text=(
            "Mislukte pogingen om deze machtiging bij Mollie in te trekken "
            "(vaste bestelling als gast). Na drie pogingen gaat er een fout naar Sentry."
        ),
    )
    last_failure_reason = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Reden van de laatste mislukking, in de woorden van Mollie.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            # Fail-closed vangnet (ADR-0002 regel 2): geldt op elk schrijfpad,
            # niet alleen op de buitendeur. Twee lopende machtigingen voor
            # dezelfde klant zou betekenen dat niet te zeggen is met welke
            # machtiging er afgeschreven wordt.
            models.UniqueConstraint(
                fields=["tenant", "customer"],
                condition=models.Q(status__in=MANDATE_OPEN_STATUSES),
                name="unique_open_mandate_per_customer",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "status"]),
        ]

    def __str__(self) -> str:
        return f"Machtiging {self.customer_id} ({self.status})"
