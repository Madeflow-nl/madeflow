"""Vormenbibliotheek voor het rekenharnas.

`bouw_vormen` zet de 37 receptvormen van het onderzoek van 5 dec 2026 in de testdatabase
(enkelvoudig, voordeeg en desem, eigen regel zonder bloem naast vaste koppels, basisdeeg-
varianten, batch). `bouw_internet` zet de 20 producten en 21 subrecepten uit `internet.json`
erin: openbaar gepubliceerde bakkersrecepten, opgeslagen zoals het receptscherm ze wegschreef
toen ze erin getypt werden (bron-URL per recept, alleen hoeveelheden).

Plan: docs/plans/PLAN_RECEPT_EEN_REKENBRON.md.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient

D = Decimal
INTERNET = Path(__file__).with_name("internet.json")


def _ing(tenant: Any, naam: str) -> Ingredient:
    cat = "bloem" if "meel" in naam.lower() or "bloem" in naam.lower() else "overig"
    if "water" in naam.lower():
        cat = "vloeistof"
    return Ingredient.objects.get_or_create(tenant=tenant, name=naam, defaults={"category": cat})[0]


def regels(recept: Recipe, tenant: Any, rijen: list[tuple[Any, ...]]) -> None:
    for volgorde, rij in enumerate(rijen):
        naam, pct, gram = rij[0], rij[1], rij[2]
        meel = rij[3] if len(rij) > 3 else ("meel" in naam.lower() or "bloem" in naam.lower())
        RecipeIngredient.objects.create(
            recipe=recept,
            ingredient=_ing(tenant, naam),
            percentage=D(pct) if pct is not None else None,
            amount_grams=D(gram) if gram is not None else None,
            input_mode="pct" if pct is not None and gram is None else "gram",
            is_flour=meel,
            display_order=volgorde,
        )


def koppel(
    ouder: Recipe,
    kind: Recipe,
    rol: str = "voorbereiding",
    pct: str | None = None,
    gram: str | None = None,
    hoofd: bool = False,
    volgorde: int = 50,
) -> None:
    RecipeComposition.objects.create(
        parent_recipe=ouder,
        child_recipe=kind,
        role=rol,
        percentage=D(pct) if pct is not None else None,
        amount_grams=D(gram) if gram is not None else None,
        is_main_dough_ingredient=hoofd,
        display_order=volgorde,
    )


def bouw_vormen(t: Any) -> dict[str, Recipe]:  # noqa: PLR0915
    v: dict[str, Recipe] = {}

    def recept(naam: str, **velden: Any) -> Recipe:
        basis: dict[str, Any] = {
            "final_weight": D("800"),
            "default_quantity": 12,
            "production_loss": D("10"),
            "bake_loss": D("5"),
            "input_mode": "pct",
        }
        return Recipe.objects.create(tenant=t, name=naam, **{**basis, **velden})

    def kind(naam: str, rijen: list[tuple[Any, ...]], **velden: Any) -> Recipe:
        r = Recipe.objects.create(
            tenant=t, name=naam, input_mode=velden.pop("input_mode", "pct"), **velden
        )
        regels(r, t, rijen)
        return r

    deeg = [("Tarwebloem", "100", None), ("Water", "65", None), ("Zout", "2", None)]
    deeg_g = [("Tarwebloem", "100", "500"), ("Water", "65", "325"), ("Zout", "2", "10")]

    # --- enkelvoudig
    r = recept("V01 procenten")
    regels(r, t, deeg)
    v["01_pct"] = r
    r = recept("V02 grammen", input_mode="gram")
    regels(r, t, deeg_g)
    v["02_gram_met_pct"] = r
    r = recept("V03 alleen grammen met meel", input_mode="gram")
    regels(r, t, [("Tarwebloem", None, "500"), ("Water", None, "325"), ("Zout", None, "10")])
    v["03_gram_zonder_pct"] = r
    r = recept("V04 zonder bloem", input_mode="gram", final_weight=D("250"))
    regels(r, t, [("Rozijnen", None, "585", False), ("Water", None, "1000", False)])
    v["04_zonder_bloem"] = r
    r = recept("V05 dubbel ingredient pct")
    regels(
        r,
        t,
        [
            ("Tarwebloem", "100", None),
            ("Water", "50", None),
            ("Zout", "2", None),
            ("Water", "20", None),
        ],
    )
    v["05_dubbel_pct"] = r
    r = recept("V06 dubbel ingredient gram", input_mode="gram")
    regels(
        r,
        t,
        [
            ("Tarwebloem", "100", "500"),
            ("Water", "50", "250"),
            ("Zout", "2", "10"),
            ("Water", "20", "100"),
        ],
    )
    v["06_dubbel_gram"] = r

    # --- voordeeg / desem
    vd = kind("K voordeeg pct", [("Tarwebloem", "100", None), ("Water", "100", None)])
    vd_g = kind(
        "K desem gram", [("Roggemeel", None, "100"), ("Water", None, "100")], input_mode="gram"
    )
    vd_pg = kind(
        "K desem pct+gram", [("Roggemeel", "100", "200"), ("Water", "80", "160")], input_mode="gram"
    )
    for hoofd in (True, False):
        s = "hoofd" if hoofd else "los"
        r = recept(f"V10 voordeeg pct {s}")
        regels(r, t, deeg)
        koppel(r, vd, pct="36", hoofd=hoofd)
        v[f"10_voordeeg_pct_{s}"] = r
        r = recept(f"V11 voordeeg gram {s}", input_mode="gram")
        regels(r, t, deeg_g)
        koppel(r, vd, gram="180", hoofd=hoofd)
        v[f"11_voordeeg_gram_{s}"] = r
        r = recept(f"V12 desem in grammen pct-koppel {s}")
        regels(r, t, deeg)
        koppel(r, vd_g, pct="20", hoofd=hoofd)
        v[f"12_desem_gram_pctkoppel_{s}"] = r
        r = recept(f"V13 koppeling zonder hoeveelheid {s}")
        regels(r, t, deeg)
        koppel(r, vd_g, hoofd=hoofd)
        v[f"13_koppel_leeg_{s}"] = r
        r = recept(f"V14 desem pct+gram, pct-koppel {s}")
        regels(r, t, deeg)
        koppel(r, vd_pg, pct="25", hoofd=hoofd)
        v[f"14_desem_pctgram_{s}"] = r
    r = recept("V15 twee voordegen pct+gram", input_mode="gram")
    regels(r, t, deeg_g)
    koppel(r, vd, pct="30", hoofd=True, volgorde=1)
    koppel(r, vd_g, gram="100", volgorde=2)
    v["15_twee_koppels_gemengd"] = r
    # genest: voordeeg met eigen desem
    vd_nest = kind("K voordeeg met desem", [("Tarwebloem", "100", None), ("Water", "60", None)])
    koppel(vd_nest, vd_g, pct="10")
    r = recept("V16 genest")
    regels(r, t, deeg)
    koppel(r, vd_nest, pct="30", hoofd=True)
    v["16_genest"] = r

    # --- eigen ingredient zonder bloem naast vaste koppels (Liberte) en zakje
    hd = kind("K hoofddeeg", deeg_g, input_mode="gram")
    r = recept(
        "V20 eigen zonder bloem + vaste koppels",
        input_mode="gram",
        final_weight=D("931"),
        default_quantity=1,
    )
    regels(r, t, [("Zaden", None, "30", False)])
    koppel(r, vd_g, gram="100", volgorde=1)
    koppel(r, hd, gram="800", volgorde=2)
    v["20_liberte"] = r
    r = recept(
        "V21 eigen zonder bloem met pct + vaste koppels",
        input_mode="gram",
        final_weight=D("931"),
        default_quantity=1,
    )
    regels(r, t, [("Zaden", "4", "30", False)])
    koppel(r, vd_g, gram="100", volgorde=1)
    koppel(r, hd, gram="800", volgorde=2)
    v["21_liberte_met_pct"] = r
    r = recept(
        "V22 zakje alleen koppels", input_mode="gram", final_weight=D("397"), default_quantity=1
    )
    k1 = kind("K koek1", [("Boter", None, "1000", False)], input_mode="gram")
    k2 = kind("K koek2", [("Suiker", None, "1000", False)], input_mode="gram")
    koppel(r, k1, gram="196", volgorde=1)
    koppel(r, k2, gram="201", volgorde=2)
    v["22_zakje"] = r
    r = recept(
        "V23 eigen zonder bloem + %-koppel",
        input_mode="gram",
        final_weight=D("931"),
        default_quantity=1,
    )
    regels(r, t, [("Zaden", None, "30", False)])
    koppel(r, vd, pct="36", volgorde=1)
    koppel(r, hd, gram="800", volgorde=2)
    v["23_eigen_plus_pctkoppel"] = r
    r = recept(
        "V24 eigen zonder bloem + lege koppel",
        input_mode="gram",
        final_weight=D("931"),
        default_quantity=1,
    )
    regels(r, t, [("Zaden", None, "30", False)])
    koppel(r, vd_g, volgorde=1)
    koppel(r, hd, gram="800", volgorde=2)
    v["24_eigen_plus_legekoppel"] = r

    # --- basisdeeg-varianten
    bd = recept("K basisdeeg")
    regels(bd, t, [("Tarwebloem", "100", None), ("Water", "62", None), ("Zout", "2", None)])
    bd_vd = recept("K basisdeeg met voordeeg")
    regels(bd_vd, t, deeg)
    koppel(bd_vd, vd, pct="30", hoofd=True)
    bd_g = recept("K basisdeeg gram", input_mode="gram")
    regels(bd_g, t, deeg_g)
    soaker = kind(
        "K soaker", [("Zaden", None, "100", False), ("Water", None, "100")], input_mode="gram"
    )

    def variant(
        sleutel: str, naam: str, basis: Recipe, eigen: list[tuple[Any, ...]], **velden: Any
    ) -> Recipe:
        r = recept(naam, final_weight=velden.pop("final_weight", D("600")), **velden)
        koppel(r, basis, rol="basisdeeg", volgorde=0)
        if eigen:
            regels(r, t, eigen)
        v[sleutel] = r
        return r

    variant("30_variant_kaal", "V30 variant zonder eigen regels", bd, [])
    variant("31_variant_pct", "V31 variant eigen pct", bd, [("Rozijnen", "25", None, False)])
    variant(
        "32_variant_pctgram", "V32 variant eigen pct+gram", bd, [("Rozijnen", "25", "125", False)]
    )
    variant(
        "33_variant_gram",
        "V33 variant eigen gram",
        bd,
        [("Rozijnen", None, "125", False)],
        input_mode="gram",
    )
    variant(
        "34_variant_pct_en_gram",
        "V34 variant pct-regel en gramregel",
        bd,
        [("Rozijnen", "25", None, False), ("Zaden", None, "40", False)],
    )
    r = variant("35_variant_soaker_gram", "V35 variant soaker vast gewicht", bd, [])
    koppel(r, soaker, gram="60", volgorde=1)
    r = variant("36_variant_soaker_pct", "V36 variant soaker pct", bd, [])
    koppel(r, soaker, pct="15", volgorde=1)
    r = variant(
        "37_variant_eigen_en_soaker_gram",
        "V37 variant eigen + soaker gram",
        bd,
        [("Rozijnen", "25", None, False)],
    )
    koppel(r, soaker, gram="60", volgorde=1)
    variant(
        "38_variant_eigen_meel_gram",
        "V38 variant eigen meel gram",
        bd,
        [("Roggemeel", "10", "50", True)],
        input_mode="gram",
    )
    variant(
        "39_variant_basis_met_voordeeg",
        "V39 variant op basisdeeg met voordeeg",
        bd_vd,
        [("Rozijnen", "25", None, False)],
    )
    variant(
        "40_variant_basis_gram",
        "V40 variant op gram-basisdeeg",
        bd_g,
        [("Rozijnen", "25", None, False)],
    )
    # --- batch
    # batch-invoer: de getypte grammen zijn de batch (835 g x 0,95 x 0,90 / 10 stuks = 71,39)
    r = recept(
        "V53 batch-invoer",
        input_mode="gram",
        batch_invoer=True,
        default_quantity=10,
        final_weight=(D("835") * D("0.95") * D("0.90") / 10).quantize(D("0.01")),
    )
    regels(r, t, deeg_g)
    v["53_batch_invoer"] = r
    r = recept(
        "V54 batch-invoer met koppel",
        input_mode="gram",
        batch_invoer=True,
        default_quantity=10,
        final_weight=(D("935") * D("0.95") * D("0.90") / 10).quantize(D("0.01")),
    )
    regels(r, t, deeg_g)
    koppel(r, vd_g, gram="100")
    v["54_batch_invoer_koppel"] = r
    r = recept("V55 zonder stuksgewicht (voordeeg)", final_weight=None, default_quantity=1)
    regels(r, t, [("Tarwebloem", "100", None), ("Water", "100", None)])
    v["55_zonder_stuksgewicht"] = r
    return v


def _d(waarde: str | None) -> Decimal | None:
    return D(waarde) if waarde is not None else None


def lees_internet() -> list[dict[str, Any]]:
    """De internetrecepten als gegevens (één regel per recept in het bestand)."""
    data: list[dict[str, Any]] = json.loads(INTERNET.read_text())
    return data


def bouw_internet(tenant: Any) -> dict[str, Recipe]:
    """Zet de internetrecepten in de database; subrecepten eerst, dan de koppels."""
    return bouw_uit_gegevens(tenant, lees_internet())


def bouw_uit_gegevens(tenant: Any, data: list[dict[str, Any]]) -> dict[str, Recipe]:
    """Zet recepten in de vorm van internet.json in de database (ook een export van
    ``recept_export``); eerst alle recepten, dan de koppels."""
    recepten: dict[str, Recipe] = {}
    for rec in data:
        v = rec["velden"]
        recept = Recipe.objects.create(
            tenant=tenant,
            name=rec["naam"],
            final_weight=_d(v.get("final_weight")),  # internet.json; een export: batch_g (R16g)
            batch_g=_d(v.get("batch_g")),
            default_quantity=v["default_quantity"],
            batch_invoer=v["batch_invoer"],
            input_mode=v["input_mode"],
            production_loss=_d(v["production_loss"]),
            bake_loss=_d(v["bake_loss"]),
        )
        for volgorde, r in enumerate(rec["regels"]):
            ingredient = Ingredient.objects.get_or_create(
                tenant=tenant, name=r["ingredient"], defaults={"category": r["categorie"]}
            )[0]
            RecipeIngredient.objects.create(
                recipe=recept,
                ingredient=ingredient,
                percentage=_d(r["pct"]),
                amount_grams=_d(r["gram"]),
                input_mode=r["input_mode"],
                is_flour=r["is_flour"],
                display_order=volgorde,
            )
        recepten[rec["naam"]] = recept
    for rec in data:
        for volgorde, k in enumerate(rec["koppels"]):
            RecipeComposition.objects.create(
                parent_recipe=recepten[rec["naam"]],
                child_recipe=recepten[k["kind"]],
                role=k["rol"],
                percentage=_d(k["pct"]),
                amount_grams=_d(k["gram"]),
                is_main_dough_ingredient=k["hoofd"],
                display_order=volgorde,
            )
    return recepten
