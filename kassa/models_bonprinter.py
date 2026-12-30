"""Bonprinters en printroutes (PLAN_BONPRINTERS C2, ADR-0024). ``kassa/models.py`` re-exporteert.

Een ``BonPrinter`` is een printer in de zaak met zijn profiel: wat de server moet weten om er
ESC/POS voor te maken (tekens per regel, codepage, snijmes, la, negatief). Een ``PrintRoute``
koppelt een soort bon aan een printer; meerdere routes voor dezelfde soort = de bon komt op elk
van die printers uit. Een route zonder productiesoort is de klantbon.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import models

from core.managers import TenantQuerySet


class BonPrinter(models.Model):
    """Een bonprinter in de zaak, met het profiel waarmee de server de bon maakt."""

    AANSLUITING_CHOICES = [
        ("netwerk", "Netwerk"),
    ]
    TEKENS_CHOICES = [
        (32, "58 mm (32 tekens)"),
        (42, "80 mm, klein lettertype uit (42 tekens)"),
        (48, "80 mm (48 tekens)"),
    ]
    CODEPAGE_CHOICES = [
        ("pc858", "PC858 (met euroteken)"),
        ("pc437", "PC437 (oud, zonder euroteken)"),
        ("wpc1252", "Windows-1252"),
    ]
    LA_PIN_CHOICES = [
        (0, "Pin 2 (standaard)"),
        (1, "Pin 5"),
    ]
    STATUS_CHOICES = [
        ("onbekend", "Nog niet gezien"),
        ("ok", "Klaar"),
        ("papier_op", "Papier op"),
        ("deksel_open", "Deksel open"),
        ("onbereikbaar", "Onbereikbaar"),
    ]

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="bon_printers",
    )
    naam = models.CharField(max_length=40, help_text="Bijv. 'Balie', 'Bar', 'Keuken'.")
    aansluiting = models.CharField(max_length=10, choices=AANSLUITING_CHOICES, default="netwerk")
    adres = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="IP-adres of naam in het netwerk van de zaak, bijv. 192.168.2.222.",
    )
    poort = models.PositiveIntegerField(default=9100)
    tekens_per_regel = models.PositiveSmallIntegerField(choices=TEKENS_CHOICES, default=48)
    codepage = models.CharField(max_length=10, choices=CODEPAGE_CHOICES, default="pc858")
    snijmes = models.BooleanField(default=True, help_text="Snijdt de printer de bon af?")
    heeft_kassalade = models.BooleanField(
        default=False, help_text="Hangt de kassalade aan deze printer?"
    )
    la_pin = models.PositiveSmallIntegerField(choices=LA_PIN_CHOICES, default=0)
    negatief = models.BooleanField(
        default=True, help_text="Kan wit op zwart printen (voor 'ZONDER ...')."
    )
    actief = models.BooleanField(default=True)
    laatst_gezien_at = models.DateTimeField(null=True, blank=True)
    laatste_status = models.CharField(max_length=15, choices=STATUS_CHOICES, default="onbekend")
    created_at = models.DateTimeField(auto_now_add=True)

    objects = TenantQuerySet.as_manager()

    class Meta:
        app_label = "kassa"
        ordering = ["naam"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "naam"], name="uniq_bonprinter_naam_per_tenant"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.naam} - {self.tenant}"


class PrintRoute(models.Model):
    """Een soort bon gaat naar deze printer. Geen productiesoort = de klantbon."""

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="print_routes",
    )
    productie_soort = models.ForeignKey(
        "kassa.ProductieSoort",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="routes",
        help_text="Leeg = de klantbon.",
    )
    printer = models.ForeignKey(BonPrinter, on_delete=models.CASCADE, related_name="routes")

    objects = TenantQuerySet.as_manager()

    class Meta:
        app_label = "kassa"
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "productie_soort", "printer"],
                condition=models.Q(productie_soort__isnull=False),
                name="uniq_printroute_soort_printer",
            ),
            models.UniqueConstraint(
                fields=["tenant", "printer"],
                condition=models.Q(productie_soort__isnull=True),
                name="uniq_printroute_klantbon_printer",
            ),
        ]

    def __str__(self) -> str:
        soort = self.productie_soort.naam if self.productie_soort else "Klantbon"
        return f"{soort} -> {self.printer.naam}"

    def clean(self) -> None:
        super().clean()
        if self.printer_id and self.printer.tenant_id != self.tenant_id:
            raise ValidationError({"printer": "Deze printer hoort niet bij deze bakkerij."})
        if self.productie_soort is not None and self.productie_soort.tenant_id != self.tenant_id:
            raise ValidationError(
                {"productie_soort": "Deze productiesoort hoort niet bij deze bakkerij."}
            )


class PrintJob(models.Model):
    """Eén bon (of alleen een la-puls) voor één printer, klaar voor een printbrug.

    De bytes worden bij het aanmaken gemaakt (``kassa/services/escpos.py``): wat er geprint wordt
    ligt vast, ook als het product of de printer daarna wijzigt. ``sleutel`` maakt aanmaken
    idempotent; een tweede poging met dezelfde sleutel maakt geen tweede bon.
    """

    STATUS_CHOICES = [
        ("wacht", "Wacht op een printbrug"),
        ("geleased", "Opgehaald door een printbrug"),
        ("geprint", "Geprint"),
        ("fout", "Mislukt"),
    ]

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="print_jobs",
    )
    printer = models.ForeignKey(BonPrinter, on_delete=models.CASCADE, related_name="jobs")
    soort = models.CharField(max_length=40, help_text="Bar, Keuken/coupes, Klantbon of La.")
    order = models.ForeignKey(
        "orders.Order",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="print_jobs",
    )
    inhoud = models.BinaryField(help_text="ESC/POS-bytes, ongewijzigd naar de printer.")
    sleutel = models.CharField(max_length=120)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="wacht")
    lease_tot = models.DateTimeField(null=True, blank=True)
    brug = models.ForeignKey(
        "kassa.PrintBrug",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="jobs",
        help_text="De brug die de opdracht nu heeft (of als laatste had).",
    )
    pogingen = models.PositiveSmallIntegerField(default=0)
    foutmelding = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    geprint_at = models.DateTimeField(null=True, blank=True)

    objects = TenantQuerySet.as_manager()

    class Meta:
        app_label = "kassa"
        ordering = ["created_at", "id"]
        indexes = [
            models.Index(fields=["tenant", "status", "created_at"]),
        ]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "sleutel"], name="uniq_printjob_sleutel"),
        ]

    def __str__(self) -> str:
        return f"{self.soort} -> {self.printer.naam} ({self.status})"


class PrintBrug(models.Model):
    """Een printbrug in de zaak (ADR-0024 Regel 3): haalt opdrachten op en stuurt ze naar de printer.

    Eerst de Android-kassa-app. Authenticeert met een eigen sleutel; alleen de hash staat hier.
    Intrekken zet ``revoked_at`` (geen verwijderen), zodat het logboek het kan navertellen.
    """

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="print_bruggen",
    )
    naam = models.CharField(max_length=60, help_text="Bijv. 'Balie 1 (Sunmi)'.")
    token_hash = models.CharField(max_length=64, unique=True)
    app_versie = models.CharField(max_length=40, blank=True, default="")
    laatst_gezien_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = TenantQuerySet.as_manager()

    class Meta:
        app_label = "kassa"
        ordering = ["naam"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "naam"],
                condition=models.Q(revoked_at__isnull=True),
                name="uniq_actieve_printbrug_naam",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.naam} - {self.tenant}"
