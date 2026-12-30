"""Bewijspagina recepten: per recept wat in de database staat naast wat scherm en server tonen.

Plan PLAN_RECEPT_AANNAMES_WEG (6 dec 2026), deel C. Per recept en per eigen regel het getypte
getal (gram bij invoer in gram, anders het percentage) naast het getal op het rekenblad (dat is
wat het scherm toont, COMMIT_15); per koppel het gewicht in het hoofdrecept naast het gewicht van
het subrecept op het rekenblad (regel 5); en de heen-en-terugronde (``heen_en_terug.ronde``).
Groen = elk getal gelijk. Doel: 0 rood. Opnieuw te maken met ``manage.py recept_bewijs``.
"""

from __future__ import annotations

import html
from datetime import datetime
from decimal import Decimal
from typing import Any

from recipes.models import Recipe, RecipeComposition


def _koppels(recipe: Recipe, blad: dict[str, Any]) -> list[dict[str, Any]]:
    uit: list[dict[str, Any]] = []
    for k in RecipeComposition.objects.filter(parent_recipe=recipe).select_related("child_recipe"):
        if k.amount_grams is None:
            continue
        # Wat het scherm op de koppelregel zet (rekenblad.js): het koppelgewicht van het rekenblad.
        totaal = blad.get("koppels", {}).get(str(k.child_recipe_id))
        uit.append(
            {
                "naam": k.child_recipe.name,
                "soort": "koppel g",
                "getypt": float(k.amount_grams),
                "getoond": totaal,
                "gelijk": totaal is not None and Decimal(str(totaal)) == k.amount_grams,
            }
        )
    return uit


def bewijs(tenant: Any, *, ronde_aan: bool = True, actor: Any = None) -> dict[str, Any]:
    """Meet elk actief recept van *tenant*; met *ronde_aan* ook de heen-en-terugronde
    (schrijft in een teruggedraaide transactie: alleen op test)."""
    from recipes.services.heen_en_terug import getoond_is_getypt, ronde
    from recipes.services.rekenblad import rekenblad

    recepten: list[dict[str, Any]] = []
    for recipe in Recipe.objects.filter(tenant=tenant, is_active=True).order_by("name", "pk"):
        try:
            blad = rekenblad(recipe)
        except (ValueError, ArithmeticError) as exc:
            recepten.append({"id": recipe.pk, "naam": recipe.name, "fout": str(exc), "rijen": []})
            continue
        rijen = getoond_is_getypt(recipe, blad) + _koppels(recipe, blad)
        fouten = ronde(recipe, actor) if ronde_aan else []
        recepten.append(
            {
                "id": recipe.pk,
                "naam": recipe.name,
                "vorm": (
                    "batch"
                    if recipe.batch_invoer
                    else ("stuk" if blad["heeft_gewicht"] else "zonder stuks")
                ),
                "batch": blad["batch"],
                "heeft_gewicht": blad["heeft_gewicht"],
                "rijen": rijen,
                "ronde": fouten,
                "groen": all(r["gelijk"] for r in rijen) and not fouten,
            }
        )
    return {
        "tenant": tenant.slug,
        "gemaakt": datetime.now().strftime("%d-%m-%Y %H:%M"),
        "ronde": ronde_aan,
        "recepten": recepten,
        "rood": sum(1 for r in recepten if not r.get("groen")),
    }


def _getal(waarde: Any) -> str:
    if waarde is None:
        return "-"
    return f"{waarde:,.2f}".replace(",", " ").replace(".", ",").rstrip("0").rstrip(",")


def bewijs_html(data: dict[str, Any]) -> str:
    """De bewijspagina als los HTML-bestand (geen externe bestanden)."""
    e = html.escape
    blokken: list[str] = []
    for r in data["recepten"]:
        status = "groen" if r.get("groen") else "rood"
        if "fout" in r:
            kop = f"niet door te rekenen: {e(r['fout'])}"
        else:
            batch = f"{_getal(r['batch'])} g" if r["heeft_gewicht"] else "geen gewicht"
            kop = f"{e(r['vorm'])} · batch {batch}"
        rijen = "".join(
            f"<tr class='{'ok' if x['gelijk'] else 'mis'}'><td>{e(x['naam'])}</td><td>{e(x['soort'])}</td>"
            f"<td>{_getal(x['getypt'])}</td><td>{_getal(x['getoond'])}</td>"
            f"<td>{'gelijk' if x['gelijk'] else 'ANDERS'}</td></tr>"
            for x in r["rijen"]
        )
        ronde = "".join(f"<li>{e(f)}</li>" for f in r.get("ronde", []))
        blokken.append(
            f"<section class='{status}'><h2><span class='stip'></span>{e(r['naam'])} "
            f"<small>{'#' + str(r['id']) + ' · ' if r.get('id') else ''}{kop}</small></h2>"
            f"<table><thead><tr><th>Regel</th><th>Soort</th><th>Database (getypt)</th>"
            f"<th>Scherm en server</th><th></th></tr></thead><tbody>{rijen}</tbody></table>"
            + (f"<ul class='ronde'>{ronde}</ul>" if ronde else "")
            + "</section>"
        )
    totaal = len(data["recepten"])
    ronde_tekst = (
        "met heen-en-terugronde (openen, opslaan, proef, heropenen; teruggedraaid)"
        if data["ronde"]
        else "zonder heen-en-terugronde"
    )
    return f"""<!doctype html>
<html lang="nl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Bewijs recepten {e(data['tenant'])}</title>
<style>
:root {{ --bg:#fbfaf7; --fg:#1f1d1a; --zacht:#6b665e; --rand:#e4e0d8; --groen:#2f7d4a; --rood:#b3261e; --rij:#f3f0ea; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#171614; --fg:#ece8e1; --zacht:#a39d93; --rand:#34312c; --groen:#5cbf7e; --rood:#f2867d; --rij:#211f1c; }} }}
body {{ background:var(--bg); color:var(--fg); font:15px/1.45 system-ui,sans-serif; margin:0 auto; max-width:960px; padding:24px 16px; }}
h1 {{ font-size:22px; margin:0 0 4px; }} .sub {{ color:var(--zacht); margin:0 0 20px; }}
.som {{ font-size:18px; margin:0 0 24px; }} .som b.rood {{ color:var(--rood); }} .som b.groen {{ color:var(--groen); }}
section {{ border:1px solid var(--rand); border-radius:8px; padding:12px 14px; margin:0 0 12px; overflow-x:auto; }}
h2 {{ font-size:16px; margin:0 0 8px; display:flex; gap:8px; align-items:baseline; flex-wrap:wrap; }}
h2 small {{ color:var(--zacht); font-weight:400; }}
.stip {{ width:10px; height:10px; border-radius:50%; display:inline-block; flex:none; }}
.groen .stip {{ background:var(--groen); }} .rood .stip {{ background:var(--rood); }} .rood {{ border-color:var(--rood); }}
table {{ border-collapse:collapse; width:100%; font-variant-numeric:tabular-nums; }}
th, td {{ text-align:left; padding:3px 8px; border-bottom:1px solid var(--rand); white-space:nowrap; }}
th {{ color:var(--zacht); font-weight:500; font-size:13px; }}
td:nth-child(3), td:nth-child(4) {{ text-align:right; }}
tr.mis td {{ color:var(--rood); font-weight:600; }}
.ronde {{ color:var(--rood); margin:8px 0 0; }}
</style></head><body>
<h1>Bewijs recepten: {e(data['tenant'])}</h1>
<p class="sub">Gemaakt {e(data['gemaakt'])}, {ronde_tekst}. Per regel het getypte getal uit de database naast wat scherm en server tonen.</p>
<p class="som"><b class="{'rood' if data['rood'] else 'groen'}">{data['rood']} rood</b> van {totaal} recepten.</p>
{''.join(blokken)}
</body></html>
"""
