"""Settings-tab Deegpotten: de bakker richt zijn potten in en stelt ze bij.

Twee momenten met een andere staat van mind. **Inrichten** gebeurt een keer,
rustig: welke basisdegen maak ik, hoeveel kilo per bakdag, welke afhaaldagen
komen eruit, en welke producten. **Bijstellen** gebeurt wekelijks of op de dag
zelf, snel: de kilo's van een losse dag omhoog of omlaag zonder door een
instellingenboom te hoeven.

Het scherm rendert server-side en schrijft via de bestaande endpoints
(``/api/dough-pools/``), zodat er maar een buitendeur is: dezelfde serializer,
hetzelfde logboek, hetzelfde vangnet. Na een geslaagde wijziging herlaadt de
pagina; dit is een inricht-scherm, geen live dashboard.

**Een product zonder deeggewicht wordt getoond, niet weggelaten.** Zou het stil
uit de lijst verdwijnen, dan denkt de bakker dat het uit de pot komt terwijl het
in werkelijkheid onbeperkt doorverkoopt. Het staat er dus bij met de melding dat
het niet gewogen kan worden.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

from django.db.models import Q
from django.utils.translation import gettext

from core.views_settings_base import SettingsTabView
from production.weekdag_namen import weekdag_kort, weekdag_naam
from products.models import DoughPool
from products.services.dough_weight import dough_grams_for_members

if TYPE_CHECKING:
    from django.http import HttpRequest

WEEKDAGEN: list[tuple[str, str]] = [
    ("1", "maandag"),
    ("2", "dinsdag"),
    ("3", "woensdag"),
    ("4", "donderdag"),
    ("5", "vrijdag"),
    ("6", "zaterdag"),
    ("7", "zondag"),
]


def _kilo_label(raw: Any) -> str:
    """De kilo's zoals een bakker ze schrijft: 80, niet 80.000.

    In het veld staat een Decimal-string met drie decimalen, want dat is wat de
    rekenkant nodig heeft. Op het scherm leest "80.000 kg" in het Nederlands als
    tachtigduizend kilo, en dat is precies het getal waar deze pagina over gaat.
    """
    try:
        kilos = Decimal(str(raw))
    except (InvalidOperation, ValueError):
        return str(raw)
    heel = kilos.quantize(Decimal(1)) if kilos == kilos.to_integral_value() else kilos.normalize()
    return f"{heel}".replace(".", ",")


def _dagen_van(pool: DoughPool) -> list[dict[str, Any]]:
    """Het weekschema als zeven rijen, ook als de pot er nog geen heeft."""
    schema = pool.bake_schedule or {}
    rijen = []
    for nummer, _naam in WEEKDAGEN:
        dag = schema.get(nummer) or {}
        bedient = dag.get("serves") or []
        rijen.append(
            {
                "nummer": nummer,
                "naam": weekdag_naam(int(nummer) - 1),
                "bakt": bool(dag.get("bakes")),
                "kilos": _kilo_label(dag.get("kilos") or "0"),
                "bedient": ", ".join(
                    weekdag_kort(int(d) - 1) for d in bedient if str(d) in dict(WEEKDAGEN)
                ),
            }
        )
    return rijen


def _leden_van(pool: DoughPool) -> list[dict[str, Any]]:
    """De leden met hun deeggewicht per stuk, of de melding dat het niet kan."""
    leden = list(pool.members.all())
    gewichten = dough_grams_for_members(leden)
    return [
        {
            "naam": lid.product.name,
            "product_id": lid.product_id,
            "grams": gewichten.grams.get(lid.product_id),
            "handmatig": lid.manual_dough_grams is not None,
            "weegbaar": lid.product_id in gewichten.grams,
        }
        for lid in sorted(leden, key=lambda lid: lid.product.name)
    ]


def _kiesbare_producten(pool: DoughPool, tenant: Any) -> list[dict[str, Any]]:
    """De producten waaruit de bakker de leden van deze pot kiest.

    Alles wat te koop is op capacity-root-niveau, met twee markeringen: zit het
    er al in, en stelt het recept het voor. Producten die in een ANDERE pot
    zitten staan er niet bij; een product hoort bij hoogstens een pot en anders
    telt zijn deeg dubbel.
    """
    from products.models import DoughPoolMember, Product
    from products.services.dough_pool_suggest import suggested_members

    bezet = set(
        DoughPoolMember.objects.for_tenant(tenant)
        .exclude(pool=pool)
        .values_list("product_id", flat=True)
    )
    leden = {lid.product_id for lid in pool.members.all()}
    voorgesteld = {product.pk for product in suggested_members(pool, tenant)}
    # Actieve producten PLUS de huidige leden, ook als die tijdelijk op inactief
    # staan. Zonder dat laatste staat een seizoensproduct niet in de lijst, terwijl
    # het scherm de volledige ledenlijst terugstuurt: het lid zou er dan uitvallen
    # bij een opslag die over een ander product ging, en daarna zonder deegplafond
    # verkopen.
    kiesbaar = (
        Product.objects.for_tenant(tenant)
        .parents_only()
        .filter(Q(is_active=True) | Q(pk__in=leden))
        .exclude(pk__in=bezet)
        .order_by("name")
    )
    return [
        {
            "id": product.pk,
            "naam": product.name,
            "is_lid": product.pk in leden,
            "voorgesteld": product.pk in voorgesteld,
            "inactief": not product.is_active,
        }
        for product in kiesbaar
    ]


def _degen_voor(pool: DoughPool, degen: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """De keuzelijst voor deze pot, met zijn eigen recept er altijd bij.

    Een deeg verdwijnt uit de afleiding zodra de laatste basisdeeg-koppeling weg
    is, terwijl de pot er nog aan hangt. Stond het er dan niet bij, dan toonde
    het scherm "geen recept gekoppeld" terwijl het voorstel gewoon op dat recept
    bleef draaien, en was de koppeling niet meer los te maken.
    """
    if pool.recipe_id is None or any(pk == pool.recipe_id for pk, _naam in degen):
        return degen
    naam = pool.recipe.name if pool.recipe else gettext("onbekend recept")
    return sorted([*degen, (pool.recipe_id, naam)], key=lambda paar: paar[1].lower())


class DeegpottenSettingsView(SettingsTabView):
    """Tab Deegpotten; alleen bereikbaar als de feature aan staat."""

    tab_slug = "deegpotten"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        from products.services.dough_pool_suggest import beschikbare_degen

        tenant = request.tenant  # type: ignore[attr-defined]
        degen = beschikbare_degen(tenant)
        potten = (
            DoughPool.objects.for_tenant(tenant)
            .prefetch_related(
                "members__product",
                "members__product__recipe",
                "members__product__tenant",
                "members__product__recipe__tenant",
            )
            .order_by("name")
        )
        return {
            "weekdagen": WEEKDAGEN,
            # Namen en afkortingen in de taal van de medewerker, voor het script.
            "weekdagen_json": [
                {
                    "nummer": int(nummer),
                    "kort": weekdag_kort(int(nummer) - 1),
                    "naam": weekdag_naam(int(nummer) - 1),
                }
                for nummer, _naam in WEEKDAGEN
            ],
            # De degen die deze bakkerij al in zijn recepten heeft. Leeg wanneer
            # er nergens een basisdeeg-koppeling ligt; dan kiest de bakker de
            # producten met de hand en is er niets te kiezen.
            "degen": beschikbare_degen(tenant),
            "dough_pools": [
                {
                    "pool": pool,
                    "schema_id": f"pot-schema-{pool.pk}",
                    "dagen": _dagen_van(pool),
                    "leden": _leden_van(pool),
                    "onweegbaar": sum(1 for lid in _leden_van(pool) if not lid["weegbaar"]),
                    "degen": _degen_voor(pool, degen),
                    "kiesbaar": _kiesbare_producten(pool, tenant),
                    "kiesbaar_id": f"pot-kiesbaar-{pool.pk}",
                }
                for pool in potten
            ],
        }
