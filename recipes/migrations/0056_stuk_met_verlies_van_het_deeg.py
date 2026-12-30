"""Het stuksgewicht van het recept opnieuw met verlies als percentage van het deeg.

Besluit productowner 10 dec 2026 ("2a"): verliesfactor = 1 / ((1 - productieverlies) x (1 - bakverlies)),
was (1 + productieverlies) x (1 + bakverlies). Alleen ``final_weight`` verandert: de batch
(``batch_g``), de regels en de productgewichten blijven staan. Het stuk gaat naar rato van de twee
factoren, zoals ``pas_toe`` G6 bij een nieuw verlies (een recept dat klopt komt zo precies op
batch / aantal / nieuwe factor). De formules staan hier bevroren, niet uit de live code.

Een verlies van 100 % of meer (dan blijft er niets over) laat het stuk staan en wordt geteld; zo'n
recept rekent na deze release niet meer tot het verlies is aangepast. Terug: de omgekeerde verhouding.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.db import migrations

_D1 = Decimal("1")
_D100 = Decimal("100")
_Q01 = Decimal("0.01")


def _oud(p, b):
    return (_D1 + p / _D100) * (_D1 + b / _D100)


def _nieuw(p, b):
    return _D1 / ((_D1 - p / _D100) * (_D1 - b / _D100))


def _herreken(apps, van, naar):
    Recipe = apps.get_model("recipes", "Recipe")
    Tenant = apps.get_model("core", "Tenant")
    standaard = {
        t["pk"]: (t["default_production_loss"], t["default_bake_loss"])
        for t in Tenant.objects.values("pk", "default_production_loss", "default_bake_loss")
    }
    overgeslagen = 0
    for r in Recipe.objects.filter(final_weight__isnull=False, final_weight__gt=0).values(
        "pk", "tenant_id", "final_weight", "production_loss", "bake_loss"
    ):
        p_std, b_std = standaard.get(r["tenant_id"], (Decimal("0"), Decimal("0")))
        p = Decimal(r["production_loss"] if r["production_loss"] is not None else p_std)
        b = Decimal(r["bake_loss"] if r["bake_loss"] is not None else b_std)
        if p >= _D100 or b >= _D100 or p <= -_D100 or b <= -_D100:
            overgeslagen += 1
            continue
        stuk = (r["final_weight"] * van(p, b) / naar(p, b)).quantize(_Q01, rounding=ROUND_HALF_UP)
        if stuk > 0 and stuk != r["final_weight"]:
            Recipe.objects.filter(pk=r["pk"]).update(final_weight=stuk)
    if overgeslagen:
        print(f"  0056: {overgeslagen} recept(en) met een verlies van 100 % of meer overgeslagen")


def vooruit(apps, schema_editor):
    _herreken(apps, _oud, _nieuw)


def terug(apps, schema_editor):
    _herreken(apps, _nieuw, _oud)


class Migration(migrations.Migration):
    dependencies = [
        ("recipes", "0055_eenheden_per_proef"),
        ("core", "0019_remove_tenant_default_extra_margin_and_more"),
    ]

    operations = [migrations.RunPython(vooruit, terug)]
