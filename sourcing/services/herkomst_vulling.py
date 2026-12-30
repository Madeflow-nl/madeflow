"""Onderzochte herkomst gecontroleerd inlezen (docs/features/winkelpaginas.md, "Vulling").

Bron: een expliciet gekozen JSON-bestand met profiel, feiten, certificaat en product-id's.
``maak_plan`` laat zien wat er zou veranderen,
``pas_toe`` schrijft het voor één leverancier in één transactie. Fail-closed: een onbekende
leverancier of een product-id dat niet bij de tenant hoort, stopt alles. Profielen komen
binnen met behoud van hun bestaande publicatiestatus. Geen foto-import; de normale
Product.save-pipeline kan bij bestaande foto's wel beeldverwerking uitvoeren.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction

from core.models import Tenant
from core.services.json_import import lees_json_object
from products.models import Product
from sourcing.models import Supplier
from sourcing.models_analyse import Analyse
from sourcing.models_certificaat import BioCertificaat, traces_url_fout
from sourcing.models_profiel import LeverancierFeit
from sourcing.services.analyse import zet_analyse
from sourcing.services.herkomst_invoer import valideer_herkomst

PROFIEL_VELDEN = ("plaats", "korte_tekst", "bron_url")


class VullingFout(Exception):
    """De vulling klopt niet met de database; er is niets geschreven."""


@dataclass
class Plan:
    supplier: Supplier
    profiel: dict[str, tuple[str, str]] = field(default_factory=dict)
    feiten: list[tuple[str, str, str]] = field(default_factory=list)
    certificaat_nieuw: dict[str, Any] | None = None
    producten: list[Product] = field(default_factory=list)
    analyses_nieuw: list[dict[str, Any]] = field(default_factory=list)

    @property
    def leeg(self) -> bool:
        return not (
            self.profiel
            or self.certificaat_nieuw
            or self.producten
            or self.analyses_nieuw
            or self._feiten_anders
        )

    @property
    def _feiten_anders(self) -> bool:
        huidig = [(f.sleutel, f.waarde, f.bron_url) for f in self.supplier.feiten.all()]
        return huidig != self.feiten


def laad(pad: Path) -> list[dict[str, Any]]:
    try:
        gegevens = lees_json_object(pad)
    except ValidationError as fout:
        raise VullingFout("; ".join(fout.messages)) from fout
    if set(gegevens) - {"leveranciers", "_uitleg"} or not isinstance(
        gegevens.get("_uitleg", ""), str
    ):
        raise VullingFout("Verwacht alleen leveranciers en optionele _uitleg als tekst.")
    regels = gegevens.get("leveranciers")
    if not isinstance(regels, list):
        raise VullingFout("leveranciers: verwacht een lijst.")
    return [_valideer(regel) for regel in regels]


def _valideer(regel: Any) -> dict[str, Any]:
    try:
        return valideer_herkomst(regel)
    except ValidationError as fout:
        raise VullingFout("; ".join(fout.messages)) from fout


def vind_leverancier(tenant: Tenant, regel: dict[str, Any]) -> Supplier:
    gevonden: dict[int, Supplier] = {}
    for naam in regel["namen_in_madeflow"]:
        for supplier in Supplier.objects.for_tenant(tenant).filter(
            name__iexact=naam, is_active=True
        ):
            gevonden[supplier.pk] = supplier
    if len(gevonden) > 1:
        raise VullingFout("De namen verwijzen naar meerdere actieve leveranciers.")
    if gevonden:
        return next(iter(gevonden.values()))
    raise VullingFout(f"Geen actieve leverancier gevonden met naam {regel['namen_in_madeflow']}.")


def _certificaat(
    regel: dict[str, Any], tenant: Tenant, supplier: Supplier
) -> dict[str, Any] | None:
    cert = regel.get("certificaat")
    if not cert:
        return None
    if traces_url_fout(cert.get("traces_url", "")):
        raise VullingFout(f"TRACES-link van {cert['nummer']} wijst niet naar het EU-register.")
    velden: dict[str, Any] = {
        "nummer": cert["nummer"],
        "geldig_van": date.fromisoformat(cert["geldig_van"]),
        "geldig_tot": date.fromisoformat(cert["geldig_tot"]),
    }
    for veld in ("controleorgaan", "traces_url", "producten", "laatste_inspectie"):
        if veld in cert:
            velden[veld] = cert[veld]
    if cert.get("laatste_inspectie") is not None:
        velden["laatste_inspectie"] = date.fromisoformat(cert["laatste_inspectie"])
    try:
        BioCertificaat(tenant=tenant, supplier=supplier, **velden).full_clean(
            validate_unique=False, validate_constraints=False
        )
    except ValidationError as fout:
        raise VullingFout("certificaat: " + "; ".join(fout.messages)) from fout
    bestaand = BioCertificaat.objects.for_tenant(tenant).filter(nummer=cert["nummer"]).first()
    if bestaand is not None:
        if bestaand.supplier_id != supplier.pk:
            raise VullingFout("Certificaatnummer behoort al aan een andere leverancier.")
        return None
    return velden


def maak_plan(tenant: Tenant, regel: dict[str, Any]) -> Plan:
    """Wat er voor deze leverancier zou veranderen; schrijft niets."""
    regel = _valideer(regel)
    supplier = vind_leverancier(tenant, regel)
    # ActivityLog.target_id is smaller than Supplier.BigAutoField.
    if not 1 <= supplier.pk <= 2**31 - 1:
        raise VullingFout("Leveranciers-ID past niet in het 32-bit activiteitenlog.")
    plan = Plan(supplier=supplier)
    for veld in PROFIEL_VELDEN:
        nieuw = regel.get(veld, "").strip()
        oud = str(getattr(supplier, veld) or "")
        if nieuw and nieuw != oud:
            plan.profiel[veld] = (oud, nieuw)
    plan.feiten = [
        (f["sleutel"], f["waarde"], f.get("bron_url", "")) for f in regel.get("feiten", [])
    ]
    plan.certificaat_nieuw = _certificaat(regel, tenant, supplier)
    ids = regel.get("producten", [])
    gevonden = {p.pk: p for p in Product.objects.for_tenant(tenant).filter(pk__in=ids)}
    ontbreekt = sorted(set(ids) - set(gevonden))
    if ontbreekt:
        raise VullingFout(
            f"Product-id's horen niet bij deze bakkerij of bestaan niet: {ontbreekt}."
        )
    plan.producten = [gevonden[i] for i in ids if gevonden[i].supplier_id != supplier.pk]
    plan.analyses_nieuw = _nieuwe_analyses(tenant, supplier, regel.get("analyses", []))
    return plan


def _nieuwe_analyses(
    tenant: Tenant, supplier: Supplier, analyses: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Analyses die er nog niet zijn (zelfde leverancier, oogstjaar en partij = al aanwezig)."""
    nieuw: list[dict[str, Any]] = []
    for a in analyses:
        product = Product.objects.for_tenant(tenant).filter(pk=a["product"]).first()
        if product is None:
            raise VullingFout(f"Analyse verwijst naar product {a['product']} buiten deze bakkerij.")
        waarden = {**a, "product": product, "rapportdatum": date.fromisoformat(a["rapportdatum"])}
        try:
            Analyse(
                tenant=tenant,
                supplier=supplier,
                **{k: v for k, v in waarden.items() if k != "waarden"},
            ).full_clean()
        except ValidationError as fout:
            raise VullingFout("analyse: " + "; ".join(fout.messages)) from fout
        bestaat = Analyse.objects.filter(
            tenant=tenant, supplier=supplier, oogstjaar=a["oogstjaar"], partij=a.get("partij", "")
        ).exists()
        if not bestaat:
            nieuw.append(waarden)
    return nieuw


def pas_toe(tenant: Tenant, regel: dict[str, Any]) -> Plan:
    """Schrijf één leverancier in één DB-transactie met behoud van de publicatiestatus."""
    # audit: geen gebruikersactie - beheercommando na akkoord van de bakker; het commando logt de uitkomst
    with transaction.atomic():
        plan = maak_plan(tenant, regel)
        supplier = plan.supplier
        for veld, (_oud, nieuw) in plan.profiel.items():
            setattr(supplier, veld, nieuw)
        if plan.profiel:
            supplier.save(update_fields=[*plan.profiel, "updated_at"])
        if plan._feiten_anders:
            supplier.feiten.all().delete()
            LeverancierFeit.objects.bulk_create(
                LeverancierFeit(supplier=supplier, sleutel=s, waarde=w, bron_url=b, volgorde=i)
                for i, (s, w, b) in enumerate(plan.feiten)
            )
        if plan.certificaat_nieuw:
            BioCertificaat.objects.create(
                tenant=tenant, supplier=supplier, **plan.certificaat_nieuw
            )
        for product in plan.producten:
            product.supplier = supplier
            product.save(update_fields=["supplier", "updated_at"])
        for a in plan.analyses_nieuw:
            zet_analyse(
                supplier=supplier,
                product=a["product"],
                oogstjaar=a["oogstjaar"],
                partij=a.get("partij", ""),
                lab=a.get("lab", ""),
                rapportdatum=a["rapportdatum"],
                bron_url=a.get("bron_url", ""),
                waarden=a["waarden"],
            )
    return plan
