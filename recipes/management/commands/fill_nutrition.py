"""Vul lege voedingswaarden van bestaande ingredienten uit de NEVO-tabel.

Usage:
    python manage.py fill_nutrition --tenant mijn-bakkerij --dry-run
    python manage.py fill_nutrition --tenant mijn-bakkerij
    python manage.py fill_nutrition --tenant mijn-bakkerij --ververs-nevo --dry-run

Met --ververs-nevo krijgen ook ingredienten die nog exact de oude standaardtabel dragen de
waarden van NEVO-online 2025/9.0 (``recipes/services/nevo_verversing.py``). Wat de bakker zelf
heeft ingevuld, blijft staan.

Bewust per tenant: schrijven gebeurt per bakkerij, met akkoord. Er is geen "alle tenants"-modus.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction

from core.models import Tenant
from core.services.activity_log import log_activity
from products.models import Product
from recipes.models import Ingredient, Recipe
from recipes.nutrition_data import NUTRITION_FIELDS, suggest_nutrition_for_name
from recipes.services.ingredient_crud import update_ingredient
from recipes.services.nevo_verversing import nevo_vervanging
from recipes.services.sync_products import sync_recipe_to_products


def _is_helemaal_leeg(ingredient: Ingredient) -> bool:
    """True als alle 7 voedingsvelden leeg zijn.

    Waarheids-contract: deels gevuld betekent dat de bakker zelf iets heeft ingevuld; dat is
    leidend en wordt nooit overschreven.
    """
    return all(getattr(ingredient, field) is None for field in NUTRITION_FIELDS)


class Command(BaseCommand):
    help = "Vul lege voedingswaarden van ingredienten uit de NEVO-tabel en sync de producten."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--tenant",
            type=str,
            required=True,
            help="Tenant-slug waarvan de ingredienten gevuld worden (verplicht).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Toon wat er zou gebeuren en schrijf niets.",
        )
        parser.add_argument(
            "--ververs-nevo",
            action="store_true",
            help="Vervang ook waarden die nog exact de oude standaardtabel zijn door NEVO 2025/9.0.",
        )

    def handle(self, *args: object, **options: object) -> None:
        tenant_slug: str = str(options["tenant"])
        dry_run: bool = bool(options["dry_run"])
        self._ververs = bool(options.get("ververs_nevo"))
        self._ververst = 0

        try:
            tenant = Tenant.objects.get(slug=tenant_slug)
        except Tenant.DoesNotExist as err:
            raise CommandError(f"Tenant '{tenant_slug}' bestaat niet.") from err

        with transaction.atomic():
            gevuld, geen_match, overgeslagen = self._vul_ingredienten(tenant)
            gesynct = self._sync_producten(tenant)
            if dry_run:
                transaction.set_rollback(True)
            else:
                log_activity(
                    tenant=tenant,
                    actor=None,
                    action="nutrition_filled",
                    target_type="ingredient",
                    target_label=f"{gevuld} ingredient(en) gevuld uit NEVO",
                    changes={
                        "gevuld": gevuld,
                        "geen_match": geen_match,
                        "overgeslagen": overgeslagen,
                        "producten_gesynct": gesynct,
                        "ververst_naar_nevo_2025": self._ververst,
                    },
                )

        self._schrijf_samenvatting(gevuld, geen_match, overgeslagen, gesynct, dry_run=dry_run)

    def _vul_ingredienten(self, tenant: Tenant) -> tuple[int, int, int]:
        """Vul elk actief ingredient waarvan alle 7 velden leeg zijn; rapporteer per regel.

        Retourneert (gevuld, geen_match, overgeslagen).
        """
        gevuld = geen_match = overgeslagen = 0
        ingredienten = Ingredient.objects.filter(tenant=tenant, is_active=True).order_by("name")

        for ingredient in ingredienten:
            if "(oud)" in ingredient.name.lower():
                continue
            if not _is_helemaal_leeg(ingredient):
                if self._ververs and self._heeft_alle_velden(ingredient):
                    self._ververs_naar_nevo(ingredient, tenant)
                    continue
                if not self._heeft_alle_velden(ingredient):
                    overgeslagen += 1
                    self.stdout.write(f"OVERGESLAGEN (deels gevuld) {ingredient.name}")
                continue

            waarden = suggest_nutrition_for_name(ingredient.name)
            if waarden is None:
                geen_match += 1
                self.stdout.write(f"GEEN MATCH {ingredient.name}")
                continue

            update_ingredient(ingredient, tenant, nutrition=dict(waarden), user=None)
            gevuld += 1
            self.stdout.write(f"GEVULD {ingredient.name}")

        return gevuld, geen_match, overgeslagen

    def _ververs_naar_nevo(self, ingredient: Ingredient, tenant: Tenant) -> None:
        """Vervang de oude standaardwaarden door NEVO 2025/9.0; eigen invoer blijft staan."""
        huidig = {veld: getattr(ingredient, veld) for veld in NUTRITION_FIELDS}
        nieuw = nevo_vervanging(ingredient.name, huidig)
        if nieuw is None:
            return
        update_ingredient(ingredient, tenant, nutrition=dict(nieuw), user=None)
        self._ververst += 1
        self.stdout.write(f"VERVERST NAAR NEVO 2025 {ingredient.name}")

    @staticmethod
    def _heeft_alle_velden(ingredient: Ingredient) -> bool:
        return all(getattr(ingredient, field) is not None for field in NUTRITION_FIELDS)

    def _sync_producten(self, tenant: Tenant) -> int:
        """Sync de recepten van deze tenant die aan een eerder gesynchroniseerd product hangen.

        Nodig omdat de sync-veroudering naar ``recipe.updated_at`` kijkt, niet naar
        ingredient-wijzigingen; zonder deze stap blijft ``energy_kj`` op het product leeg.

        Alleen producten met een ``recipe_synced_at``: die hebben de sync eerder geaccepteerd.
        Een product dat de bakker bewust handmatig houdt, blijft ongemoeid, want de sync
        overschrijft ook ``ingredients_text`` en ``allergens``. Elk geraakt product komt in de
        rapportage, zodat de dry-run laat zien wat er verandert.

        Retourneert het aantal geraakte producten.
        """
        recept_ids = (
            Product.objects.filter(
                tenant=tenant, recipe__isnull=False, recipe_synced_at__isnull=False
            )
            .values_list("recipe_id", flat=True)
            .distinct()
        )
        geraakt = 0
        for recept in Recipe.objects.filter(tenant=tenant, pk__in=list(recept_ids)).order_by(
            "name"
        ):
            resultaat = sync_recipe_to_products(recept, only_synced=True)
            for productnaam in resultaat.product_names:
                self.stdout.write(f"GESYNCT {productnaam} (recept {recept.name})")
            geraakt += resultaat.synced_count
        return geraakt

    def _schrijf_samenvatting(
        self,
        gevuld: int,
        geen_match: int,
        overgeslagen: int,
        gesynct: int,
        *,
        dry_run: bool,
    ) -> None:
        prefix = "DRY-RUN, niets opgeslagen. " if dry_run else ""
        self.stdout.write(
            self.style.SUCCESS(
                f"{prefix}{gevuld} gevuld, {geen_match} zonder match, "
                f"{overgeslagen} overgeslagen (deels gevuld), {self._ververst} ververst naar "
                f"NEVO 2025, {gesynct} product(en) gesynct."
            )
        )
