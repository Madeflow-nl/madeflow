"""Domein recepten van de brede agent-sleutel (ADR-0019, COMMIT_8).

Lezen: recepten zoeken en één recept met ingrediënten, stappen, allergenen en per gekoppeld
product het gewicht. Schrijven (groen, direct, met "Zet terug"): productiegegevens (aantal,
batchgewicht, verlies) via ``sla_recept_op`` (R13c, R16d) en de bereidingsstappen
via ``save_preparation_steps``. Ingrediënten en grammen wijzigen zit hier bewust nog niet in: dat
pad (``update_recipe``) vervangt alles tegelijk en raakt bloembasis, voordegen en batch-invoer;
het krijgt een eigen commit met allergenen voor en na.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from rest_framework import serializers

from api.services import agent_actie, agent_lezen_beheer
from api.services.agent_actie import ActieFout, Handler, Kleur, Voorbereid
from api.services.agent_lezen_beheer import LeesFout, Lezer
from core.models import Tenant
from recipes.models import Recipe
from recipes.services.calc.bereken import grammen_per_regel
from recipes.services.getal_tonen import gram_tonen, procent_tonen
from recipes.services.recipe_allergens import aggregate_recipe_allergens
from recipes.services.recipe_create import save_preparation_steps

PRODUCTIE_VELDEN = {
    "default_quantity": "batchgrootte",
    "batch_g": "batchgewicht (g)",
    "production_loss": "productieverlies (%)",
    "bake_loss": "bakverlies (%)",
}


VERLIES_VELDEN = ("production_loss", "bake_loss")

# Velden die de agent vroeger stuurde (R16d). Een oude aanroep of een oude logboekregel krijgt een
# melding; nooit stil negeren en nooit als batch lezen (het oude batchgewicht van vóór 5 dec 2026
# had een andere betekenis).
OUDE_VELDEN = {
    "final_weight": (
        "Het stuksgewicht hoort bij het product (productscherm); "
        "geef het batchgewicht als batch_g in gram."
    ),
    "batch_gewicht": (
        "batch_gewicht bestaat niet meer; geef het batchgewicht als batch_g in gram."
    ),
}


class _ZoekParams(serializers.Serializer):  # type: ignore[misc]
    tekst = serializers.CharField(required=False, allow_blank=True, max_length=80, default="")


class _ReceptParams(serializers.Serializer):  # type: ignore[misc]
    recept_id = serializers.IntegerField(min_value=1)


class ProductieParams(_ReceptParams):
    default_quantity = serializers.IntegerField(required=False, min_value=1, max_value=10000)
    # Het batchgewicht in gram (G5: alles schaalt naar rato); per batch volgt het stuk.
    batch_g = serializers.DecimalField(
        required=False,
        max_digits=9,
        decimal_places=2,
        min_value=Decimal("1"),
        max_value=Decimal("1000000"),
    )
    production_loss = serializers.DecimalField(
        required=False,
        allow_null=True,  # null = volgt de standaard van de bakkerij (R13c, "zet terug")
        max_digits=4,
        decimal_places=1,
        min_value=Decimal("0"),
        max_value=Decimal("99"),
    )
    bake_loss = serializers.DecimalField(
        required=False,
        allow_null=True,  # null = volgt de standaard van de bakkerij (R13c, "zet terug")
        max_digits=4,
        decimal_places=1,
        min_value=Decimal("0"),
        max_value=Decimal("99"),
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        oud = [OUDE_VELDEN[k] for k in OUDE_VELDEN if k in self.initial_data]
        if oud:
            raise serializers.ValidationError(oud)
        if not any(k in attrs for k in PRODUCTIE_VELDEN):
            raise serializers.ValidationError("Geef minstens één productieveld.")
        return attrs


class _Stap(serializers.Serializer):  # type: ignore[misc]
    instructie = serializers.CharField(max_length=2000)
    minuten = serializers.IntegerField(
        required=False, allow_null=True, min_value=0, max_value=10000
    )
    temperatuur = serializers.IntegerField(
        required=False, allow_null=True, min_value=0, max_value=400
    )


class StappenParams(_ReceptParams):
    stappen = _Stap(many=True, max_length=40)


def _geldig(
    serializer_class: type[serializers.Serializer], params: dict[str, Any]
) -> dict[str, Any]:
    s = serializer_class(data=params)
    if not s.is_valid():
        raise ActieFout(f"Ongeldige invoer: {s.errors}", 400)
    return dict(s.validated_data)


def _recept(tenant: Tenant, recept_id: int) -> Recipe:
    recept: Recipe | None = Recipe.objects.filter(
        tenant=tenant, pk=recept_id, is_active=True
    ).first()
    if recept is None:
        raise ActieFout("Recept niet gevonden.", 404)
    return recept


def _tekst(waarde: Any) -> Any:
    return str(waarde) if isinstance(waarde, Decimal) else waarde


def _batch_g(recept: Recipe) -> Decimal | None:
    """De batch die het scherm toont: de opgeslagen, anders die van ``lees_vorm`` (een lege batch
    gevuld zoals de opslag hem vult). ``None`` bij een deeg dat niet eenduidig is (tot R7c)."""
    from recipes.services.calc.pas_toe.opslag import NietEenduidig
    from recipes.services.calc.pas_toe.productie import lees_vorm

    if recept.batch_g is not None:
        return recept.batch_g
    try:
        return lees_vorm(recept).batch_g
    except NietEenduidig:
        return None


def _productie(recept: Recipe, velden: Any) -> dict[str, Any]:
    # De batch naar buiten op 0,01 g, zoals de regels (bewaard op 0,0001 g; de productowner 9 dec "1a").
    return {
        k: _tekst(gram_tonen(_batch_g(recept)) if k == "batch_g" else getattr(recept, k))
        for k in velden
    }


# --- lezen ---


def zoek(tenant: Tenant, params: dict[str, Any]) -> dict[str, Any]:
    s = _ZoekParams(data=params)
    if not s.is_valid():
        raise LeesFout("Ongeldige zoekopdracht.")
    qs = Recipe.objects.filter(tenant=tenant, is_active=True).select_related("category")
    if s.validated_data["tekst"]:
        qs = qs.filter(name__icontains=s.validated_data["tekst"])
    return {
        "recepten": [
            {"id": r.pk, "naam": r.name, "categorie": r.category.name if r.category else ""}
            for r in qs.order_by("name")[:20]
        ]
    }


def lees(tenant: Tenant, params: dict[str, Any]) -> dict[str, Any]:
    s = _ReceptParams(data=params)
    if not s.is_valid():
        raise LeesFout("Geef een recept_id.")
    recept = Recipe.objects.filter(tenant=tenant, pk=s.validated_data["recept_id"]).first()
    if recept is None:
        raise LeesFout("Recept niet gevonden.", 404)
    allergenen = aggregate_recipe_allergens(recept)
    berekend = grammen_per_regel(recept)
    return {
        "id": recept.pk,
        "naam": recept.name,
        "categorie": recept.category.name if recept.category else "",
        "productie": _productie(recept, PRODUCTIE_VELDEN),
        "batch_invoer": recept.batch_invoer,
        # Het stuksgewicht hoort bij het product (R16d): per actief gekoppeld product zijn gewicht.
        "producten": [
            {"id": p.pk, "naam": p.name, "gewicht_g": p.weight_grams}
            for p in recept.products.filter(tenant=tenant, is_active=True).order_by("name")
        ],
        "ingredienten": [
            {
                "naam": ri.ingredient.name,
                "gram": _tekst(gram_tonen(ri.amount_grams)),
                "gram_berekend": _tekst(berekend.get(ri.pk)),
                "procent": _tekst(procent_tonen(ri.percentage)),
                "bloem": ri.is_flour,
            }
            for ri in recept.recipe_ingredients.select_related("ingredient").order_by(
                "display_order"
            )
        ],
        "stappen": _stappen(recept),
        "allergenen": [a["label"] for a in allergenen["allergens"]],
        "allergenen_onbekend": allergenen["missing"],
    }


# --- schrijven ---


def bereid_productie(tenant: Tenant, params: dict[str, Any]) -> Voorbereid:
    data = _geldig(ProductieParams, params)
    recept = _recept(tenant, data.pop("recept_id"))
    voor = _productie(recept, data)
    if "batch_g" in data and voor["batch_g"] is None:
        raise ActieFout(
            "Dit deeg is niet eenduidig; een batchgewicht kan pas als de rekenwijze vastligt.", 400
        )
    na = {k: _tekst(v) for k, v in data.items()}
    zin = "; ".join(
        f"{PRODUCTIE_VELDEN[k]} {_leesbaar(voor[k])} wordt {_leesbaar(na[k])}" for k in data
    )

    def uitvoer() -> None:
        # R13c: dezelfde opslag als het scherm (``sla_recept_op``, één transactie, pas_toe).
        from django.core.exceptions import ValidationError

        from recipes.services.recept_opslaan import sla_recept_op

        vers = Recipe.objects.get(pk=recept.pk, tenant=tenant)
        try:
            sla_recept_op(
                vers,
                tenant,
                None,
                {k: v for k, v in data.items() if v is not None} or None,
                loaded_updated_at=vers.updated_at,
                verlies_standaard=_volgt_standaard(data),
            )
        except ValidationError as exc:  # een tak weigert (G1, V-gram, ...): niets bewaard
            raise ActieFout(" ".join(exc.messages), 400) from exc

    return Voorbereid("recipes.Recipe", str(recept.pk), voor, na, uitvoer, f"{recept.name}: {zin}")


def _leesbaar(waarde: Any) -> str:
    """Een waarde voor de logboekzin: leeg in plaats van None, een heel getal zonder ".00"."""
    if waarde is None:
        return "leeg"
    tekst = str(waarde)
    return tekst[:-3] if tekst.endswith(".00") else tekst


def _volgt_standaard(data: dict[str, Any]) -> tuple[bool, bool]:
    """Een verlies met waarde None (sleutel aanwezig) = volgt de standaard van de bakkerij."""
    return tuple(veld in data and data[veld] is None for veld in VERLIES_VELDEN)  # type: ignore[return-value]


def terug_productie(voor: dict[str, Any], object_id: str) -> dict[str, Any]:
    # Een logboekregel met een oud veld (stuksgewicht, of het batchgewicht van vóór 5 dec 2026)
    # kan niet terug: nooit als batch lezen (R16d). Een verlies dat de standaard volgde (None)
    # gaat terug naar "volgt de standaard" (R13c).
    if any(k in voor for k in OUDE_VELDEN):
        raise ActieFout(
            "Deze regel kan niet worden teruggezet: hij gaat over het stuksgewicht of het oude "
            "batchgewicht, dat bestaat niet meer bij het recept.",
            400,
        )
    terug = {
        k: v
        for k, v in voor.items()
        if k in PRODUCTIE_VELDEN and (v is not None or k in VERLIES_VELDEN)
    }
    if not terug:
        raise ActieFout("Er was geen eigen waarde om naar terug te gaan.", 400)
    return {"recept_id": int(object_id), **terug}


def _stappen(recept: Recipe) -> list[dict[str, Any]]:
    return [
        {"instructie": s.instruction, "minuten": s.duration_minutes, "temperatuur": s.temperature}
        for s in recept.preparation_steps.order_by("display_order")
    ]


def bereid_stappen(tenant: Tenant, params: dict[str, Any]) -> Voorbereid:
    data = _geldig(StappenParams, params)
    recept = _recept(tenant, data["recept_id"])
    voor = {"stappen": _stappen(recept)}
    nieuw = [
        {
            "instructie": s["instructie"].strip(),
            "minuten": s.get("minuten"),
            "temperatuur": s.get("temperatuur"),
        }
        for s in data["stappen"]
    ]

    def uitvoer() -> None:
        save_preparation_steps(
            recept,
            [
                {
                    "instruction": s["instructie"],
                    "duration_minutes": s["minuten"],
                    "temperature": s["temperatuur"],
                }
                for s in nieuw
            ],
        )

    zin = f"{recept.name}: bereiding {len(voor['stappen'])} stappen wordt {len(nieuw)} stappen"
    return Voorbereid("recipes.Recipe", str(recept.pk), voor, {"stappen": nieuw}, uitvoer, zin)


def terug_stappen(voor: dict[str, Any], object_id: str) -> dict[str, Any]:
    return {"recept_id": int(object_id), "stappen": voor["stappen"]}


agent_lezen_beheer.registreer("recepten_zoeken", Lezer("recepten", zoek))
agent_lezen_beheer.registreer("recept_lezen", Lezer("recepten", lees))
agent_actie.registreer(
    "recept_productie_wijzigen",
    Handler("recepten", Kleur.GROEN, bereid_productie, terug_productie),
)
agent_actie.registreer(
    "recept_stappen_wijzigen", Handler("recepten", Kleur.GROEN, bereid_stappen, terug_stappen)
)
