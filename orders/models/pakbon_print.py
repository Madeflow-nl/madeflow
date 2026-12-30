"""Modellen voor het automatisch printen van pakbonnen door een print-agent.

De print-agent is een script op een machine in de bakkerij dat elke ochtend de
pakbonnen van de dag ophaalt en naar de printer stuurt. Hij meldt zich met een
tenant-gebonden machinecredential, naar het patroon van ``OvenScreenDevice``.
"""

from __future__ import annotations

from django.db import models

from core.managers import TenantQuerySet


class PakbonPrintAgent(models.Model):
    """Intrekbare machinecredential voor de pakbon-print-agent van een tenant.

    Alleen de SHA-256-hash van het hoge-entropiesecret wordt opgeslagen. Het
    model bevat bewust geen medewerker, sessie of gebruiksdata. Intrekken zet
    ``revoked_at``; de rij blijft bestaan als auditmetadata. Een label is uniek
    per tenant zolang de agent actief is; na intrekken mag het label opnieuw.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="pakbon_print_agents",
    )
    label = models.CharField(
        max_length=120,
        help_text="Niet-persoonlijke naam van de print-computer, bijvoorbeeld 'bakkerij-printer'.",
    )
    token_hash = models.CharField(
        max_length=64,
        unique=True,
        help_text="SHA-256-hash van het agent-credential; nooit het ruwe secret.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Gezet zodra het credential is ingetrokken; de rij blijft bewaard.",
    )

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["tenant", "token_hash", "revoked_at"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "label"],
                condition=models.Q(revoked_at__isnull=True),
                name="orders_pakbonprintagent_actief_label_uniek",
            ),
        ]

    def __str__(self) -> str:
        state = "ingetrokken" if self.revoked_at else "actief"
        return f"PakbonPrintAgent {self.label} ({state})"

    def __repr__(self) -> str:
        state = "revoked" if self.revoked_at else "active"
        return (
            f"<PakbonPrintAgent id={self.pk!r} tenant_id={self.tenant_id!r} "
            f"label={self.label!r} state={state}>"
        )


class PakbonPrintRun(models.Model):
    """Een ophaalronde van de print-agent: welke dag, hoeveel pakbonnen, wanneer.

    Elke geslaagde call op het dag-endpoint is een eigen run, ook bij nul
    pakbonnen (de agent was er, er was niets te printen). De bewaking leest
    hieruit of een tenant met een actieve agent vandaag een ronde heeft gehad.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="pakbon_print_runs",
    )
    agent = models.ForeignKey(
        PakbonPrintAgent,
        on_delete=models.PROTECT,
        related_name="print_runs",
    )
    datum = models.DateField(help_text="De dag waarvan de pakbonnen zijn opgehaald.")
    aantal_pakbonnen = models.PositiveIntegerField()
    opgehaald_op = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-opgehaald_op"]
        indexes = [
            models.Index(fields=["tenant", "datum"]),
        ]

    def __str__(self) -> str:
        return f"PakbonPrintRun {self.datum} ({self.aantal_pakbonnen} pakbonnen)"


class PakbonPrintAlarm(models.Model):
    """Dedupe-marker voor de gemist-mail: een rij per (tenant, datum).

    ``get_or_create`` met ``created=True`` betekent: vandaag nog niet gemeld.
    Faalt de mail, dan wordt de rij weer verwijderd zodat een volgende run
    het opnieuw probeert (heartbeat-patroon).
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="pakbon_print_alarms",
    )
    datum = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("tenant", "datum")]
        indexes = [
            models.Index(fields=["tenant", "datum"]),
        ]

    def __str__(self) -> str:
        return f"PakbonPrintAlarm {self.datum}"
