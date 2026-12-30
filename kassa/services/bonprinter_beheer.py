"""Bonprinters inrichten vanuit de backoffice (PLAN_BONPRINTERS C6, ADR-0024).

De eigenaar beheert hier printers (met profiel), productiesoorten, welke soort naar welke
printer gaat, welk scherm alles naar één printer stuurt, en klantbon en la. Elke wijziging
wordt gelogd. Tenantgrenzen: alles wordt binnen ``tenant`` opgezocht; een id van een andere
bakkerij geeft ``DoesNotExist``, net als een id dat niet bestaat.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db import transaction

from core.services.activity_log import build_changes, log_activity
from kassa.models import (
    BonPrinter,
    KassaSettings,
    KassaTrustedDevice,
    PrintRoute,
    ProductieSoort,
)

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant

    Actor = AbstractBaseUser | AnonymousUser | None

PRINTER_VELDEN = (
    "naam",
    "adres",
    "poort",
    "tekens_per_regel",
    "codepage",
    "snijmes",
    "heeft_kassalade",
    "la_pin",
    "negatief",
    "actief",
)
KLANTBON_KEUZES = ("vragen", "altijd", "nooit")


def _stand(obj: object, velden: tuple[str, ...]) -> dict[str, Any]:
    return {veld: getattr(obj, veld) for veld in velden}


def bewaar_printer(
    *,
    tenant: Tenant,
    actor: Actor,
    gegevens: dict[str, Any],
    printer_id: int | None = None,
    request: HttpRequest | None = None,
) -> BonPrinter:
    """Maak een printer of wijzig hem. Alleen de velden in ``PRINTER_VELDEN`` tellen."""
    with transaction.atomic():
        if printer_id is None:
            printer = BonPrinter(tenant=tenant)
            oud: dict[str, Any] = {}
        else:
            printer = BonPrinter.objects.for_tenant(tenant).select_for_update().get(pk=printer_id)
            oud = _stand(printer, PRINTER_VELDEN)
        for veld in PRINTER_VELDEN:
            if veld in gegevens:
                setattr(printer, veld, gegevens[veld])
        printer.naam = printer.naam.strip()
        printer.adres = printer.adres.strip()
        printer.full_clean()
        printer.save()
        log_activity(
            tenant=tenant,
            actor=actor,
            action="bonprinter_gewijzigd" if oud else "bonprinter_aangemaakt",
            target_type="bon_printer",
            target_id=printer.pk,
            target_label=printer.naam,
            changes=build_changes(oud, _stand(printer, PRINTER_VELDEN)),
            request=request,
        )
    return printer


def verwijder_printer(
    *, tenant: Tenant, actor: Actor, printer_id: int, request: HttpRequest | None = None
) -> str:
    """Verwijder een printer met zijn routes en printopdrachten; geeft de naam terug."""
    with transaction.atomic():
        printer = BonPrinter.objects.for_tenant(tenant).select_for_update().get(pk=printer_id)
        naam: str = printer.naam
        log_activity(
            tenant=tenant,
            actor=actor,
            action="bonprinter_verwijderd",
            target_type="bon_printer",
            target_id=printer.pk,
            target_label=naam,
            request=request,
        )
        printer.delete()
    return naam


def bewaar_soort(
    *,
    tenant: Tenant,
    actor: Actor,
    naam: str,
    volgorde: int = 0,
    soort_id: int | None = None,
    request: HttpRequest | None = None,
) -> ProductieSoort:
    """Maak een productiesoort (Bar, Keuken, ...) of hernoem hem."""
    with transaction.atomic():
        if soort_id is None:
            soort = ProductieSoort(tenant=tenant)
            oud: dict[str, Any] = {}
        else:
            soort = ProductieSoort.objects.for_tenant(tenant).select_for_update().get(pk=soort_id)
            oud = _stand(soort, ("naam", "volgorde"))
        soort.naam, soort.volgorde = naam.strip(), volgorde
        soort.full_clean()
        soort.save()
        log_activity(
            tenant=tenant,
            actor=actor,
            action="productiesoort_gewijzigd" if oud else "productiesoort_aangemaakt",
            target_type="productie_soort",
            target_id=soort.pk,
            target_label=soort.naam,
            changes=build_changes(oud, _stand(soort, ("naam", "volgorde"))),
            request=request,
        )
    return soort


def verwijder_soort(
    *, tenant: Tenant, actor: Actor, soort_id: int, request: HttpRequest | None = None
) -> str:
    """Verwijder een soort; producten houden dan geen soort (en printen geen productiebon)."""
    with transaction.atomic():
        soort = ProductieSoort.objects.for_tenant(tenant).select_for_update().get(pk=soort_id)
        naam: str = soort.naam
        log_activity(
            tenant=tenant,
            actor=actor,
            action="productiesoort_verwijderd",
            target_type="productie_soort",
            target_id=soort.pk,
            target_label=naam,
            request=request,
        )
        soort.delete()
    return naam


def zet_routes(
    *,
    tenant: Tenant,
    actor: Actor,
    routes: dict[int | None, set[int]],
    request: HttpRequest | None = None,
) -> None:
    """Leg vast welke printers elke soort krijgt (``None`` = de klantbon).

    De hele tabel in één keer: wat niet genoemd wordt, verdwijnt. Een soort- of printer-id
    van een andere bakkerij geeft ``ValueError``; dan verandert er niets.
    """
    with transaction.atomic():
        soorten = {s.pk: s for s in ProductieSoort.objects.for_tenant(tenant)}
        printers = {p.pk: p for p in BonPrinter.objects.for_tenant(tenant)}
        if any(s is not None and s not in soorten for s in routes) or any(
            p not in printers for ids in routes.values() for p in ids
        ):
            raise ValueError("Onbekende soort of printer.")
        bestaand = PrintRoute.objects.for_tenant(tenant)
        # of=("self",): Postgres weigert FOR UPDATE op de nullable kant van een outer join (soort mag leeg).
        oud = sorted(
            str(r)
            for r in bestaand.select_related("productie_soort", "printer").select_for_update(
                of=("self",)
            )
        )
        bestaand.delete()
        for soort_id, printer_ids in routes.items():
            for printer_id in sorted(printer_ids):
                PrintRoute.objects.create(
                    tenant=tenant,
                    productie_soort=soorten[soort_id] if soort_id is not None else None,
                    printer=printers[printer_id],
                )
        nieuw = sorted(
            str(r)
            for r in PrintRoute.objects.for_tenant(tenant).select_related(
                "productie_soort", "printer"
            )
        )
        log_activity(
            tenant=tenant,
            actor=actor,
            action="printroutes_gewijzigd",
            target_type="print_route",
            target_label="Printroutes",
            changes=build_changes({"routes": ", ".join(oud)}, {"routes": ", ".join(nieuw)}),
            request=request,
        )


def zet_schermprinter(
    *,
    tenant: Tenant,
    actor: Actor,
    apparaat_id: int,
    printer_id: int | None,
    request: HttpRequest | None = None,
) -> KassaTrustedDevice:
    """Laat een scherm alles naar één printer sturen, of (``None``) de routes volgen."""
    with transaction.atomic():
        apparaat: KassaTrustedDevice = (
            KassaTrustedDevice.objects.for_tenant(tenant)
            .select_for_update()
            .get(pk=apparaat_id, revoked_at__isnull=True)
        )
        printer = (
            None if printer_id is None else BonPrinter.objects.for_tenant(tenant).get(pk=printer_id)
        )
        oud = apparaat.alles_naar_printer.naam if apparaat.alles_naar_printer else ""
        apparaat.alles_naar_printer = printer
        apparaat.save(update_fields=["alles_naar_printer"])
        log_activity(
            tenant=tenant,
            actor=actor,
            action="schermprinter_gewijzigd",
            target_type="kassa_trusted_device",
            target_id=apparaat.pk,
            target_label=apparaat.label or f"#{apparaat.pk}",
            changes=build_changes(
                {"alles_naar_printer": oud}, {"alles_naar_printer": printer.naam if printer else ""}
            ),
            request=request,
        )
    return apparaat


def zet_printinstellingen(
    *,
    tenant: Tenant,
    actor: Actor,
    klantbon_printen: str,
    la_bij_contant: bool,
    request: HttpRequest | None = None,
) -> KassaSettings:
    """Klantbon (vragen, altijd, nooit) en of de la bij contant opengaat."""
    if klantbon_printen not in KLANTBON_KEUZES:
        raise ValueError("Onbekende keuze voor de klantbon.")
    velden = ("klantbon_printen", "la_bij_contant")
    with transaction.atomic():
        instellingen, _ = KassaSettings.objects.select_for_update().get_or_create(tenant=tenant)
        oud = _stand(instellingen, velden)
        instellingen.klantbon_printen = klantbon_printen
        instellingen.la_bij_contant = la_bij_contant
        instellingen.save(update_fields=[*velden, "updated_at"])
        log_activity(
            tenant=tenant,
            actor=actor,
            action="printinstellingen_gewijzigd",
            target_type="kassa_settings",
            target_id=instellingen.pk,
            target_label="Bon en kassalade",
            changes=build_changes(oud, _stand(instellingen, velden)),
            request=request,
        )
    return instellingen
