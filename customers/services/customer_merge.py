"""Twee klantrecords samenvoegen (docs/features/klanten-samenvoegen.md).

De bron verdwijnt uit beeld (gearchiveerd, e-mailadres leeg), het doel blijft en
krijgt de bestellingen, beoordelingen en ontbrekende adressen van de bron. Er wordt
niets verwijderd: de bron blijft als spoor bestaan.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from accounts.models import CustomerAccount
from core.services.activity_log import log_activity
from customers.models import Address, Customer
from customers.models_verkooppunt import Verkooppunt
from orders.models import Order
from payments.models_mandate import DirectDebitMandate
from products.models import ProductRating
from recurring_orders.models import OrderSchedule, RecurringCheckoutIntent, ScheduleTemplate

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant

# Velden die het doel van de bron overneemt als ze bij het doel leeg zijn.
_AANVULVELDEN = ("phone", "company_name", "vat_id", "kvk_number")


class SamenvoegenGeweigerd(Exception):
    """De samenvoeging mag niet; ``redenen`` zijn zinnen voor de bakker."""

    def __init__(self, redenen: list[str]) -> None:
        super().__init__("; ".join(redenen))
        self.redenen = redenen


@dataclass(frozen=True)
class SamenvoegOverzicht:
    """Wat een samenvoeging zou doen, voor het bevestigscherm."""

    bestellingen: int
    beoordelingen: int
    adressen: int
    blokkades: list[str] = field(default_factory=list)

    @property
    def mag(self) -> bool:
        return not self.blokkades


def _blokkades(tenant: Tenant, bron: Customer, doel: Customer) -> list[str]:
    """Redenen waarom ``bron`` niet in ``doel`` mag opgaan; leeg = het mag.

    Fail-closed: alles waar geld of een login aan hangt (account, machtiging,
    vaste bestelling) of dat maar één keer per klant mag bestaan (verkooppunt)
    houdt de samenvoeging tegen in plaats van stil mee te verhuizen.
    """
    if bron.tenant_id != tenant.pk or doel.tenant_id != tenant.pk:
        return [_("Deze klanten horen niet bij deze bakkerij.")]
    if bron.pk == doel.pk:
        return [_("Een klant kan niet met zichzelf worden samengevoegd.")]
    redenen: list[str] = []
    if bron.is_system or doel.is_system:
        redenen.append(_("De klant voor toonbankverkoop kan niet worden samengevoegd."))
    if doel.is_archived:
        redenen.append(
            _("De klant die overblijft staat in het archief. Haal die klant er eerst uit.")
        )
    if CustomerAccount.objects.for_tenant(tenant).filter(customer=bron).exists():
        redenen.append(_("De klant die verdwijnt heeft een eigen webshop-account."))
    if DirectDebitMandate.objects.for_tenant(tenant).filter(customer=bron).exists():
        redenen.append(_("De klant die verdwijnt heeft een machtiging voor automatische incasso."))
    heeft_herhaling = (
        OrderSchedule.objects.for_tenant(tenant).filter(customer=bron).exists()
        or ScheduleTemplate.objects.for_tenant(tenant).filter(customer=bron).exists()
        or RecurringCheckoutIntent.objects.for_tenant(tenant).filter(customer=bron).exists()
    )
    if heeft_herhaling:
        redenen.append(_("De klant die verdwijnt heeft een vaste bestelling."))
    if Verkooppunt.objects.for_tenant(tenant).filter(customer=bron).exists():
        redenen.append(_("De klant die verdwijnt staat als verkooppunt op de site."))
    return redenen


def _te_verhuizen_adressen(bron: Customer, doel: Customer) -> list[int]:
    """Adres-pk's van de bron voor een soort die het doel nog niet heeft."""
    # tenant-unscoped: Address heeft geen tenant; bron en doel zijn al op tenant gecontroleerd.
    doel_soorten = set(Address.objects.filter(customer=doel).values_list("kind", flat=True))
    return [
        pk
        for pk, kind in Address.objects.filter(customer=bron).values_list("pk", "kind")
        if kind not in doel_soorten
    ]


def samenvoeg_overzicht(*, tenant: Tenant, bron: Customer, doel: Customer) -> SamenvoegOverzicht:
    """Tel wat er van ``bron`` naar ``doel`` zou verhuizen en waarom het eventueel niet mag.

    Waarheids-contract: leest alleen; dezelfde blokkades gelden opnieuw binnen
    ``voeg_klanten_samen``, dus dit overzicht is uitleg en geen vrijbrief.
    """
    blokkades = _blokkades(tenant, bron, doel)
    if bron.tenant_id != tenant.pk or doel.tenant_id != tenant.pk:
        return SamenvoegOverzicht(bestellingen=0, beoordelingen=0, adressen=0, blokkades=blokkades)
    return SamenvoegOverzicht(
        bestellingen=Order.objects.for_tenant(tenant).filter(customer=bron).count(),
        beoordelingen=ProductRating.objects.filter(customer=bron, order__tenant=tenant).count(),
        adressen=len(_te_verhuizen_adressen(bron, doel)),
        blokkades=blokkades,
    )


def voeg_klanten_samen(
    *,
    tenant: Tenant,
    bron_id: int,
    doel_id: int,
    actor: AbstractBaseUser | AnonymousUser | None = None,
    request: HttpRequest | None = None,
) -> Customer:
    """Laat klant ``bron_id`` opgaan in klant ``doel_id`` en geef het doel terug.

    Garandeert:
    - **Alles of niets**: één transactie, beide klanten vergrendeld; bij een
      blokkade (``SamenvoegenGeweigerd``) is er niets gewijzigd.
    - **Niets weg**: bestellingen, beoordelingen en ontbrekende adressen verhuizen;
      de bron wordt gearchiveerd met een leeg e-mailadres en een regel in de notitie.
      Leeg, zodat een nieuwe bestelling op het oude adres niet stil op een
      gearchiveerde klant landt.
    - **Doel wint**: gegevens van het doel blijven staan; alleen lege velden
      (telefoon, bedrijf, btw, KvK) worden uit de bron aangevuld.
    - **Gelogd**: één ActivityLog (``customer_merged``) op het doel met de aantallen
      en het oude e-mailadres van de bron.
    """
    with transaction.atomic():
        vergrendeld = {
            klant.pk: klant
            for klant in Customer.objects.for_tenant(tenant)
            .select_for_update()
            .filter(pk__in=[bron_id, doel_id])
            .order_by("pk")
        }
        bron: Customer | None = vergrendeld.get(bron_id)
        doel: Customer | None = vergrendeld.get(doel_id)
        if bron is None or doel is None:
            raise SamenvoegenGeweigerd([_("Deze klanten horen niet bij deze bakkerij.")])
        redenen = _blokkades(tenant, bron, doel)
        if redenen:
            raise SamenvoegenGeweigerd(redenen)

        adres_ids = _te_verhuizen_adressen(bron, doel)
        bestellingen = Order.objects.for_tenant(tenant).filter(customer=bron).update(customer=doel)
        beoordelingen = ProductRating.objects.filter(customer=bron, order__tenant=tenant).update(
            customer=doel
        )
        # tenant-unscoped: Address heeft geen tenant; de pk's komen van de vergrendelde bron.
        Address.objects.filter(pk__in=adres_ids, customer=bron).update(customer=doel)

        aangevuld = [
            veld for veld in _AANVULVELDEN if not getattr(doel, veld) and getattr(bron, veld)
        ]
        for veld in aangevuld:
            setattr(doel, veld, getattr(bron, veld))
        if bron.note.strip():
            doel.note = f"{doel.note.rstrip()}\n\n{bron.note.strip()}".strip()
            aangevuld.append("note")
        if aangevuld:
            doel.save(update_fields=[*aangevuld, "updated_at"])

        oud_adres = bron.email
        spoor = _("Samengevoegd met klant %(naam)s (nr. %(nr)s) op %(datum)s.") % {
            "naam": doel.display_name,
            "nr": doel.pk,
            "datum": timezone.localdate().strftime("%d-%m-%Y"),
        }
        if oud_adres:
            spoor += " " + _("E-mailadres was %(adres)s.") % {"adres": oud_adres}
        bron.note = f"{bron.note.rstrip()}\n\n{spoor}".strip()
        bron.email = ""
        bron.is_archived = True
        bron.save(update_fields=["note", "email", "is_archived", "updated_at"])

        log_activity(
            tenant=tenant,
            actor=actor,
            action="customer_merged",
            target_type="customer",
            target_id=doel.pk,
            target_label=doel.display_name,
            changes={
                "bron_id": bron.pk,
                "bron_naam": bron.display_name,
                "bron_email": oud_adres,
                "bestellingen": bestellingen,
                "beoordelingen": beoordelingen,
                "adressen": len(adres_ids),
                "aangevuld": aangevuld,
            },
            request=request,
        )
    return doel
