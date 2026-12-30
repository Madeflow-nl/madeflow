"""Kaslades: contant geld per la (PLAN_KASLADES, docs/features/kaslades.md).

Elke bakkerij heeft één standaardla ("Kassalade"), die bij het eerste gebruik ontstaat. Een
kassatoestel en een afhaallocatie kunnen naar een andere la wijzen; zonder keuze geldt de
standaardla. Alle koppelingen staan in de kassa-app: kassa hangt al af van orders en payments,
dus die krijgen geen verwijzing terug.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db import IntegrityError, models, transaction

if TYPE_CHECKING:
    from core.models import Tenant

STANDAARD_NAAM = "Kassalade"


class Kaslade(models.Model):
    """Een fysieke kassalade waarin contant geld gaat en die apart geteld wordt."""

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE, related_name="kaslades")
    naam = models.CharField(max_length=60)
    actief = models.BooleanField(default=True)
    standaard = models.BooleanField(
        default=False, help_text="De la waar alles in valt zonder eigen keuze; één per bakkerij."
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-standaard", "naam"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant"],
                condition=models.Q(standaard=True),
                name="kaslade_een_standaard_per_bakkerij",
            ),
        ]

    def __str__(self) -> str:
        return self.naam


class KasladeLocatie(models.Model):
    """De la voor contant bij afhalen op deze locatie. Zonder regel: de standaardla."""

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE, related_name="+")
    location = models.OneToOneField(
        "orders.PickupLocation", on_delete=models.CASCADE, related_name="kaslade_keuze"
    )
    kaslade = models.ForeignKey(Kaslade, on_delete=models.PROTECT, related_name="locaties")


class BetalingKaslade(models.Model):
    """De la waarin een contante betaling ging, vastgelegd als het kassatoestel bekend was.

    Zonder regel bepaalt ``kassa.services.kaslade_betaling.la_van_betaling`` de la: die van de
    afhaallocatie van de bestelling, anders de standaardla (keuze 3a: oude betalingen tellen als
    de standaardla).
    """

    tenant = models.ForeignKey("core.Tenant", on_delete=models.CASCADE, related_name="+")
    payment = models.OneToOneField(
        "payments.Payment", on_delete=models.CASCADE, related_name="kaslade_keuze"
    )
    kaslade = models.ForeignKey(Kaslade, on_delete=models.PROTECT, related_name="betalingen")


def standaard_la(tenant: Tenant) -> Kaslade:
    """De standaardla van deze bakkerij; bij het eerste gebruik aangemaakt."""
    # audit: geen gebruikersactie - de standaardla ontstaat vanzelf bij het eerste gebruik
    found = Kaslade.objects.filter(tenant=tenant, standaard=True).first()
    if found is not None:
        return found
    try:
        with transaction.atomic():
            return Kaslade.objects.create(tenant=tenant, naam=STANDAARD_NAAM, standaard=True)
    except IntegrityError:  # tegelijk aangemaakt door een ander verzoek
        return Kaslade.objects.get(tenant=tenant, standaard=True)


def _geldig(la: Kaslade | None, tenant_id: int) -> bool:
    return la is not None and la.actief and la.tenant_id == tenant_id


def la_voor_toestel(device: Any) -> Kaslade:
    """De la van dit kassatoestel: de eigen la als die actief is, anders de standaardla."""
    la: Kaslade | None = getattr(device, "kaslade", None)
    if la is not None and _geldig(la, device.tenant_id):
        return la
    return standaard_la(device.tenant)


def la_voor_locatie(tenant: Tenant, location: Any) -> Kaslade:
    """De la voor contant bij afhalen op deze locatie; zonder keuze de standaardla."""
    if location is not None:
        keuze = KasladeLocatie.objects.filter(tenant=tenant, location=location).first()
        if keuze is not None and _geldig(keuze.kaslade, tenant.pk):
            return keuze.kaslade
    return standaard_la(tenant)
