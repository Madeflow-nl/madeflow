"""De structuurkaart draagt de class waar de smalle-schermregel aan hangt (koude blik 8 dec 2026,
punt 2).

``_recipe_detail.css`` zet onder 900 px ``.card.rd-structuurkaart`` op ``overflow-y: visible``, zodat
de subrecept-kiezer en de ingrediëntenlijst niet onderaan de kaart worden afgeknipt. Na een revert
was de kaart weer een kale ``card`` en greep de regel nergens meer.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.urls import reverse

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe

CSS = Path(settings.BASE_DIR) / "static" / "css" / "backoffice" / "_recipe_detail.css"


class StructuurkaartTests(MadeFlowTestCase):
    def test_structuurkaart_rendert_de_class_van_de_smalle_schermregel(self) -> None:
        recept = Recipe.objects.create(tenant=self.tenant, name="Kaartbrood")
        antwoord = self.client.get(reverse("recipes:recipe_detail", args=[recept.pk]))
        self.assertEqual(antwoord.status_code, 200)
        self.assertContains(antwoord, 'class="card rd-structuurkaart"', count=1)
        self.assertIn(".card.rd-structuurkaart", CSS.read_text(encoding="utf-8"))
