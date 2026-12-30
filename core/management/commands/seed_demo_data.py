"""Management command to seed demo data for development/testing."""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.models import ProtectedError
from django.utils import timezone

from accounts.models import CustomerAccount
from alerts.models import Alert
from branding.models import BrandKit, ShowcaseCard
from core.models import Tenant
from core.services.demo_identity import DemoIdentityError, get_demo_user
from customers.models import Address, Customer
from orders.models import Invoice, InvoiceCounter, Order, OrderLine, OrderStatusLog, PickupLocation
from production.models import ProductionBatch, StockProduction
from products.models import (
    PriceCategory,
    Product,
    ProductCategory,
    ProductOption,
    ProductPrice,
    ProductRating,
    VatCategory,
)
from recipes.constants import (
    SEED_INGREDIENTS,
    IngredientCategory,
    InputMode,
    seed_recipe_categories,
)
from recipes.models import (
    Ingredient,
    Recipe,
    RecipeCategory,
    RecipeComposition,
    RecipeIngredient,
)
from recipes.services.calc.pas_toe.herstel import zet_rijen_als_vorm
from recipes.services.calc.schrijf import GewensteRegel, GewenstKoppel

if TYPE_CHECKING:
    from django.core.management.base import CommandParser

from ._seed_demo_images import synthetic_image

# ── Paths ─────────────────────────────────────────────────────────
SEED_IMAGES_DIR = Path(__file__).resolve().parent.parent.parent.parent / "fixtures" / "seed_images"

# ── SKU prefixes (current + legacy for cleanup) ──────────────────
_SKU_PREFIX: dict[str, str] = {
    "brood": "BRD",
    "gebak-en-taart": "GBK",
    "zoet-en-koek": "ZOE",
    "broodjes-en-viennoiserie": "VIE",
    "seizoen-en-specials": "SEI",
}
_LEGACY_SKU_PREFIXES = [
    "KOK-",
    "TRT-",
    "CRO-",
    "GLU-",
    "ONT-",
    "LUN-",
    "SNK-",
    "BRJ-",
    "SPC-",
    "CAD-",
    "SHIP-",
]
_ALL_SKU_PREFIXES = [f"{p}-" for p in _SKU_PREFIX.values()] + _LEGACY_SKU_PREFIXES

# Legacy category slugs (for --clear cleanup of old seed data)
_LEGACY_CATEGORY_SLUGS = [
    "gebak",
    "koek",
    "taart",
    "croissants",
    "seizoen",
    "glutenvrij",
    "ontbijt",
    "lunch",
    "snacks",
    "broodjes",
    "specials",
    "cadeau",
    "speciaal",
]

# Expliciet gekozen demoprofielen, onafhankelijk van tenant-ID.
# Default profile used for all demo tenants unless overridden.
_DEFAULT_PROFILE = {
    "name": "Bakkerij De Volle Halm",
    "order_prefix": "VHA",
    "app_title": "De Volle Halm",
    "tagline": "Ambachtelijk brood, eerlijk gebakken",
    "hero_title": "Welkom bij De Volle Halm",
    "about_heading": "Wij bakken brood zoals het hoort",
    "about_text": (
        "Al drie generaties bakken wij met liefde en geduld. "
        "Ons desem rijst 24 uur, onze ingrediënten komen van lokale boeren, "
        "en elke ochtend om vier uur gaat de oven aan. "
        "Dat proef je."
    ),
    "about_photo_caption": "Sinds 1987",
    "color_accent": "#B45309",
    "font_preset": "modern",
    "packbon_footer": "Bedankt voor uw bestelling bij De Volle Halm!",
    "logo_fixture": None,  # None = generate via Pillow
}

# De standaard blijft compatibel; afwijkingen vereisen een benoemde keuze.
_PROFILES: dict[str, dict[str, Any]] = {
    "standaard": {},
    "krakeling": {
        "name": "Bakkerij De Krakeling",
        "order_prefix": "KRA",
        "app_title": "De Krakeling",
        "tagline": "Ambachtelijke bakkerij sinds 1924",
        "hero_title": "Welkom bij De Krakeling",
        "about_heading": "Ambachtelijk bakken sinds 1924",
        "about_text": (
            "Al honderd jaar bakken wij met passie en vakmanschap. "
            "Onze recepten gaan van generatie op generatie, "
            "en elke krakeling wordt met de hand gedraaid."
        ),
        "about_photo_caption": "Sinds 1924",
        "color_accent": "#8B5E3C",
        "font_preset": "modern",
        "packbon_footer": "Bedankt voor uw bestelling bij De Krakeling!",
        "logo_fixture": "logo-krakeling.png",
    },
}

# ── Category definitions ──────────────────────────────────────────
_CATEGORIES: list[dict[str, Any]] = [
    {"name": "Brood", "slug": "brood", "display_order": 1},
    {"name": "Gebak en taart", "slug": "gebak-en-taart", "display_order": 2},
    {"name": "Zoet en koek", "slug": "zoet-en-koek", "display_order": 3},
    {"name": "Broodjes en viennoiserie", "slug": "broodjes-en-viennoiserie", "display_order": 4},
    {"name": "Seizoen en specials", "slug": "seizoen-en-specials", "display_order": 5},
]

# ── Product definitions ───────────────────────────────────────────
# Per category slug: list of {name, slug, price, weight}.
# "slug" is used for seed-image lookup (fixtures/seed_images/{slug}.jpg).
_PRODUCTS: dict[str, list[dict[str, Any]]] = {
    "brood": [
        {
            "name": "Desembrood",
            "slug": "desembrood",
            "price": "5.50",
            "weight": 800,
            "description": "Ons paradepaardje. 24 uur gerezen op een roggedesem van 15 jaar oud. Krokante korst, open kruim.",
        },
        {
            "name": "Volkorenbrood",
            "slug": "volkorenbrood",
            "price": "4.75",
            "weight": 750,
            "description": "100% volkoren, licht van smaak. Met een vleugje honing voor een subtiele zoetheid.",
        },
        {
            "name": "Speltbrood",
            "slug": "speltbrood",
            "price": "5.95",
            "weight": 700,
            "description": "Voor wie tarwe liever vermijdt. Licht nootachtig, heerlijk bij kaas.",
        },
        {
            "name": "Baguette",
            "slug": "baguette",
            "price": "2.50",
            "weight": 350,
            "description": "Knapperig van buiten, luchtig van binnen. Elke ochtend vers uit de oven.",
        },
        {
            "name": "Focaccia rozemarijn",
            "slug": "focaccia-rozemarijn",
            "price": "4.50",
            "weight": 400,
            "description": "Italiaans plat brood met verse rozemarijn en goede olijfolie. Perfect bij de borrel.",
        },
        {
            "name": "Ciabatta",
            "slug": "ciabatta",
            "price": "3.25",
            "weight": 350,
            "description": "Open kruim, knapperige korst. Ideaal voor panini of bij de soep.",
        },
        {
            "name": "Roggebrood",
            "slug": "roggebrood",
            "price": "3.95",
            "weight": 600,
            "description": "Stevig en vol van smaak. Gebakken op een 3-daagse roggedesem.",
        },
        {
            "name": "Tijgerbrood",
            "slug": "tijgerbrood",
            "price": "3.75",
            "weight": 800,
            "description": "De klassieker met krokant rijstmeelkorstje. Favoriet bij jong en oud.",
        },
        {
            "name": "Olijvenbrood",
            "slug": "olijvenbrood",
            "price": "4.95",
            "weight": 500,
            "description": "Doorspekt met groene en zwarte olijven. Mediterraans genieten.",
        },
        {
            "name": "Waldkornbrood",
            "slug": "waldkornbrood",
            "price": "4.25",
            "weight": 750,
            "description": "Stevige boterham met zonnebloempitten en lijnzaad. Blijft lang vers.",
        },
        {
            "name": "Mais-zonnebloembrood",
            "slug": "mais-zonnebloembrood",
            "price": "4.50",
            "weight": 650,
            "description": "Licht zoet door de mais, krokant door de pitten. Verrassend lekker geroosterd.",
        },
        {
            "name": "Pain de campagne",
            "slug": "pain-de-campagne",
            "price": "4.75",
            "weight": 700,
            "description": "Frans boerenbrood op poolish. Mild van smaak met een rustieke korst.",
        },
    ],
    "gebak-en-taart": [
        {
            "name": "Appeltaart",
            "slug": "appeltaart",
            "price": "18.50",
            "weight": 1200,
            "description": "Huisgemaakt met Elstar appels, kaneel en rozijnen. De taart waar oma jaloers op zou zijn.",
        },
        {
            "name": "Kwarktaart",
            "slug": "kwarktaart",
            "price": "16.50",
            "weight": 1000,
            "description": "Romig, fris en niet te zoet. Op een bodem van krokant zanddeeg.",
        },
        {
            "name": "Vlaai kersen",
            "slug": "vlaai-kersen",
            "price": "14.50",
            "weight": 900,
            "description": "Limburgse klassieker met sappige kersen. Vers gebakken, elke dag.",
        },
        {
            "name": "Tompouce",
            "slug": "tompouce",
            "price": "2.95",
            "weight": 120,
            "description": "Krokant bladerdeeg, romige banketbakkersroom, roze fondant. De echte.",
        },
        {
            "name": "Slagroomtaart",
            "slug": "slagroomtaart",
            "price": "19.95",
            "weight": 1100,
            "description": "Luchtige biscuit met verse slagroom. Voor verjaardagen en gewoon-omdat-het-kan.",
        },
        {
            "name": "Eclair",
            "slug": "eclair",
            "price": "3.25",
            "weight": 100,
            "description": "Gevuld met room, gedoopt in chocolade. Frans vakmanschap.",
        },
        {
            "name": "Boerenjongenstaart",
            "slug": "boerenjongenstaart",
            "price": "15.50",
            "weight": 900,
            "description": "Stevig, met rozijnen op brandewijn. Een echte herfsttaart.",
        },
        {
            "name": "Citroentaart",
            "slug": "citroentaart",
            "price": "16.00",
            "weight": 800,
            "description": "Fris en romig op een brosse bodem. Zonnig, ook in de winter.",
        },
        {
            "name": "Aardbeientaart",
            "slug": "aardbeientaart",
            "price": "17.50",
            "weight": 950,
            "description": "Verse aardbeien op slagroom en biscuit. Alleen in het seizoen.",
        },
    ],
    "zoet-en-koek": [
        {
            "name": "Brownie",
            "slug": "brownie",
            "price": "3.50",
            "weight": 120,
            "description": "Intens chocolade, klef van binnen. Gebakken met echte boter en Callebaut.",
        },
        {
            "name": "Kaneelrol",
            "slug": "kaneelrol",
            "price": "3.25",
            "weight": 150,
            "description": "Warm, plakkerig en onweerstaanbaar. Het beste bij een kop koffie.",
        },
        {
            "name": "Scone natuur",
            "slug": "scone-natuur",
            "price": "2.75",
            "weight": 100,
            "description": "Brits klassiekertje. Lekker met clotted cream en jam, of gewoon puur.",
        },
        {
            "name": "Blueberry muffin",
            "slug": "blueberry-muffin",
            "price": "3.50",
            "weight": 130,
            "description": "Vol bosbessen, luchtig beslag. Elke ochtend vers.",
        },
        {
            "name": "Chocolate chip cookie",
            "slug": "chocolate-chip-cookie",
            "price": "2.50",
            "weight": 80,
            "description": "Knapperig aan de rand, zacht in het midden. Met stukken pure chocolade.",
        },
        {
            "name": "Havermoutkoek",
            "slug": "havermoutkoek",
            "price": "2.25",
            "weight": 75,
            "description": "Eerlijk koekje van havermout en stroop. De gezonde(re) keuze.",
        },
        {
            "name": "Frangipane",
            "slug": "frangipane",
            "price": "3.75",
            "weight": 130,
            "description": "Amandelgebakje op bladerdeeg. Klassiek Frans, tijdloos lekker.",
        },
        {
            "name": "Bananenbrood",
            "slug": "bananenbrood",
            "price": "4.50",
            "weight": 400,
            "description": "Smeuig, zoet van rijpe banaan. Zonder toegevoegde suiker.",
        },
        {
            "name": "Carrot cake",
            "slug": "carrot-cake",
            "price": "3.95",
            "weight": 150,
            "description": "Met verse wortelen, walnoten en roomkaas-topping. Guilty pleasure.",
        },
        {
            "name": "Boterkoek",
            "slug": "boterkoek",
            "price": "8.50",
            "weight": 350,
            "description": "Goudbruin, boterig en bros. Oma's recept, tot op de gram.",
        },
    ],
    "broodjes-en-viennoiserie": [
        {
            "name": "Roomboter croissant",
            "slug": "roomboter-croissant",
            "price": "2.50",
            "weight": 80,
            "description": "Handgemaakt met echte roomboter. 27 lagen, dat proef je.",
        },
        {
            "name": "Pain au chocolat",
            "slug": "pain-au-chocolat",
            "price": "2.95",
            "weight": 90,
            "description": "Krokant croissantdeeg met twee repen pure chocolade. Onmisbaar bij het ontbijt.",
        },
        {
            "name": "Pistolet wit",
            "slug": "pistolet-wit",
            "price": "0.95",
            "weight": 70,
            "description": "Klein, knapperig, veelzijdig. Het perfecte lunchbroodje.",
        },
        {
            "name": "Pistolet bruin",
            "slug": "pistolet-bruin",
            "price": "1.10",
            "weight": 75,
            "description": "Volkoren variant met meer bite. Gezond en lekker.",
        },
        {
            "name": "Kaiserbroodje",
            "slug": "kaiserbroodje",
            "price": "1.25",
            "weight": 80,
            "description": "Knapperig broodje met de herkenbare ster. Ideaal bij de soep.",
        },
        {
            "name": "Rozijnenbol",
            "slug": "rozijnenbol",
            "price": "1.75",
            "weight": 100,
            "description": "Zoet broodje met sappige rozijnen en een vleugje kaneel.",
        },
        {
            "name": "Croissant amandel",
            "slug": "croissant-amandel",
            "price": "3.50",
            "weight": 110,
            "description": "Gevuld met amandelspijs, bestrooid met amandelschilfers. Decadent.",
        },
        {
            "name": "Roombroodje",
            "slug": "roombroodje",
            "price": "2.75",
            "weight": 90,
            "description": "Zacht broodje met een toef slagroom. Simpel en heerlijk.",
        },
        {
            "name": "Worstenbroodje",
            "slug": "worstenbroodje",
            "price": "2.95",
            "weight": 120,
            "description": "Krokant deeg, kruidig gehakt. De Hollandse klassieker.",
        },
        {
            "name": "Kaasbroodje",
            "slug": "kaasbroodje",
            "price": "2.75",
            "weight": 100,
            "description": "Gevuld met belegen kaas. Warm het lekkerst.",
        },
    ],
    "seizoen-en-specials": [
        {
            "name": "Kerstbrood",
            "slug": "kerstbrood",
            "price": "8.50",
            "weight": 600,
            "description": "Rijk gevuld met noten, sukade en specerijen. Kerst in een plak.",
        },
        {
            "name": "Paasbrood",
            "slug": "paasbrood",
            "price": "7.50",
            "weight": 500,
            "description": "Licht zoet met rozijnen en kaneel. Hoort bij het paasontbijt.",
        },
        {
            "name": "Speculaas",
            "slug": "speculaas",
            "price": "3.95",
            "weight": 200,
            "description": "Knapperig, gekruid en boterig. Gebakken op ambachtelijke wijze.",
        },
        {
            "name": "Gevulde speculaas",
            "slug": "gevulde-speculaas",
            "price": "5.50",
            "weight": 250,
            "description": "Met een dikke laag echte amandelspijs. Sint-favoriet.",
        },
        {
            "name": "Kerststol",
            "slug": "kerststol",
            "price": "12.50",
            "weight": 750,
            "description": "Gevuld met amandelspijs, rozijnen en sukade. Bestrooid met poedersuiker.",
        },
        {
            "name": "Paasstol",
            "slug": "paasstol",
            "price": "9.50",
            "weight": 600,
            "description": "De lenteversie van onze kerststol. Fris en fruitig.",
        },
        {
            "name": "Sinterklaasstaaf",
            "slug": "sinterklaasstaaf",
            "price": "6.50",
            "weight": 300,
            "description": "Bladerdeeg met amandelspijs en kaneel. Voor bij het schoenzetten.",
        },
        {
            "name": "Paaseitjes",
            "slug": "paaseitjes",
            "price": "4.95",
            "weight": 200,
            "description": "Kleine marsepein-eitjes omhuld met chocolade. Feestelijk en smeuig.",
        },
    ],
}

# ── Variant definitions ───────────────────────────────────────────
# Keyed by parent slug. Each variant: (variant_name, sku_suffix, price, weight).
_VARIANTS: dict[str, list[tuple[str, str, str, int]]] = {
    "desembrood": [("Heel", "H", "5.50", 800), ("Half", "P", "3.25", 400)],
    "volkorenbrood": [("Heel", "H", "4.75", 750), ("Half", "P", "2.95", 375)],
    "speltbrood": [("Heel", "H", "5.95", 700), ("Half", "P", "3.50", 350)],
    "appeltaart": [("Heel", "H", "18.50", 1200), ("Punt", "P", "3.75", 150)],
    "slagroomtaart": [("Heel", "H", "19.95", 1100), ("Punt", "P", "3.95", 140)],
    "kwarktaart": [("Heel", "H", "16.50", 1000), ("Punt", "P", "3.50", 125)],
}

# ── ProductOption definitions ─────────────────────────────────────
_OPTIONS: list[dict[str, Any]] = [
    {
        "name": "Gesneden",
        "price_adjustment": "0.00",
        "slugs": [
            "desembrood",
            "volkorenbrood",
            "speltbrood",
            "roggebrood",
            "waldkornbrood",
            "tijgerbrood",
        ],
    },
    {
        "name": "Cadeauverpakking",
        "price_adjustment": "1.50",
        "slugs": ["appeltaart", "slagroomtaart", "kwarktaart", "citroentaart"],
    },
    {
        "name": "Met slagroom erbij",
        "price_adjustment": "2.50",
        "slugs": ["appeltaart", "slagroomtaart", "kwarktaart", "citroentaart"],
    },
]


# ── Extra ingredients (on top of the 19 standard from SEED_INGREDIENTS) ──
_EXTRA_INGREDIENTS: list[tuple[str, str]] = [
    ("Honing", IngredientCategory.OVERIG),
    ("Cacao", IngredientCategory.OVERIG),
    ("Kaneel", IngredientCategory.OVERIG),
    ("Speculaaskruiden", IngredientCategory.OVERIG),
    ("Amandelmeel", IngredientCategory.BLOEM),
    ("Bakpoeder", IngredientCategory.OVERIG),
    ("Appels", IngredientCategory.OVERIG),
    ("Rozijnen", IngredientCategory.OVERIG),
    ("Banaan", IngredientCategory.OVERIG),
    ("Room", IngredientCategory.VLOEISTOF),
    ("Slagroom", IngredientCategory.VLOEISTOF),
]

# Extra ingredient names for cleanup (don't delete standard 19)
_EXTRA_INGREDIENT_NAMES: set[str] = {name for name, _ in _EXTRA_INGREDIENTS}

# ── Allergens per ingredient name ────────────────────────────────
_INGREDIENT_ALLERGENS: dict[str, list[str]] = {
    "Tarwebloem": ["gluten"],
    "Tarwebloem Type 550": ["gluten"],
    "Speltmeel": ["gluten"],
    "Speltbloem": ["gluten"],
    "Roggemeel": ["gluten"],
    "Patentbloem": ["gluten"],
    "Volkorenmeel": ["gluten"],
    "Amandelmeel": ["gluten", "nuts"],
    "Boter": ["milk"],
    "Melk": ["milk"],
    "Room": ["milk"],
    "Slagroom": ["milk"],
    "Eieren": ["eggs"],
    # Desem bevat de bloem waar het van gemaakt is
    "Speltdesem": ["gluten"],
    "Tarwedesem": ["gluten"],
    "Roggedesem": ["gluten"],
}

# Ingredienten die bewust GEEN allergenen bevatten.
# allergen_free=True onderdrukt de "geen allergenen" warning in de wizard.
_ALLERGEN_FREE_INGREDIENTS: set[str] = {
    "Water / H2O",
    "Olijfolie",
    "Zout",
    "Bakkersgist",
    "Droge gist",
    "Suiker",
    "Honing",
    "Cacao",
    "Kaneel",
    "Speculaaskruiden",
    "Bakpoeder",
    "Appels",
    "Rozijnen",
    "Banaan",
}

# ── Recipe definitions ───────────────────────────────────────────
# Format: (name, category_name, final_weight, input_mode, ingredients)
# ingredients: list of (ingredient_name, percentage, is_flour)

_VOORDEEG_RECIPES: list[dict[str, Any]] = [
    {
        "name": "Poolish",
        "category": "Voordeeg",
        "final_weight": None,
        "input_mode": InputMode.PCT,
        "ingredients": [
            ("Tarwebloem", Decimal("100"), True),
            ("Water / H2O", Decimal("100"), False),
            ("Bakkersgist", Decimal("0.5"), False),
        ],
    },
    {
        "name": "Desemstarter",
        "category": "Voordeeg",
        "final_weight": None,
        "input_mode": InputMode.PCT,
        "ingredients": [
            ("Roggemeel", Decimal("100"), True),
            ("Water / H2O", Decimal("100"), False),
        ],
    },
]

_STANDALONE_RECIPES: list[dict[str, Any]] = [
    {
        "name": "Desembrood",
        "category": "Brood",
        "final_weight": Decimal("800"),
        "input_mode": InputMode.PCT,
        "product_slug": "desembrood",
        "ingredients": [
            ("Tarwebloem", Decimal("80"), True),
            ("Volkorenmeel", Decimal("20"), True),
            ("Water / H2O", Decimal("68"), False),
            ("Zout", Decimal("2"), False),
            ("Tarwedesem", Decimal("20"), False),
        ],
    },
    {
        "name": "Volkorenbrood",
        "category": "Brood",
        "final_weight": Decimal("750"),
        "input_mode": InputMode.PCT,
        "product_slug": "volkorenbrood",
        "ingredients": [
            ("Volkorenmeel", Decimal("100"), True),
            ("Water / H2O", Decimal("72"), False),
            ("Zout", Decimal("2"), False),
            ("Bakkersgist", Decimal("2"), False),
            ("Honing", Decimal("3"), False),
        ],
    },
    {
        "name": "Speltbrood",
        "category": "Brood",
        "final_weight": Decimal("700"),
        "input_mode": InputMode.PCT,
        "product_slug": "speltbrood",
        "ingredients": [
            ("Speltbloem", Decimal("70"), True),
            ("Speltmeel", Decimal("30"), True),
            ("Water / H2O", Decimal("65"), False),
            ("Zout", Decimal("2"), False),
            ("Speltdesem", Decimal("15"), False),
        ],
    },
    {
        "name": "Focaccia rozemarijn",
        "category": "Brood",
        "final_weight": Decimal("400"),
        "input_mode": InputMode.PCT,
        "product_slug": "focaccia-rozemarijn",
        "ingredients": [
            ("Tarwebloem", Decimal("100"), True),
            ("Water / H2O", Decimal("75"), False),
            ("Olijfolie", Decimal("8"), False),
            ("Zout", Decimal("2"), False),
            ("Bakkersgist", Decimal("1.5"), False),
        ],
    },
    {
        "name": "Ciabatta",
        "category": "Brood",
        "final_weight": Decimal("350"),
        "input_mode": InputMode.PCT,
        "product_slug": "ciabatta",
        "ingredients": [
            ("Tarwebloem", Decimal("100"), True),
            ("Water / H2O", Decimal("80"), False),
            ("Olijfolie", Decimal("5"), False),
            ("Zout", Decimal("2"), False),
            ("Bakkersgist", Decimal("1"), False),
        ],
    },
    {
        "name": "Baguette",
        "category": "Brood",
        "final_weight": Decimal("350"),
        "input_mode": InputMode.PCT,
        "product_slug": "baguette",
        "ingredients": [
            ("Patentbloem", Decimal("100"), True),
            ("Water / H2O", Decimal("65"), False),
            ("Zout", Decimal("2"), False),
            ("Bakkersgist", Decimal("1.5"), False),
        ],
    },
    {
        "name": "Roggebrood",
        "category": "Brood",
        "final_weight": Decimal("600"),
        "input_mode": InputMode.PCT,
        "product_slug": "roggebrood",
        "ingredients": [
            ("Roggemeel", Decimal("100"), True),
            ("Water / H2O", Decimal("75"), False),
            ("Zout", Decimal("2"), False),
            ("Roggedesem", Decimal("30"), False),
        ],
    },
    {
        "name": "Croissantdeeg",
        "category": "Gebak",
        "final_weight": Decimal("80"),
        "input_mode": InputMode.PCT,
        "product_slug": "roomboter-croissant",
        "ingredients": [
            ("Patentbloem", Decimal("100"), True),
            ("Melk", Decimal("55"), False),
            ("Boter", Decimal("20"), False),
            ("Suiker", Decimal("12"), False),
            ("Eieren", Decimal("10"), False),
            ("Zout", Decimal("2"), False),
            ("Bakkersgist", Decimal("5"), False),
        ],
    },
    {
        "name": "Appeltaartvulling",
        "category": "Gebak",
        "final_weight": Decimal("1200"),
        "input_mode": InputMode.PCT,
        "product_slug": "appeltaart",
        "ingredients": [
            ("Tarwebloem", Decimal("100"), True),
            ("Boter", Decimal("50"), False),
            ("Suiker", Decimal("40"), False),
            ("Eieren", Decimal("20"), False),
            ("Appels", Decimal("200"), False),
            ("Kaneel", Decimal("1"), False),
            ("Rozijnen", Decimal("15"), False),
        ],
    },
    {
        "name": "Browniedeeg",
        "category": "Zoet",
        "final_weight": Decimal("120"),
        "input_mode": InputMode.PCT,
        "product_slug": "brownie",
        "ingredients": [
            ("Tarwebloem", Decimal("100"), True),
            ("Boter", Decimal("150"), False),
            ("Suiker", Decimal("200"), False),
            ("Eieren", Decimal("130"), False),
            ("Cacao", Decimal("60"), False),
        ],
    },
    {
        "name": "Sconedeeg",
        "category": "Zoet",
        "final_weight": Decimal("100"),
        "input_mode": InputMode.PCT,
        "product_slug": "scone-natuur",
        "ingredients": [
            ("Tarwebloem", Decimal("100"), True),
            ("Boter", Decimal("25"), False),
            ("Suiker", Decimal("15"), False),
            ("Melk", Decimal("50"), False),
            ("Eieren", Decimal("15"), False),
            ("Bakpoeder", Decimal("4"), False),
        ],
    },
    {
        "name": "Bananenbroodbeslag",
        "category": "Zoet",
        "final_weight": Decimal("400"),
        "input_mode": InputMode.PCT,
        "product_slug": "bananenbrood",
        "ingredients": [
            ("Tarwebloem", Decimal("100"), True),
            ("Banaan", Decimal("150"), False),
            ("Suiker", Decimal("60"), False),
            ("Eieren", Decimal("40"), False),
            ("Boter", Decimal("30"), False),
            ("Bakpoeder", Decimal("3"), False),
        ],
    },
    {
        "name": "Boterkoekdeeg",
        "category": "Zoet",
        "final_weight": Decimal("350"),
        "input_mode": InputMode.PCT,
        "product_slug": "boterkoek",
        "ingredients": [
            ("Tarwebloem", Decimal("100"), True),
            ("Boter", Decimal("65"), False),
            ("Suiker", Decimal("50"), False),
            ("Eieren", Decimal("15"), False),
            ("Zout", Decimal("0.5"), False),
        ],
    },
    {
        "name": "Kaneelroldeeg",
        "category": "Zoet",
        "final_weight": Decimal("150"),
        "input_mode": InputMode.PCT,
        "product_slug": "kaneelrol",
        "ingredients": [
            ("Tarwebloem", Decimal("100"), True),
            ("Melk", Decimal("45"), False),
            ("Boter", Decimal("20"), False),
            ("Suiker", Decimal("15"), False),
            ("Eieren", Decimal("15"), False),
            ("Bakkersgist", Decimal("3"), False),
            ("Kaneel", Decimal("3"), False),
        ],
    },
    {
        "name": "Speculaasdeeg",
        "category": "Zoet",
        "final_weight": Decimal("200"),
        "input_mode": InputMode.PCT,
        "product_slug": "speculaas",
        "ingredients": [
            ("Tarwebloem", Decimal("100"), True),
            ("Boter", Decimal("50"), False),
            ("Suiker", Decimal("60"), False),
            ("Eieren", Decimal("10"), False),
            ("Speculaaskruiden", Decimal("3"), False),
            ("Amandelmeel", Decimal("10"), False),
        ],
    },
]

# Samengestelde recepten: use child recipe by name
_COMPOSED_RECIPES: list[dict[str, Any]] = [
    {
        "name": "Pain de campagne",
        "category": "Brood",
        "final_weight": Decimal("700"),
        "input_mode": InputMode.PCT,
        "product_slug": "pain-de-campagne",
        "child_recipe": "Poolish",
        "child_role": "voorbereiding",
        "child_percentage": Decimal("30"),
        "ingredients": [
            ("Tarwebloem", Decimal("80"), True),
            ("Roggemeel", Decimal("20"), True),
            ("Water / H2O", Decimal("60"), False),
            ("Zout", Decimal("2"), False),
        ],
    },
    {
        "name": "Desembrood volkoren",
        "category": "Brood",
        "final_weight": Decimal("800"),
        "input_mode": InputMode.PCT,
        "product_slug": "desembrood",
        "child_recipe": "Desemstarter",
        "child_role": "voorbereiding",
        "child_percentage": Decimal("20"),
        "ingredients": [
            ("Volkorenmeel", Decimal("60"), True),
            ("Tarwebloem", Decimal("40"), True),
            ("Water / H2O", Decimal("70"), False),
            ("Zout", Decimal("2"), False),
        ],
    },
]

# Products without a recipe still need allergens + ingredients_text
_MANUAL_PRODUCT_ALLERGENS: dict[str, tuple[list[str], str]] = {
    "tompouce": (
        ["gluten", "milk", "eggs"],
        "TARWEBLOEM, suiker, BOTER, ROOM, EIEREN, gelatine, vanille, kleurstof",
    ),
    "slagroomtaart": (
        ["gluten", "milk", "eggs"],
        "TARWEBLOEM, SLAGROOM, suiker, EIEREN, BOTER, vanille",
    ),
    "kwarktaart": (
        ["gluten", "milk", "eggs"],
        "TARWEBLOEM, kwark (MELK), suiker, EIEREN, BOTER, gelatine, vanille",
    ),
    "vlaai-kersen": (
        ["gluten", "milk", "eggs"],
        "TARWEBLOEM, kersen, suiker, BOTER, EIEREN, MELK",
    ),
    "eclair": (
        ["gluten", "milk", "eggs"],
        "TARWEBLOEM, ROOM, EIEREN, BOTER, chocolade (MELK), suiker",
    ),
    "boerenjongenstaart": (
        ["gluten", "milk", "eggs", "sulphites"],
        "TARWEBLOEM, BOTER, suiker, EIEREN, ROOM, ROZIJNEN, brandewijn (SULFIET)",
    ),
    "citroentaart": (
        ["gluten", "milk", "eggs"],
        "TARWEBLOEM, BOTER, suiker, EIEREN, citroensap, ROOM",
    ),
    "aardbeientaart": (
        ["gluten", "milk", "eggs"],
        "TARWEBLOEM, aardbeien, SLAGROOM, suiker, BOTER, EIEREN, gelatine",
    ),
    "blueberry-muffin": (
        ["gluten", "milk", "eggs"],
        "TARWEBLOEM, bosbessen, suiker, BOTER, EIEREN, MELK, bakpoeder",
    ),
    "chocolate-chip-cookie": (
        ["gluten", "milk", "eggs"],
        "TARWEBLOEM, chocolade chips (MELK), BOTER, suiker, EIEREN, vanille",
    ),
    "havermoutkoek": (
        ["gluten"],
        "Havermout (GLUTEN), suiker, plantaardig vet, stroop, zout",
    ),
    "frangipane": (
        ["gluten", "milk", "eggs", "nuts"],
        "AMANDELMEEL, TARWEBLOEM, BOTER, suiker, EIEREN",
    ),
    "carrot-cake": (
        ["gluten", "milk", "eggs", "nuts"],
        "TARWEBLOEM, wortelen, suiker, EIEREN, olie, WALNOTEN, ROOMKAAS (MELK), kaneel",
    ),
    "pain-au-chocolat": (
        ["gluten", "milk", "eggs"],
        "TARWEBLOEM, BOTER, chocolade (MELK), suiker, EIEREN, gist, MELK, zout",
    ),
    "pistolet-wit": (
        ["gluten"],
        "TARWEBLOEM, water, gist, zout, moutmeel (GLUTEN)",
    ),
    "pistolet-bruin": (
        ["gluten"],
        "TARWEBLOEM, VOLKORENMEEL, water, gist, zout",
    ),
    "kaiserbroodje": (
        ["gluten"],
        "TARWEBLOEM, water, gist, zout, suiker",
    ),
    "rozijnenbol": (
        ["gluten", "milk", "eggs", "sulphites"],
        "TARWEBLOEM, ROZIJNEN (SULFIET), suiker, BOTER, EIEREN, MELK, gist, kaneel",
    ),
    "croissant-amandel": (
        ["gluten", "milk", "eggs", "nuts"],
        "TARWEBLOEM, BOTER, AMANDELSPIJS (AMANDELEN), suiker, EIEREN, MELK, gist",
    ),
    "roombroodje": (
        ["gluten", "milk"],
        "TARWEBLOEM, SLAGROOM, suiker, gist, zout",
    ),
    "worstenbroodje": (
        ["gluten"],
        "TARWEBLOEM, varkensvlees, water, gist, zout, specerijen",
    ),
    "kaasbroodje": (
        ["gluten", "milk"],
        "TARWEBLOEM, KAAS (MELK), BOTER, gist, zout",
    ),
    "kerstbrood": (
        ["gluten", "milk", "eggs", "nuts", "sulphites"],
        "TARWEBLOEM, BOTER, ROZIJNEN (SULFIET), sukade, AMANDELEN, suiker, EIEREN, MELK, specerijen",
    ),
    "paasbrood": (
        ["gluten", "milk", "eggs", "sulphites"],
        "TARWEBLOEM, ROZIJNEN (SULFIET), suiker, BOTER, EIEREN, MELK, gist, kaneel",
    ),
    "gevulde-speculaas": (
        ["gluten", "milk", "eggs", "nuts"],
        "TARWEBLOEM, AMANDELSPIJS (AMANDELEN), BOTER, suiker, EIEREN, speculaaskruiden",
    ),
    "kerststol": (
        ["gluten", "milk", "eggs", "nuts", "sulphites"],
        "TARWEBLOEM, BOTER, AMANDELSPIJS (AMANDELEN), ROZIJNEN (SULFIET), suiker, EIEREN, MELK",
    ),
    "paasstol": (
        ["gluten", "milk", "eggs", "nuts", "sulphites"],
        "TARWEBLOEM, BOTER, AMANDELSPIJS (AMANDELEN), ROZIJNEN (SULFIET), suiker, EIEREN, MELK",
    ),
    "sinterklaasstaaf": (
        ["gluten", "milk", "eggs", "nuts"],
        "TARWEBLOEM, AMANDELSPIJS (AMANDELEN), BOTER, suiker, EIEREN, kaneel",
    ),
    "paaseitjes": (
        ["gluten", "milk", "eggs", "nuts"],
        "TARWEBLOEM, marsepein (AMANDELEN), BOTER, suiker, EIEREN, chocolade (MELK)",
    ),
    "tijgerbrood": (
        ["gluten"],
        "TARWEBLOEM, water, rijstmeel, gist, zout, suiker, sesamolie",
    ),
    "olijvenbrood": (
        ["gluten"],
        "TARWEBLOEM, olijven, water, olijfolie, gist, zout",
    ),
    "waldkornbrood": (
        ["gluten"],
        "TARWEBLOEM, VOLKORENMEEL, zonnebloempitten, lijnzaad, water, gist, zout",
    ),
    "mais-zonnebloembrood": (
        ["gluten"],
        "TARWEBLOEM, maismeel, zonnebloempitten, water, gist, zout",
    ),
}

# ── Customers ────────────────────────────────────────────────────
_RETAIL_CUSTOMERS: list[dict[str, str]] = [
    {
        "name": "Jan de Vries",
        "phone": "06-12345678",
        "city": "Utrecht",
        "address": "Bakkerstraat 12",
        "postcode": "3511 AB",
    },
    {
        "name": "Sophie Bakker",
        "phone": "06-23456789",
        "city": "Amsterdam",
        "address": "Prinsengracht 88",
        "postcode": "1015 DG",
    },
    {
        "name": "Pieter Jansen",
        "phone": "06-34567890",
        "city": "Rotterdam",
        "address": "Lijnbaan 45",
        "postcode": "3012 EH",
    },
    {
        "name": "Maria van den Berg",
        "phone": "06-45678901",
        "city": "Den Haag",
        "address": "Noordeinde 23",
        "postcode": "2514 GB",
    },
    {
        "name": "Thomas Visser",
        "phone": "06-56789012",
        "city": "Leiden",
        "address": "Breestraat 7",
        "postcode": "2311 CH",
    },
    {
        "name": "Anna Smit",
        "phone": "06-67890123",
        "city": "Haarlem",
        "address": "Grote Markt 5",
        "postcode": "2011 RC",
    },
    {
        "name": "Willem de Boer",
        "phone": "06-78901234",
        "city": "Delft",
        "address": "Markt 31",
        "postcode": "2611 GP",
    },
    {
        "name": "Lisa Mulder",
        "phone": "06-89012345",
        "city": "Amersfoort",
        "address": "Langestraat 19",
        "postcode": "3811 NB",
    },
    {
        "name": "Kees van Dijk",
        "phone": "06-90123456",
        "city": "Gouda",
        "address": "Kleiweg 14",
        "postcode": "2801 BC",
    },
    {
        "name": "Emma Bos",
        "phone": "06-11234567",
        "city": "Arnhem",
        "address": "Korenmarkt 8",
        "postcode": "6811 GW",
    },
    {
        "name": "Dirk Hendriks",
        "phone": "06-22345678",
        "city": "Nijmegen",
        "address": "Burchtstraat 22",
        "postcode": "6511 RC",
    },
    {
        "name": "Sanne de Jong",
        "phone": "06-33456789",
        "city": "Groningen",
        "address": "Herestraat 41",
        "postcode": "9711 LB",
    },
    {
        "name": "Bert Kok",
        "phone": "06-44567890",
        "city": "Eindhoven",
        "address": "Stratumseind 16",
        "postcode": "5611 ET",
    },
    {
        "name": "Fleur van Leeuwen",
        "phone": "06-55678901",
        "city": "Tilburg",
        "address": "Heuvelstraat 33",
        "postcode": "5038 AA",
    },
    {
        "name": "Hendrik Dekker",
        "phone": "06-66789012",
        "city": "Breda",
        "address": "Ginnekenweg 27",
        "postcode": "4835 NA",
    },
    {
        "name": "Iris Peters",
        "phone": "06-77890123",
        "city": "Maastricht",
        "address": "Vrijthof 3",
        "postcode": "6211 LD",
    },
    {
        "name": "Joost van der Linden",
        "phone": "06-88901234",
        "city": "Zwolle",
        "address": "Diezerstraat 9",
        "postcode": "8011 RE",
    },
    {
        "name": "Maaike Verhoeven",
        "phone": "06-99012345",
        "city": "Deventer",
        "address": "Brink 15",
        "postcode": "7411 BV",
    },
    {
        "name": "Ruben Willems",
        "phone": "06-10123456",
        "city": "Apeldoorn",
        "address": "Hoofdstraat 52",
        "postcode": "7311 JK",
    },
    {
        "name": "Charlotte van Vliet",
        "phone": "06-20234567",
        "city": "Hilversum",
        "address": "Kerkstraat 6",
        "postcode": "1211 CT",
    },
]

_BUSINESS_CUSTOMERS: list[dict[str, str]] = [
    {
        "name": "Fatima El Amrani",
        "company_name": "Hotel De Gouden Leeuw",
        "phone": "030-2345678",
        "city": "Utrecht",
        "address": "Stationsplein 4",
        "postcode": "3511 ED",
        "note": "Zakelijke klant - hotel",
    },
    {
        "name": "Gerard van Houten",
        "company_name": "Restaurant Het Ambacht",
        "phone": "020-3456789",
        "city": "Amsterdam",
        "address": "Herengracht 120",
        "postcode": "1015 BT",
        "note": "Zakelijke klant - restaurant",
    },
    {
        "name": "Noor Vermeer",
        "company_name": "Café De Drie Graefjes",
        "phone": "010-4567890",
        "city": "Rotterdam",
        "address": "Witte de Withstraat 55",
        "postcode": "3012 BM",
        "note": "Zakelijke klant - café",
    },
    {
        "name": "Bas Groen",
        "company_name": "Cateringbedrijf Smullers",
        "phone": "070-5678901",
        "city": "Den Haag",
        "address": "Laan van Meerdervoort 90",
        "postcode": "2517 AR",
        "note": "Zakelijke klant - catering",
    },
    {
        "name": "Anouk Pieterse",
        "company_name": "Buurtsupermarkt De Vers",
        "phone": "033-6789012",
        "city": "Amersfoort",
        "address": "Utrechtseweg 12",
        "postcode": "3818 EM",
        "note": "Zakelijke klant - supermarkt",
    },
]

# ── Pickup Locations ─────────────────────────────────────────────
_CLOSED_DAY: dict[str, object] = {"open": False, "from": "", "until": ""}


def _schedule(
    open_days: list[int],
    from_time: str,
    until_time: str,
) -> dict[str, dict[str, object]]:
    """Build a full 7-day opening_schedule dict."""
    open_set = set(open_days)
    return {
        str(d): (
            {"open": True, "from": from_time, "until": until_time}
            if d in open_set
            else dict(_CLOSED_DAY)
        )
        for d in range(1, 8)
    }


_PICKUP_LOCATIONS: list[dict[str, Any]] = [
    {
        "name": "Bakkerij De Volle Halm",
        "type": "shop",
        "address": "Hoofdstraat 1, 3511 AA Utrecht",
        "phone": "030-1234567",
        "opening_hours": "Ma-Za 7:00-17:00",
        "opening_schedule": _schedule([1, 2, 3, 4, 5, 6], "07:00", "17:00"),
    },
    {
        "name": "Markt Centrum",
        "type": "market",
        "address": "Marktplein, 3511 AB Utrecht",
        "phone": "",
        "opening_hours": "Wo+Za 8:00-14:00",
        "opening_schedule": _schedule([3, 6], "08:00", "14:00"),
    },
    {
        "name": "Boerenmarkt Noord",
        "type": "market",
        "address": "Noordplein 12, 3512 AD Utrecht",
        "phone": "",
        "opening_hours": "Vr 9:00-15:00",
        "opening_schedule": _schedule([5], "09:00", "15:00"),
    },
    {
        "name": "Kaasboerderij De Hoeve",
        "type": "reseller",
        "address": "Hoevelaan 8, 3515 BK Utrecht",
        "phone": "030-7654321",
        "opening_hours": "Ma-Vr 9:00-17:00",
        "opening_schedule": _schedule([1, 2, 3, 4, 5], "09:00", "17:00"),
    },
]


# ── Seasonal product availability (month sets) ──────────────────
_SEASONAL_MONTHS: dict[str, set[int]] = {
    "kerstbrood": {11, 12},
    "kerststol": {11, 12},
    "paasbrood": {3, 4},
    "paasstol": {3, 4},
    "paaseitjes": {3, 4},
    "speculaas": {10, 11, 12},
    "gevulde-speculaas": {10, 11, 12},
    "sinterklaasstaaf": {10, 11, 12},
}

# ── Category weights for product selection ───────────────────────
_CATEGORY_WEIGHTS: dict[str, int] = {
    "brood": 4,
    "gebak-en-taart": 2,
    "zoet-en-koek": 3,
    "broodjes-en-viennoiserie": 3,
    "seizoen-en-specials": 1,
}


class Command(BaseCommand):
    """Seed the database with demo data for a complete bakery showcase."""

    help = "Seed demo data for development. Requires DEBUG=True or --force flag."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--force",
            action="store_true",
            help="Force seeding even when DEBUG=False (use with caution)",
        )
        parser.add_argument(
            "--clear",
            action="store_true",
            help="Remove all demo data before seeding. Combine with --no-seed to only clear.",
        )
        parser.add_argument(
            "--no-seed",
            action="store_true",
            help="Only clear demo data, do not seed new data. Requires --clear.",
        )
        parser.add_argument(
            "--tenant-id",
            type=int,
            required=True,
            help="ID van de bestaande demo-tenant; een expliciete keuze is verplicht.",
        )
        parser.add_argument(
            "--profile",
            choices=tuple(_PROFILES),
            default="standaard",
            help="Kies het demoprofiel; onafhankelijk van het tenant-ID.",
        )
        parser.add_argument(
            "--skip-images",
            action="store_true",
            help="Skip copying seed images to products.",
        )
        parser.add_argument(
            "--synthetic-images",
            action="store_true",
            help="Maak lokale placeholderbeelden zonder beeldfixtures; voor een verse demo-tenant.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Toon de voorgenomen acties zonder database of bestanden te wijzigen.",
        )

    def _log(self, msg: str, style: Any = None) -> None:
        """Write to stdout only when verbosity > 0."""
        if self._verbosity > 0:
            self.stdout.write(style(msg) if style else msg)

    def handle(self, *args: object, **options: Any) -> None:
        self._verbosity = int(options.get("verbosity", 1))
        profile_name: str = options["profile"]
        self._get_profile(profile_name)  # Valideer ook call_command-keywords vóór queries/writes.
        random.seed(42)

        if not settings.DEBUG and not options["force"]:
            raise CommandError(
                "This command only runs when DEBUG=True. "
                "Use --force to override (not recommended for production)."
            )

        if options["no_seed"] and not options["clear"]:
            raise CommandError("--no-seed requires --clear flag.")

        self._run_for_tenant(options, profile_name)

    @transaction.atomic
    def _run_for_tenant(self, options: dict[str, Any], profile_name: str) -> None:
        tenant = self._get_tenant(options["tenant_id"])
        tenant = Tenant.objects.select_for_update().get(pk=tenant.pk)

        # Safety guard: never overwrite a non-demo tenant
        if not tenant.is_demo:
            raise CommandError(
                f"SAFETY: Tenant '{tenant.name}' (pk={tenant.pk}) has is_demo=False. "
                f"seed_demo_data refuses to run on non-demo tenants. "
                f"Set is_demo=True first if this is intentional."
            )

        if tenant.demo_dataset:
            raise CommandError(
                "Deze tenant heeft een afzonderlijke demodataset; legacy seed is geweigerd."
            )

        if not options["no_seed"]:
            try:
                get_demo_user(tenant, require_membership=False)
            except DemoIdentityError as error:
                raise CommandError(str(error)) from error

        if options["dry_run"]:
            self._dry_run_report(
                tenant,
                clear=options["clear"],
                no_seed=options["no_seed"],
                profile_name=profile_name,
            )
            return

        if options["clear"]:
            self._clear_all(tenant)

        if options["no_seed"]:
            return

        skip_images: bool = options["skip_images"]
        synthetic_images: bool = options["synthetic_images"]

        self._ensure_demo_user(tenant)
        self._seed_tenant_details(tenant, profile_name=profile_name)

        with transaction.atomic():
            vat = self._ensure_vat_categories(tenant)
            retail = self._ensure_price_category(tenant)
            categories = self._seed_categories(tenant)
            self._seed_products(
                tenant,
                categories,
                vat,
                retail,
                skip_images=skip_images,
                synthetic_images=synthetic_images,
            )
            self._seed_recipes(tenant)
            wholesale = self._ensure_wholesale_category(tenant)
            self._seed_customers(tenant, retail, wholesale)
            self._seed_locations(tenant)
            self._seed_orders(tenant)
            self._ververs_statistiek()
            self._seed_production(tenant)
            self._seed_ratings(tenant)
            self._seed_brandkit(
                tenant, synthetic_images=synthetic_images, profile_name=profile_name
            )
            self._seed_showcase_cards(tenant, synthetic_images=synthetic_images)
            self._seed_accounts(tenant)
            self._seed_alerts(tenant)

        # Houd de tenantlock vast tot alle writes klaar zijn, ook de facturen.
        self._seed_invoices(tenant)

        # B2B on-account orders (after invoices so they stay uninvoiced)
        self._seed_b2b_orders(tenant)

        # Add inbox diversity to recent orders
        self._seed_inbox_diversity(tenant)

        self._log("\nDemo data seeded successfully!", self.style.SUCCESS)

    # ── Helpers ───────────────────────────────────────────────────

    def _get_tenant(self, tenant_id: int) -> Tenant:
        """Resolve tenant by PK."""
        try:
            return Tenant.objects.get(pk=tenant_id)
        except Tenant.DoesNotExist:
            raise CommandError(f"Tenant with pk={tenant_id} does not exist.") from None

    def _ververs_statistiek(self) -> None:
        """Laat Postgres de net aangemaakte orders tellen (ANALYZE ziet ook rijen van deze transactie).

        Zonder dit schat Postgres de ordertabellen in een testtransactie soms op 0 rijen en
        kiest dan bij een join per rij een volledige scan: minuten per query bij ~2000 orders.
        """
        if connection.vendor != "postgresql":
            return
        tabellen = [m._meta.db_table for m in (Order, OrderLine, OrderStatusLog)]
        with connection.cursor() as cursor:
            cursor.execute("ANALYZE " + ", ".join(connection.ops.quote_name(t) for t in tabellen))

    def _clear_all(self, tenant: Tenant) -> None:
        """Remove all demo products, categories, and related data."""
        self._log("Clearing demo data...")

        # Delete alerts
        alerts_deleted = Alert.objects.filter(tenant=tenant).delete()[0]
        self._log(f"  Deleted {alerts_deleted} alerts")

        # Delete customer accounts + associated users
        accounts = CustomerAccount.objects.filter(tenant=tenant)
        account_user_ids = list(accounts.values_list("user_id", flat=True))
        accounts_deleted = accounts.delete()[0]
        users_deleted = User.objects.filter(pk__in=account_user_ids).delete()[0]
        self._log(f"  Deleted {accounts_deleted} customer accounts, {users_deleted} users")

        # Delete showcase cards
        showcase_deleted = ShowcaseCard.objects.filter(tenant=tenant).delete()[0]
        self._log(f"  Deleted {showcase_deleted} showcase cards")

        # Eerst de ids ophalen en dan op die lijst verwijderen, niet via een join op tenant:
        # in een testtransactie schat Postgres deze tabellen soms op 0 rijen en kiest dan per
        # rij een volledige scan (kwadratisch, minuten per delete bij ~2000 orders).
        order_ids = list(Order.objects.filter(tenant=tenant).values_list("pk", flat=True))
        location_ids = list(
            PickupLocation.objects.filter(tenant=tenant).values_list("pk", flat=True)
        )
        customer_ids = list(Customer.objects.filter(tenant=tenant).values_list("pk", flat=True))
        recipe_ids = list(Recipe.objects.filter(tenant=tenant).values_list("pk", flat=True))

        # Delete ratings (before orders due to FK)
        ratings_deleted = ProductRating.objects.filter(order_id__in=order_ids).delete()[0]

        # Delete production data
        stock_deleted = StockProduction.objects.filter(tenant=tenant).delete()[0]
        batches_deleted = ProductionBatch.objects.filter(
            pickup_location_id__in=location_ids
        ).delete()[0]
        self._log(
            f"  Deleted {ratings_deleted} ratings, {stock_deleted} stock productions, "
            f"{batches_deleted} production batches"
        )

        # Unlink invoices from orders, then delete invoices and counters
        Order.objects.filter(tenant=tenant, invoice__isnull=False).update(invoice=None)
        invoices_deleted = Invoice.objects.filter(tenant=tenant).delete()[0]
        counters_deleted = InvoiceCounter.objects.filter(tenant=tenant).delete()[0]
        self._log(f"  Deleted {invoices_deleted} invoices, {counters_deleted} counters")

        # Delete order data (logs/lines before orders due to FK, orders before customers due to PROTECT)
        logs_deleted = OrderStatusLog.objects.filter(order_id__in=order_ids).delete()[0]
        lines_deleted = OrderLine.objects.filter(order_id__in=order_ids).delete()[0]
        orders_deleted = Order.objects.filter(tenant=tenant).delete()[0]
        self._log(
            f"  Deleted {orders_deleted} orders, {lines_deleted} order lines, "
            f"{logs_deleted} status logs"
        )

        # Delete customer data (Address before Customer due to FK)
        addresses_deleted = Address.objects.filter(customer_id__in=customer_ids).delete()[0]
        customers_deleted = Customer.objects.filter(tenant=tenant).delete()[0]
        locations_deleted = PickupLocation.objects.filter(tenant=tenant).delete()[0]
        self._log(
            f"  Deleted {customers_deleted} customers, {addresses_deleted} addresses, "
            f"{locations_deleted} pickup locations"
        )

        # Delete products (cascades to variants, prices, options)
        products_deleted = 0
        for prefix in _ALL_SKU_PREFIXES:
            qs = Product.objects.filter(tenant=tenant, sku__startswith=prefix)
            for product in qs:
                if product.image:
                    product.image.delete(save=False)
                if product.image_secondary:
                    product.image_secondary.delete(save=False)
            try:
                count = qs.delete()[0]
                products_deleted += count
            except ProtectedError:
                self._log(f"  Skipped some {prefix}* products (referenced by orders)")

        # Delete recipe data (order matters for FK constraints)
        recipes_deleted = 0
        rc_del = RecipeComposition.objects.filter(parent_recipe_id__in=recipe_ids).delete()[0]
        ri_del = RecipeIngredient.objects.filter(recipe_id__in=recipe_ids).delete()[0]
        r_del = Recipe.objects.filter(tenant=tenant).delete()[0]
        recipes_deleted = rc_del + ri_del + r_del

        # Delete extra ingredients (not the 19 standard ones)
        extra_ing_del = Ingredient.objects.filter(
            tenant=tenant, name__in=_EXTRA_INGREDIENT_NAMES
        ).delete()[0]

        # Reset allergens on standard ingredients
        Ingredient.objects.filter(tenant=tenant).update(allergens=[])

        # Delete demo categories (current + legacy)
        all_slugs = [c["slug"] for c in _CATEGORIES] + _LEGACY_CATEGORY_SLUGS
        categories_deleted = ProductCategory.objects.filter(
            tenant=tenant, slug__in=all_slugs
        ).delete()[0]

        self._log(
            f"  Deleted {products_deleted} products, {categories_deleted} categories, "
            f"{recipes_deleted} recipe records, {extra_ing_del} extra ingredients"
        )
        self._log("Demo data cleared!", self.style.SUCCESS)

    # ── Tenant details ─────────────────────────────────────────────

    def _get_profile(self, profile_name: str = "standaard") -> dict[str, Any]:
        """Maak een verse profielkopie voor een expliciete, bekende keuze."""
        if not isinstance(profile_name, str) or profile_name not in _PROFILES:
            raise CommandError("Onbekend demoprofiel; kies standaard of krakeling.")
        overrides = _PROFILES[profile_name]
        return {**_DEFAULT_PROFILE, **overrides}

    def _ensure_demo_user(self, tenant: Tenant) -> None:
        """Maak uitsluitend een veilige gedeelde identiteit en ontbrekende demorelatie aan."""
        from core.models import TenantStaff

        try:
            with transaction.atomic():
                get_demo_user(tenant, require_membership=False)
                demo_user, _ = User.objects.get_or_create(
                    username=settings.DEMO_AUTO_LOGIN_USERNAME,
                    defaults={
                        "is_staff": True,
                        "is_active": True,
                        "is_superuser": False,
                        "password": make_password(None),
                    },
                )
                # Hercontrole dekt ook een bestaande rij die get_or_create teruggeeft.
                get_demo_user(tenant, require_membership=False)
                TenantStaff.objects.get_or_create(
                    user=demo_user, tenant=tenant, defaults={"role": TenantStaff.ROLE_OWNER}
                )
        except DemoIdentityError as error:
            raise CommandError(str(error)) from error

    def _seed_tenant_details(self, tenant: Tenant, *, profile_name: str = "standaard") -> None:
        """Set demo presentation fields; preserve routing, recipients and provider config."""
        self._log("Setting tenant details...")

        profile = self._get_profile(profile_name)

        tenant.name = profile["name"]
        tenant.company_name = profile["name"]
        tenant.company_address = "Hoofdstraat 1"
        tenant.company_postcode = "3511 AA"
        tenant.company_city = "Utrecht"
        tenant.company_phone = "030-1234567"
        tenant.order_prefix = profile["order_prefix"]
        tenant.delivery_area_text = "Utrecht, Zeist en De Bilt"
        tenant.delivery_day_text = "Elke donderdag en zaterdag"
        tenant.fulfilment_mode = "pickup_and_delivery"
        tenant.kvk_number = "12345678"
        tenant.btw_number = "NL123456789B01"
        tenant.iban = "NL91ABNA0417164300"
        tenant.is_demo = True
        tenant.receptversies_aan = True  # elke demo toont receptversies en proeven

        # domain, backoffice_domain, mollie_api_key, mailgun_domain:
        # intentionally NOT touched - these are configured per tenant at onboarding.

        # Clear private-data fields
        tenant.google_place_id = ""
        tenant.social_instagram = ""
        tenant.social_facebook = ""
        tenant.social_tiktok = ""

        # Juridische teksten: generieke demo placeholders
        _legal_placeholder = (
            "Dit is een demo-omgeving. "
            "Deze teksten worden bij onboarding vervangen door uw eigen voorwaarden."
        )
        tenant.legal_terms_content = _legal_placeholder
        tenant.legal_privacy_content = _legal_placeholder
        tenant.legal_cookies_content = _legal_placeholder

        tenant.save()
        self._log(f"  Tenant details set: {profile['name']}")

    # ── BrandKit ───────────────────────────────────────────────────

    def _seed_brandkit(
        self, tenant: Tenant, *, synthetic_images: bool = False, profile_name: str = "standaard"
    ) -> None:
        """Configure BrandKit with hero image and logo (fixture or generated)."""
        self._log("Seeding brandkit...")

        profile = self._get_profile(profile_name)
        brandkit = BrandKit.load(tenant)

        brandkit.color_accent = profile["color_accent"]
        brandkit.font_preset = profile["font_preset"]
        brandkit.app_title = profile["app_title"]
        brandkit.tagline = profile["tagline"]
        brandkit.hero_title = profile["hero_title"]
        brandkit.about_text = profile["about_text"]
        brandkit.about_heading = profile["about_heading"]
        brandkit.about_photo_caption = profile["about_photo_caption"]
        brandkit.show_logo_above_hero = True
        brandkit.packbon_footer_text = profile["packbon_footer"]
        brandkit.packbon_show_prices = True

        # Clear derived colors — derive_palette() calculates from accent
        brandkit.color_accent_light = None
        brandkit.color_text_accent = None
        brandkit.color_background = None
        brandkit.color_background_light = None
        brandkit.color_background_dark = None
        brandkit.color_text = None
        brandkit.color_text_light = None
        brandkit.color_border = None
        brandkit.color_border_light = None
        brandkit.color_text_button = None
        brandkit.color_button = None
        brandkit.color_button_hover = None

        # Clear private-data fields
        brandkit.whatsapp_number = ""
        brandkit.social_feed_url = ""

        if synthetic_images:
            for field, label, size in (
                (brandkit.hero_image, "hero", (1200, 600)),
                (brandkit.logo, "logo", (512, 512)),
            ):
                if not field:
                    content = synthetic_image(label, size)
                    field.save(content.name, content, save=False)
        else:
            # Hero image from fixture
            hero_path = SEED_IMAGES_DIR / "branding" / "hero.jpg"
            if hero_path.exists():
                content = ContentFile(hero_path.read_bytes(), name="hero.jpg")
                brandkit.hero_image.save(content.name, content, save=False)

            # Logo: use fixture image if specified, otherwise generate via Pillow
            logo_fixture = profile["logo_fixture"]
            if logo_fixture:
                logo_path = SEED_IMAGES_DIR / "branding" / logo_fixture
                if logo_path.exists():
                    content = ContentFile(logo_path.read_bytes(), name=logo_fixture)
                    brandkit.logo.save(content.name, content, save=False)
                    self._log(f"  Logo loaded from fixture: {logo_fixture}")
                else:
                    self._log(f"  WARNING: Logo fixture not found: {logo_path}")
            else:
                self._generate_logo(brandkit)

        brandkit.save()
        self._log(f"  BrandKit configured for {profile['app_title']}")

    @staticmethod
    def _generate_logo(brandkit: BrandKit) -> None:
        """Generate a simple logo: amber background (#B45309) with white text."""
        try:
            import io

            from PIL import Image, ImageDraw, ImageFont

            img = Image.new("RGB", (512, 512), "#B45309")
            draw = ImageDraw.Draw(img)

            # Try to use a decent font size, fall back to default
            font: ImageFont.FreeTypeFont | ImageFont.ImageFont
            try:
                font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 48)
            except OSError:
                font = ImageFont.load_default()

            text = "De Volle\nHalm"
            bbox = draw.textbbox((0, 0), text, font=font)
            text_w = bbox[2] - bbox[0]
            text_h = bbox[3] - bbox[1]
            x = (512 - text_w) // 2
            y = (512 - text_h) // 2
            draw.text((x, y), text, fill="#FFFFFF", font=font)

            buf = io.BytesIO()
            img.save(buf, format="PNG")
            buf.seek(0)

            content = ContentFile(buf.read(), name="logo_volle_halm.png")
            brandkit.logo.save(content.name, content, save=False)
        except ImportError:
            pass

    # ── Showcase cards ─────────────────────────────────────────────

    def _seed_showcase_cards(self, tenant: Tenant, *, synthetic_images: bool = False) -> None:
        """Create 4 showcase cards with images from fixtures."""
        self._log("Seeding showcase cards...")

        cards_data = [
            {
                "caption": "Desembrood",
                "quote": "Ons desembrood rijst 24 uur op een starter van 15 jaar oud.",
                "signature": "Team De Volle Halm",
                "image_file": "showcase-1.jpg",
            },
            {
                "caption": "De oven",
                "quote": "Elke ochtend om 4 uur gaat de oven aan. Dat ruik je.",
                "signature": "Bakker Jan",
                "image_file": "showcase-2.jpg",
            },
            {
                "caption": "Ambacht",
                "quote": "Geen kunstgrepen, geen haast. Gewoon goed brood.",
                "signature": "",
                "image_file": "showcase-3.jpg",
            },
            {
                "caption": "Seizoen",
                "quote": "Van speculaas in november tot paasbrood in april.",
                "signature": "Team De Volle Halm",
                "image_file": "showcase-4.jpg",
            },
        ]

        created = 0
        for i, data in enumerate(cards_data):
            if ShowcaseCard.objects.filter(tenant=tenant, caption=data["caption"]).exists():
                continue

            # Build image content (required field — must be set before save)
            if synthetic_images:
                image_content = synthetic_image(f"showcase-{i + 1}", (800, 600))
            else:
                img_path = SEED_IMAGES_DIR / "branding" / data["image_file"]
                if img_path.exists():
                    image_content = ContentFile(img_path.read_bytes(), name=data["image_file"])
                else:
                    image_content = self._placeholder_image(data["caption"])

            card = ShowcaseCard(
                tenant=tenant,
                caption=data["caption"],
                quote=data["quote"],
                signature=data["signature"],
                sort_order=i + 1,
                is_active=True,
            )
            card.image.save(image_content.name, image_content, save=False)
            card.save()
            created += 1

        self._log(f"  ShowcaseCards: {created} created, {len(cards_data) - created} existing")

    @staticmethod
    def _placeholder_image(label: str) -> ContentFile[bytes]:
        """Generate a minimal placeholder image for showcase cards when fixtures are missing."""
        import io

        from PIL import Image, ImageDraw

        img = Image.new("RGB", (800, 600), "#B45309")
        draw = ImageDraw.Draw(img)
        draw.text((20, 280), label, fill="#FFFFFF")
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85)
        buf.seek(0)
        safe_name = label.lower().replace(" ", "_")
        return ContentFile(buf.read(), name=f"{safe_name}.jpg")

    # ── Customer accounts ──────────────────────────────────────────

    def _seed_accounts(self, tenant: Tenant) -> None:
        """Create B2B CustomerAccounts for business customers."""
        self._log("Seeding customer accounts...")

        business_customers = Customer.objects.filter(
            tenant=tenant,
        ).exclude(
            company_name=""
        )[:5]

        created = 0
        for i, customer in enumerate(business_customers):
            if CustomerAccount.objects.filter(customer=customer, tenant=tenant).exists():
                continue

            # Create user with unusable password
            username = f"demo_b2b_{tenant.pk}_{customer.pk}"
            user = User.objects.create_user(
                username=username,
                email=customer.email,
            )
            user.set_unusable_password()
            user.save()

            # Reminder days: first 2 get a reminder day (Monday=0, Thursday=3)
            reminder_days: list[int] = []
            if i == 0:
                reminder_days = [0]  # Monday
            elif i == 1:
                reminder_days = [3]  # Thursday

            CustomerAccount.objects.create(
                user=user,
                customer=customer,
                tenant=tenant,
                is_active=True,
                allows_on_account=True,
                payment_term_days=30,
                reminder_days=reminder_days,
            )
            created += 1

        self._log(f"  CustomerAccounts: {created} created")

    # ── Alerts ─────────────────────────────────────────────────────

    def _seed_alerts(self, tenant: Tenant) -> None:
        """Create 2 unread recipe_changed alerts."""
        self._log("Seeding alerts...")

        if Alert.objects.filter(tenant=tenant, alert_type="recipe_changed").exists():
            self._log("  Alerts: 0 created (already exist)")
            return

        # Pick 2 recipes linked to products (FK is Product→Recipe, reverse is "products")
        recipes = Recipe.objects.filter(tenant=tenant, products__isnull=False).distinct()[:2]

        created = 0
        for recipe in recipes:
            Alert.objects.create(
                tenant=tenant,
                alert_type="recipe_changed",
                title=f"Recept gewijzigd: {recipe.name}",
                message=f"Het recept '{recipe.name}' is gewijzigd. Controleer de kostprijs.",
                link=f"/recepten/{recipe.pk}/",
                is_read=False,
                related_object_type="recipe",
                related_object_id=recipe.pk,
            )
            created += 1

        self._log(f"  Alerts: {created} created")

    # ── Inbox diversity ────────────────────────────────────────────

    def _seed_inbox_diversity(self, tenant: Tenant) -> None:
        """Add inbox diversity to recent orders: unseen, unplanned, failed payments, open invoices."""
        self._log("Seeding inbox diversity...")

        now = timezone.now()
        recent_orders = list(
            Order.objects.filter(
                tenant=tenant,
                order_number__startswith="DEMO-",
                order_date__gte=now - timedelta(days=2),
            ).order_by("-order_date", "-pk")
        )

        if len(recent_orders) < 6:
            self._log("  Not enough recent orders for inbox diversity")
            return

        updates: list[Order] = []

        # 2-3 orders with is_seen=False (type "Nieuw")
        for order in recent_orders[:3]:
            order.is_seen = False
            updates.append(order)

        # 1-2 delivery orders with production_date=None (type "Inplannen")
        delivery_orders = [o for o in recent_orders if o.fulfilment_type == "delivery"]
        for order in delivery_orders[:2]:
            order.production_date = None
            if order not in updates:
                updates.append(order)

        # 1-2 orders with status="failed" + payment_failed_at (type "Betaling open")
        pending_orders = [o for o in recent_orders if o.status == "pending"]
        for order in pending_orders[:2]:
            order.status = "failed"
            order.payment_failed_at = timezone.now() - timedelta(hours=random.randint(2, 12))
            if order not in updates:
                updates.append(order)

        # 1-2 on_account orders with invoice_status="open" (type "Factuur open")
        on_account_orders = [
            o
            for o in recent_orders
            if o.payment_method == "on_account" and o not in pending_orders[:2]
        ]
        for order in on_account_orders[:2]:
            order.invoice_status = "open"
            if order not in updates:
                updates.append(order)

        # Bulk update
        if updates:
            Order.objects.bulk_update(
                updates,
                ["is_seen", "production_date", "status", "payment_failed_at", "invoice_status"],
                batch_size=100,
            )

        self._log(f"  Inbox diversity: {len(updates)} orders updated")

    def _dry_run_report(
        self, tenant: Tenant, *, clear: bool, no_seed: bool, profile_name: str = "standaard"
    ) -> None:
        """Toon de voorgenomen acties zonder database- of opslagmutaties."""
        if clear:
            self._log(f"Proefmodus: zou wissen voor demo-tenant {tenant.pk}.")
        if no_seed:
            return
        parent_count = sum(len(prods) for prods in _PRODUCTS.values())
        variant_count = sum(len(vs) for vs in _VARIANTS.values())
        option_count = sum(len(o["slugs"]) for o in _OPTIONS)

        self._log(f"Proefmodus: profiel {profile_name}; zou aanmaken:")
        self._log(f"  {len(_CATEGORIES)} categories")
        self._log(f"  {parent_count} parent products")
        self._log(f"  {variant_count} child variants")
        self._log(f"  {parent_count + variant_count} product prices")
        self._log(f"  {option_count} product options")

    def _ensure_vat_categories(self, tenant: Tenant) -> VatCategory:
        """Ensure laag, hoog, vrijgesteld VatCategories exist for tenant."""
        vat_laag, created = VatCategory.objects.get_or_create(
            tenant=tenant,
            slug="laag",
            defaults={"name": "Laag", "rate": Decimal("0.0900")},
        )
        if created:
            self._log("  VatCategory 'Laag 9%': created")
        _, created = VatCategory.objects.get_or_create(
            tenant=tenant,
            slug="hoog",
            defaults={"name": "Hoog", "rate": Decimal("0.2100")},
        )
        if created:
            self._log("  VatCategory 'Hoog 21%': created")
        _, created = VatCategory.objects.get_or_create(
            tenant=tenant,
            slug="vrijgesteld",
            defaults={"name": "Vrijgesteld", "rate": Decimal("0.0000")},
        )
        if created:
            self._log("  VatCategory 'Vrijgesteld 0%': created")
        return vat_laag

    def _ensure_price_category(self, tenant: Tenant) -> PriceCategory:
        """Ensure the retail price category exists for the tenant."""
        retail, created = PriceCategory.objects.get_or_create(
            tenant=tenant,
            slug="retail",
            defaults={"name": "Particulier", "display_incl_vat": True, "is_default": True},
        )
        if created:
            self._log("  PriceCategory 'Particulier': created")
        return retail

    def _ensure_wholesale_category(self, tenant: Tenant) -> PriceCategory:
        """Ensure the wholesale (B2B) price category exists for the tenant."""
        wholesale, created = PriceCategory.objects.get_or_create(
            tenant=tenant,
            slug="wholesale",
            defaults={
                "name": "Groothandel",
                "display_incl_vat": False,
                "display_order": 10,
            },
        )
        if created:
            self._log("  PriceCategory 'Groothandel': created")
        return wholesale

    def _seed_customers(
        self,
        tenant: Tenant,
        retail: PriceCategory,
        wholesale: PriceCategory,
    ) -> None:
        """Seed 20 retail + 5 business demo customers with addresses."""
        self._log("Seeding customers...")

        created_count = 0
        for cust_def in _RETAIL_CUSTOMERS:
            first, last = cust_def["name"].split(" ", 1)
            email = f"{first.lower()}.{last.lower().replace(' ', '')}@example.com"
            customer, created = Customer.objects.get_or_create(
                tenant=tenant,
                email=email,
                defaults={
                    "name": cust_def["name"],
                    "phone": cust_def["phone"],
                    "price_category": retail,
                },
            )
            if created:
                created_count += 1
            Address.objects.get_or_create(
                customer=customer,
                kind=Address.KIND_BILLING,
                defaults={
                    "first_name": first,
                    "last_name": last,
                    "address_1": cust_def["address"],
                    "postcode": cust_def["postcode"],
                    "city": cust_def["city"],
                    "country": "NL",
                },
            )

        for cust_def in _BUSINESS_CUSTOMERS:
            first, last = cust_def["name"].split(" ", 1)
            email = f"{first.lower()}.{last.lower().replace(' ', '')}@example.com"
            customer, created = Customer.objects.get_or_create(
                tenant=tenant,
                email=email,
                defaults={
                    "name": cust_def["name"],
                    "phone": cust_def["phone"],
                    "company_name": cust_def["company_name"],
                    "note": cust_def["note"],
                    "price_category": wholesale,
                },
            )
            if created:
                created_count += 1
            Address.objects.get_or_create(
                customer=customer,
                kind=Address.KIND_BILLING,
                defaults={
                    "first_name": first,
                    "last_name": last,
                    "company": cust_def["company_name"],
                    "address_1": cust_def["address"],
                    "postcode": cust_def["postcode"],
                    "city": cust_def["city"],
                    "country": "NL",
                },
            )

        self._log(f"  Customers: {created_count} created, {25 - created_count} existing")

    def _seed_locations(self, tenant: Tenant) -> None:
        """Seed 4 pickup locations for the demo tenant."""
        self._log("Seeding pickup locations...")

        created_count = 0
        for loc_def in _PICKUP_LOCATIONS:
            _, created = PickupLocation.objects.get_or_create(
                tenant=tenant,
                name=loc_def["name"],
                defaults={
                    "type": loc_def["type"],
                    "address": loc_def["address"],
                    "phone": loc_def["phone"],
                    "opening_hours": loc_def["opening_hours"],
                    "opening_schedule": loc_def["opening_schedule"],
                },
            )
            if created:
                created_count += 1

        self._log(f"  Locations: {created_count} created, {4 - created_count} existing")

    def _seed_orders(self, tenant: Tenant) -> None:
        """Generate ~1500-2500 orders spread over 18 months with realistic patterns."""
        from core.demo_utils import (
            build_demo_order_context,
            filter_seasonal_products,
            generate_demo_order,
        )

        # Idempotency: skip if demo orders already exist
        if Order.objects.filter(tenant=tenant, order_number__startswith="DEMO-").exists():
            existing = Order.objects.filter(tenant=tenant, order_number__startswith="DEMO-").count()
            self._log(f"  Orders: 0 created, {existing} existing")
            return

        random.seed(42)
        self._log("Seeding orders...")

        ctx = build_demo_order_context(
            tenant, _PRODUCTS, _OPTIONS, _CATEGORY_WEIGHTS, _SEASONAL_MONTHS
        )

        # ── Date range ───────────────────────────────────────────
        today = date.today()
        start_date = today - timedelta(days=int(18 * 30.44))  # ~18 months
        total_days = (today - start_date).days

        # ── Generate orders per day ──────────────────────────────
        all_orders: list[Order] = []
        order_lines_data: list[list[OrderLine]] = []
        order_statuses: list[str] = []
        seq = 0

        for day_offset in range(total_days + 1):
            current_date = start_date + timedelta(days=day_offset)
            weekday = current_date.isoweekday()  # 1=mon, 7=sun

            # ── Volume calculation ───────────────────────────────
            progress = day_offset / max(total_days - 1, 1)
            base = 2.0 + progress * 5.0  # grow from 2 to 7

            # Weekday factor
            if weekday == 6:  # Saturday
                day_factor = 1.3
            elif weekday == 7:  # Sunday
                day_factor = 0.3
            else:
                day_factor = 1.0

            # Season factor
            month = current_date.month
            if month in (12, 4):
                season_factor = 1.3
            elif month in (7, 8):
                season_factor = 0.8
            else:
                season_factor = 1.0

            volume = base * day_factor * season_factor
            # Add ±30% random variation
            volume *= 0.7 + random.random() * 0.6
            num_orders = max(1, round(volume))

            # ── Filter products available this month ─────────────
            available_pool, available_weights = filter_seasonal_products(
                ctx.product_pool, ctx.pool_weights, month, ctx.seasonal_months
            )

            for _ in range(num_orders):
                seq += 1

                # ── Status based on days ago - simulate a well-run bakery ──
                days_ago = (today - current_date).days
                if days_ago > 14:
                    # Older than 2 weeks: all done
                    status = "completed" if random.random() < 0.97 else "cancelled"
                elif days_ago > 3:
                    # 4-14 days ago: nearly all completed
                    r = random.random()
                    if r < 0.92:
                        status = "completed"
                    elif r < 0.97:
                        status = "cancelled"
                    else:
                        status = "ready"
                elif days_ago > 1:
                    # 2-3 days ago: mostly completed, some still in progress
                    r = random.random()
                    if r < 0.70:
                        status = "completed"
                    elif r < 0.75:
                        status = "cancelled"
                    elif r < 0.90:
                        status = "processing"
                    else:
                        status = "ready"
                elif days_ago == 1:
                    # Yesterday: mix of ready/completed, some still processing
                    r = random.random()
                    if r < 0.40:
                        status = "completed"
                    elif r < 0.43:
                        status = "cancelled"
                    elif r < 0.65:
                        status = "processing"
                    elif r < 0.95:
                        status = "ready"
                    else:
                        status = "pending"
                else:  # vandaag
                    r = random.random()
                    if r < 0.50:
                        status = "pending"
                    elif r < 0.80:
                        status = "processing"
                    else:
                        status = "ready"

                result = generate_demo_order(
                    ctx, current_date, seq, status, available_pool, available_weights
                )
                if result is None:
                    continue

                order, lines = result
                all_orders.append(order)
                order_lines_data.append(lines)
                order_statuses.append(order.status)

        # ── Bulk create orders ───────────────────────────────────
        Order.objects.bulk_create(all_orders, batch_size=500)

        # ── Bulk create order lines (set FK after orders have PKs) ─
        all_lines: list[OrderLine] = []
        for order, lines in zip(all_orders, order_lines_data, strict=False):
            for line in lines:
                line.order = order
                all_lines.append(line)
        OrderLine.objects.bulk_create(all_lines, batch_size=1000)

        # ── Bulk create status logs ──────────────────────────────
        all_logs: list[OrderStatusLog] = []
        for order, status in zip(all_orders, order_statuses, strict=False):
            # Every order: created entry
            all_logs.append(
                OrderStatusLog(
                    order=order,
                    old_status="",
                    new_status="pending",
                    via="webshop",
                )
            )
            # Completed orders: extra transition
            if status == "completed":
                intermediate = "processing" if random.random() < 0.5 else "pending"
                all_logs.append(
                    OrderStatusLog(
                        order=order,
                        old_status=intermediate,
                        new_status="completed",
                        via="backoffice",
                    )
                )
            elif status == "cancelled":
                all_logs.append(
                    OrderStatusLog(
                        order=order,
                        old_status="pending",
                        new_status="cancelled",
                        via="backoffice",
                        reason="Klant geannuleerd",
                    )
                )
            elif status in ("processing", "ready_pickup", "ready_shipping"):
                all_logs.append(
                    OrderStatusLog(
                        order=order,
                        old_status="pending",
                        new_status=status,
                        via="backoffice",
                    )
                )
        OrderStatusLog.objects.bulk_create(all_logs, batch_size=1000)

        self._log(
            f"  {len(all_orders)} orders, {len(all_lines)} lines, " f"{len(all_logs)} status logs"
        )

    def _seed_invoices(self, tenant: Tenant) -> None:
        """Create invoices for ~30% of completed orders via invoice_service."""
        from orders.services.invoice_service import create_invoice_for_order

        # Idempotency: skip if invoices already exist
        if Invoice.objects.filter(tenant=tenant).exists():
            existing = Invoice.objects.filter(tenant=tenant).count()
            self._log(f"  Invoices: 0 created, {existing} existing")
            return

        # Ensure tenant has required fields for invoice validation
        changed = False
        if not tenant.kvk_number:
            tenant.kvk_number = "12345678"
            changed = True
        if not tenant.btw_number:
            tenant.btw_number = "NL123456789B01"
            changed = True
        if not tenant.iban:
            tenant.iban = "NL91ABNA0417164300"
            changed = True
        if changed:
            tenant.save(update_fields=["kvk_number", "btw_number", "iban"])

        random.seed(42)
        self._log("Seeding invoices...")

        completed_orders = list(
            Order.objects.filter(tenant=tenant, status="completed")
            .select_related("customer")
            .order_by("pickup_date")
        )

        sample_size = max(1, round(len(completed_orders) * 0.30))
        selected = random.sample(completed_orders, sample_size)

        created_count = 0
        for order in selected:
            try:
                create_invoice_for_order(order, tenant)
                created_count += 1
            except Exception:  # noqa: S112
                # Skip orders that fail validation (e.g. missing data)
                continue

        self._log(f"  Invoices: {created_count} created")

    def _seed_b2b_orders(self, tenant: Tenant) -> None:
        """Create explicit on-account orders for 'Restaurant Het Ambacht' without invoices.

        These orders make the 'Genereer facturen' verzamelfactuur flow visible
        in the demo environment.
        """
        b2b_prefix = "B2B-"

        # Idempotency: skip if B2B demo orders already exist
        if Order.objects.filter(tenant=tenant, order_number__startswith=b2b_prefix).exists():
            existing = Order.objects.filter(
                tenant=tenant, order_number__startswith=b2b_prefix
            ).count()
            self._log(f"  B2B orders: 0 created, {existing} existing")
            return

        self._log("Seeding B2B on-account orders...")

        # Find "Restaurant Het Ambacht" customer
        customer = (
            Customer.objects.filter(tenant=tenant, company_name="Restaurant Het Ambacht")
            .select_related("price_category")
            .first()
        )
        if not customer:
            self._log("  B2B orders: skipped (customer 'Restaurant Het Ambacht' not found)")
            return

        # B2B = excl-prijzen (display_incl_vat=False), maar lees het van de categorie.
        incl_mode = bool(customer.price_category and customer.price_category.display_incl_vat)

        # Get billing address
        addr = Address.objects.filter(customer=customer, kind=Address.KIND_BILLING).first()

        # Get a pickup location
        location = PickupLocation.objects.filter(tenant=tenant, is_active=True).first()

        # Get products for order lines
        products = list(Product.objects.filter(tenant=tenant, is_active=True).order_by("sku")[:20])
        if not products:
            self._log("  B2B orders: skipped (no products found)")
            return

        # Build price lookup (retail prices)
        retail_cat = PriceCategory.objects.filter(tenant=tenant, slug="retail").first()
        prices: dict[int, Decimal] = {}
        if retail_cat:
            for pp in ProductPrice.objects.filter(product__in=products, category=retail_cat):
                prices[pp.product_id] = pp.price

        tax_rate = Decimal("0.0900")

        today = date.today()
        order_defs: list[dict[str, Any]] = [
            {
                "number": f"{b2b_prefix}0001",
                "pickup_date": today - timedelta(days=14),
                "lines": [
                    ("Desembrood", 5),
                    ("Baguette", 10),
                    ("Croissant", 8),
                ],
            },
            {
                "number": f"{b2b_prefix}0002",
                "pickup_date": today - timedelta(days=10),
                "lines": [
                    ("Volkorenbrood", 4),
                    ("Focaccia rozemarijn", 3),
                    ("Appeltaart", 1),
                ],
            },
            {
                "number": f"{b2b_prefix}0003",
                "pickup_date": today - timedelta(days=7),
                "lines": [
                    ("Speltbrood", 3),
                    ("Ciabatta", 6),
                    ("Tompouce", 12),
                ],
            },
            {
                "number": f"{b2b_prefix}0004",
                "pickup_date": today - timedelta(days=3),
                "lines": [
                    ("Desembrood", 4),
                    ("Roggebrood", 3),
                    ("Tijgerbrood", 2),
                    ("Baguette", 8),
                ],
            },
        ]

        # Build product lookup by name
        product_by_name: dict[str, Product] = {p.name: p for p in products}

        from core.demo_utils import demo_line_totals
        from pricing.utils import price_excl_to_incl
        from pricing.vat import compute_totals

        created_orders = 0
        created_lines = 0
        for order_def in order_defs:
            # Build lines first to compute totals
            lines: list[OrderLine] = []

            for product_name, qty in order_def["lines"]:
                product = product_by_name.get(product_name)
                if not product:
                    continue
                unit_price = prices.get(product.pk, Decimal("0.00"))
                if unit_price == Decimal("0.00"):
                    continue

                total_price, line_tax = demo_line_totals(
                    unit_price, qty, tax_rate, prices_include_vat=incl_mode
                )

                lines.append(
                    OrderLine(
                        product=product,
                        quantity=qty,
                        unit_price=unit_price,
                        unit_price_incl=(
                            price_excl_to_incl(unit_price, tax_rate) if incl_mode else None
                        ),
                        total_price=total_price,
                        total_tax=line_tax,
                        tax_rate=tax_rate,
                    )
                )

            if not lines:
                continue

            # Order-totalen per tarief via de centrale module, in de stand van de klant.
            vat_lines = [
                (
                    (
                        (ol.total_price + (ol.total_tax or Decimal("0.00")))
                        if incl_mode
                        else ol.total_price
                    ),
                    tax_rate,
                )
                for ol in lines
            ]
            _, order_tax, order_total = compute_totals(vat_lines, prices_include_vat=incl_mode)

            pickup_date = order_def["pickup_date"]
            order_dt = timezone.make_aware(
                datetime(
                    pickup_date.year,
                    pickup_date.month,
                    pickup_date.day,
                    8,
                    30,
                )
            )

            order = Order.objects.create(
                tenant=tenant,
                order_number=order_def["number"],
                customer=customer,
                pickup_date=pickup_date,
                pickup_location=location,
                status="completed",
                payment_method="on_account",
                invoice_status="",
                order_date=order_dt,
                total=order_total,
                total_tax=order_tax,
                fulfilment_type="pickup",
                production_date=pickup_date - timedelta(days=1),
                is_seen=True,
                billing_company=customer.company_name,
                billing_name=customer.name,
                billing_email=customer.email,
                billing_phone=customer.phone,
                billing_address_1=addr.address_1 if addr else "",
                billing_postcode=addr.postcode if addr else "",
                billing_city=addr.city if addr else "",
                billing_country=addr.country if addr else "",
                billing_vat_id=customer.vat_id,
                billing_kvk_number=customer.kvk_number,
            )

            for line in lines:
                line.order = order
            OrderLine.objects.bulk_create(lines)

            # Add status logs
            OrderStatusLog.objects.create(
                order=order, old_status="", new_status="pending", via="webshop"
            )
            OrderStatusLog.objects.create(
                order=order,
                old_status="processing",
                new_status="completed",
                via="backoffice",
            )

            created_orders += 1
            created_lines += len(lines)

        self._log(f"  B2B orders: {created_orders} orders, {created_lines} lines")

    def _seed_production(self, tenant: Tenant) -> None:
        """Create production batches and stock production for the past 4 weeks."""
        # Idempotency
        locations = list(PickupLocation.objects.filter(tenant=tenant, is_active=True))
        if not locations:
            return

        if ProductionBatch.objects.filter(pickup_location__in=locations).exists():
            existing = ProductionBatch.objects.filter(pickup_location__in=locations).count()
            self._log(f"  Production: 0 batches created, {existing} existing")
            return

        random.seed(42)
        self._log("Seeding production data...")

        today = date.today()
        start_date = today - timedelta(days=28)
        one_week_ago = today - timedelta(days=7)

        # Collect ordered quantities per (pickup_date, product_id)
        recent_orders = Order.objects.filter(
            tenant=tenant,
            pickup_date__gte=start_date,
            pickup_date__lt=today,
        )
        ordered_qty: dict[tuple[date, int], int] = {}
        for line in OrderLine.objects.filter(order__in=recent_orders).select_related("order"):
            if line.order.pickup_date is None:
                continue
            if line.product_id is None:
                continue  # vrije regel: geen product om per (datum, product) te aggregeren
            key = (line.order.pickup_date, line.product_id)
            ordered_qty[key] = ordered_qty.get(key, 0) + line.quantity

        batch_count = 0
        stock_records: list[StockProduction] = []

        for day_offset in range(28):
            current_date = start_date + timedelta(days=day_offset)
            is_old = current_date < one_week_ago

            for location in locations:
                batch, created = ProductionBatch.objects.get_or_create(
                    tenant=tenant,
                    pickup_date=current_date,
                    pickup_location=location,
                    defaults={
                        "is_locked": is_old,
                        "locked_at": timezone.now() if is_old else None,
                    },
                )
                if created:
                    batch_count += 1

                # StockProduction: products ordered on this date + buffer
                day_products: dict[int, int] = {}
                for (d, pid), qty in ordered_qty.items():
                    if d == current_date:
                        day_products[pid] = qty

                for product_id, qty in day_products.items():
                    buffer = random.uniform(0.10, 0.30)
                    stock_qty = max(1, round(qty * (1 + buffer)))
                    stock_records.append(
                        StockProduction(
                            tenant=tenant,
                            product_id=product_id,
                            production_date=current_date,
                            quantity=stock_qty,
                        )
                    )

        # Deduplicate stock records by (product, production_date)
        seen_stock: set[str] = set()
        unique_records: list[StockProduction] = []
        for rec in stock_records:
            dedup_key = f"{rec.product_id}:{rec.production_date}"
            if dedup_key not in seen_stock:
                seen_stock.add(dedup_key)
                unique_records.append(rec)

        StockProduction.objects.bulk_create(unique_records, batch_size=500, ignore_conflicts=True)

        self._log(f"  Production: {batch_count} batches, {len(unique_records)} stock records")

    def _seed_ratings(self, tenant: Tenant) -> None:
        """Create product ratings for ~20% of completed orders."""
        # Idempotency
        if ProductRating.objects.filter(order__tenant=tenant).exists():
            existing = ProductRating.objects.filter(order__tenant=tenant).count()
            self._log(f"  Ratings: 0 created, {existing} existing")
            return

        random.seed(42)
        self._log("Seeding ratings...")

        completed_orders = list(
            Order.objects.filter(tenant=tenant, status="completed")
            .prefetch_related("lines__product")
            .select_related("customer")
        )

        sample_size = max(1, round(len(completed_orders) * 0.20))
        selected = random.sample(completed_orders, sample_size)

        # Weighted star distribution: 10% 1-2, 30% 3, 60% 4-5
        star_pool = [1, 2] * 5 + [3] * 30 + [4, 5] * 30

        ratings: list[ProductRating] = []
        seen: set[tuple[int, int]] = set()

        for order in selected:
            products = [line.product for line in order.lines.all() if line.product is not None]
            if not products:
                continue

            num_ratings = min(random.randint(1, 3), len(products))
            rated_products = random.sample(products, num_ratings)

            for product in rated_products:
                key = (product.pk, order.pk)
                if key in seen:
                    continue
                seen.add(key)
                ratings.append(
                    ProductRating(
                        product=product,
                        order=order,
                        customer=order.customer,
                        stars=random.choice(star_pool),
                    )
                )

        ProductRating.objects.bulk_create(ratings, batch_size=500, ignore_conflicts=True)
        self._log(f"  Ratings: {len(ratings)} created")

    def _seed_categories(self, tenant: Tenant) -> dict[str, ProductCategory]:
        """Seed the 5 product categories."""
        self._log("Seeding categories...")

        categories: dict[str, ProductCategory] = {}
        for cat_def in _CATEGORIES:
            cat, created = ProductCategory.objects.get_or_create(
                tenant=tenant,
                slug=cat_def["slug"],
                defaults={
                    "name": cat_def["name"],
                    "show_in_pos": True,
                    "display_order": cat_def["display_order"],
                },
            )
            categories[cat_def["slug"]] = cat
            status = "created" if created else "exists"
            self._log(f"  {cat_def['name']}: {status}")

        return categories

    def _seed_products(
        self,
        tenant: Tenant,
        categories: dict[str, ProductCategory],
        vat: VatCategory,
        retail: PriceCategory,
        *,
        skip_images: bool,
        synthetic_images: bool = False,
    ) -> None:
        """Seed parent products, child variants, prices, and options."""
        self._log("Seeding products...")

        # Badge distribution for visual variety
        badge_pool = ["none"] * 85 + ["new"] * 10 + ["stock"] * 5

        parent_count = 0
        variant_count = 0
        # slug → Product, used for option assignment
        slug_to_product: dict[str, Product] = {}

        for cat_slug, product_list in _PRODUCTS.items():
            category = categories[cat_slug]
            prefix = _SKU_PREFIX[cat_slug]

            for idx, prod_def in enumerate(product_list, start=1):
                sku = f"{prefix}-{idx:03d}"
                slug: str = prod_def["slug"]

                # Randomised badge & rating
                badge = random.choice(badge_pool)
                rating_score = (
                    Decimal(str(round(random.uniform(3.5, 5.0), 1)))
                    if random.random() < 0.7
                    else None
                )
                rating_count = random.randint(3, 50) if rating_score else 0

                product, created = Product.objects.get_or_create(
                    tenant=tenant,
                    sku=sku,
                    defaults={
                        "name": prod_def["name"],
                        "description": prod_def.get("description", ""),
                        "vat_category": vat,
                        "weight_grams": prod_def["weight"],
                        "is_active": True,
                        "badge_type": badge,
                        "rating_score": rating_score,
                        "rating_count": rating_count,
                    },
                )

                if created:
                    parent_count += 1
                    if not skip_images:
                        self._copy_seed_image(slug, product, synthetic_images=synthetic_images)

                product.categories.add(category)
                slug_to_product[slug] = product

                # Retail price
                ProductPrice.objects.get_or_create(
                    product=product,
                    category=retail,
                    defaults={"price": Decimal(prod_def["price"])},
                )

                # Child variants
                if slug in _VARIANTS:
                    for var_name, var_suffix, var_price, var_weight in _VARIANTS[slug]:
                        var_sku = f"{sku}{var_suffix}"
                        child, child_created = Product.objects.get_or_create(
                            tenant=tenant,
                            sku=var_sku,
                            defaults={
                                "name": f"{prod_def['name']} ({var_name.lower()})",
                                "parent": product,
                                "variant_name": var_name,
                                "vat_category": vat,
                                "weight_grams": var_weight,
                                "is_active": True,
                            },
                        )
                        if child_created:
                            variant_count += 1
                        # Children inherit categories from parent
                        child.categories.add(category)
                        ProductPrice.objects.get_or_create(
                            product=child,
                            category=retail,
                            defaults={"price": Decimal(var_price)},
                        )

        # Product options
        option_count = 0
        for opt_def in _OPTIONS:
            for slug in opt_def["slugs"]:
                opt_product = slug_to_product.get(slug)
                if opt_product is None:
                    continue
                _, created = ProductOption.objects.get_or_create(
                    product=opt_product,
                    name=opt_def["name"],
                    defaults={
                        "price_adjustment": Decimal(opt_def["price_adjustment"]),
                    },
                )
                if created:
                    option_count += 1

        self._log(f"  {parent_count} parents, {variant_count} variants, {option_count} options")

    def _copy_seed_image(
        self, slug: str, product: Product, *, synthetic_images: bool = False
    ) -> None:
        """Copy a seed image from fixtures to the product's image field."""
        if synthetic_images:
            content = synthetic_image("product", (800, 800))
            product.image.save(content.name, content, save=True)
            return
        src = SEED_IMAGES_DIR / f"{slug}.jpg"
        if src.exists():
            content = ContentFile(src.read_bytes(), name=f"{slug}.jpg")
            product.image.save(content.name, content, save=True)
            return

        # Fallback: generate a Pillow placeholder
        self._generate_placeholder(product)

    @staticmethod
    def _generate_placeholder(product: Product) -> None:
        """Generate a minimal placeholder image when no seed image is available."""
        try:
            import io

            from PIL import Image, ImageDraw

            img = Image.new("RGB", (600, 450), "#c4956a")
            draw = ImageDraw.Draw(img)
            draw.text((20, 200), product.name, fill="#3d3929")

            buf = io.BytesIO()
            img.save(buf, format="WEBP", quality=85)
            buf.seek(0)

            safe_name = product.name.lower().replace(" ", "_")
            content = ContentFile(buf.read(), name=f"{safe_name}.webp")
            product.image.save(content.name, content, save=True)
        except ImportError:
            pass

    # ── Recipe seeding ─────────────────────────────────────────────

    def _seed_recipes(self, tenant: Tenant) -> None:
        """Seed recipes with ingredients, allergens, and product linkage."""
        self._log("Seeding recipes...")

        # 1. Ensure standard ingredients + recipe categories exist
        ingredients = self._ensure_ingredients(tenant)
        recipe_cats = self._ensure_recipe_categories(tenant)

        # 2. Set allergens on ingredients
        self._set_ingredient_allergens(tenant)

        # 3. Build slug→product lookup for linking
        slug_to_product = self._build_slug_to_product(tenant)

        # 4. Create voordeeg recipes first (needed by composed recipes)
        recipe_lookup: dict[str, Recipe] = {}
        for rdef in _VOORDEEG_RECIPES:
            recipe = self._create_recipe(tenant, rdef, ingredients, recipe_cats)
            recipe_lookup[rdef["name"]] = recipe

        # 5. Create standalone recipes and link to products
        for rdef in _STANDALONE_RECIPES:
            recipe = self._create_recipe(tenant, rdef, ingredients, recipe_cats)
            recipe_lookup[rdef["name"]] = recipe
            product_slug = rdef.get("product_slug")
            if product_slug and product_slug in slug_to_product:
                self._link_product_to_recipe(slug_to_product[product_slug], recipe)

        # 6. Create composed recipes
        for rdef in _COMPOSED_RECIPES:
            # Altijd een hoeveelheid: een koppeling zonder telde het hele voordeeg bovenop de
            # batch en gaf het scherm iets anders dan productie (ADR-0027).
            child_recipe = recipe_lookup.get(rdef["child_recipe"])
            koppels = (
                [
                    GewenstKoppel(
                        child_recipe_id=child_recipe.pk,
                        role=rdef["child_role"],
                        is_main_dough_ingredient=True,
                        percentage=rdef["child_percentage"],
                    )
                ]
                if child_recipe
                else []
            )
            recipe = self._create_recipe(tenant, rdef, ingredients, recipe_cats, koppels)
            recipe_lookup[rdef["name"]] = recipe
            # Link to product (Desembrood already linked, Pain de campagne needs it)
            product_slug = rdef.get("product_slug")
            if product_slug and product_slug in slug_to_product:
                product = slug_to_product[product_slug]
                # Only link if not already linked to a recipe
                if product.recipe is None:
                    self._link_product_to_recipe(product, recipe)

        # 7. Translate allergens to all products
        self._sync_product_allergens(tenant, slug_to_product)

        recipe_count = Recipe.objects.filter(tenant=tenant).count()
        self._log(f"  {recipe_count} recipes seeded with allergen sync complete")

    def _ensure_ingredients(self, tenant: Tenant) -> dict[str, Ingredient]:
        """Ensure standard + extra ingredients exist. Returns name→Ingredient lookup."""
        # Standard seed ingredients
        for name, category, allergens in SEED_INGREDIENTS:
            Ingredient.objects.get_or_create(
                tenant=tenant,
                name=name,
                defaults={"category": category, "allergens": allergens},
            )
        # Extra ingredients
        for name, category in _EXTRA_INGREDIENTS:
            Ingredient.objects.get_or_create(
                tenant=tenant,
                name=name,
                defaults={"category": category},
            )
        return {i.name: i for i in Ingredient.objects.filter(tenant=tenant)}

    def _ensure_recipe_categories(self, tenant: Tenant) -> dict[str, RecipeCategory]:
        """Ensure 6 standard recipe categories exist."""
        seed_recipe_categories(tenant)
        return {c.name: c for c in RecipeCategory.objects.filter(tenant=tenant)}

    def _set_ingredient_allergens(self, tenant: Tenant) -> None:
        """Set allergens and allergen_free on ingredients."""
        ingredients = Ingredient.objects.filter(tenant=tenant)
        for ing in ingredients:
            # Set allergens
            allergens = _INGREDIENT_ALLERGENS.get(ing.name)
            if allergens and ing.allergens != allergens:
                ing.allergens = allergens
                ing.save(update_fields=["allergens"])

            # Set allergen_free for ingredients known to have no allergens
            if ing.name in _ALLERGEN_FREE_INGREDIENTS and not ing.allergen_free:
                ing.allergen_free = True
                ing.save(update_fields=["allergen_free"])

    def _build_slug_to_product(self, tenant: Tenant) -> dict[str, Product]:
        """Build a slug→Product mapping from SKU-based products."""
        slug_to_product: dict[str, Product] = {}
        for _cat_slug, product_list in _PRODUCTS.items():
            for prod_def in product_list:
                slug: str = prod_def["slug"]
                try:
                    product = Product.objects.get(
                        tenant=tenant,
                        name=prod_def["name"],
                        parent__isnull=True,
                    )
                    slug_to_product[slug] = product
                except Product.DoesNotExist:
                    pass
        return slug_to_product

    def _create_recipe(
        self,
        tenant: Tenant,
        rdef: dict[str, Any],
        ingredients: dict[str, Ingredient],
        recipe_cats: dict[str, RecipeCategory],
        koppels: list[GewenstKoppel] | None = None,
    ) -> Recipe:
        """Create a recipe with its ingredients. Idempotent via get_or_create; een nieuw recept
        krijgt zijn regels en koppels via de vorm (R11c), een bestaand blijft zoals het is."""
        category = recipe_cats.get(rdef["category"])
        recipe, created = Recipe.objects.get_or_create(
            tenant=tenant,
            name=rdef["name"],
            defaults={
                "category": category,
                "final_weight": rdef.get("final_weight"),
                "input_mode": rdef["input_mode"],
            },
        )
        if created:
            regels = [
                GewensteRegel(
                    ingredient_id=ingredients[ing_name].pk,
                    percentage=percentage,
                    amount_grams=None,
                    input_mode=InputMode.PCT,
                    is_flour=is_flour,
                    display_order=idx,
                )
                for idx, (ing_name, percentage, is_flour) in enumerate(rdef.get("ingredients", []))
                if ing_name in ingredients
            ]
            zet_rijen_als_vorm(recipe, regels, koppels or [])
        return recipe

    @staticmethod
    def _link_product_to_recipe(product: Product, recipe: Recipe) -> None:
        """Link a product to a recipe and set recipe_synced_at."""
        product.recipe = recipe
        product.recipe_synced_at = recipe.updated_at
        product.save(update_fields=["recipe", "recipe_synced_at"])

    def _sync_product_allergens(
        self,
        tenant: Tenant,
        slug_to_product: dict[str, Product],
    ) -> None:
        """Sync allergens from recipes to products, and set manual allergens."""
        # Products WITH a recipe: derive allergens from recipe ingredients
        products_with_recipe = Product.objects.filter(
            tenant=tenant,
            recipe__isnull=False,
            parent__isnull=True,
        ).select_related("recipe")

        for product in products_with_recipe:
            assert product.recipe is not None
            allergen_codes: set[str] = set()
            ingredient_names: list[str] = []

            # Collect from own recipe ingredients
            recipe_ings = RecipeIngredient.objects.filter(
                recipe=product.recipe,
            ).select_related("ingredient")
            for ri in recipe_ings:
                ingredient_names.append(ri.ingredient.name)
                if ri.ingredient.allergens:
                    allergen_codes.update(ri.ingredient.allergens)

            # Also collect from child recipes (compositions)
            compositions = RecipeComposition.objects.filter(
                parent_recipe=product.recipe,
            ).select_related("child_recipe")
            for comp in compositions:
                child_ings = RecipeIngredient.objects.filter(
                    recipe=comp.child_recipe,
                ).select_related("ingredient")
                for ri in child_ings:
                    ingredient_names.append(ri.ingredient.name)
                    if ri.ingredient.allergens:
                        allergen_codes.update(ri.ingredient.allergens)

            product.allergens = sorted(allergen_codes)
            product.ingredients_text = self._build_ingredients_text(
                ingredient_names, allergen_codes
            )
            product.save(update_fields=["allergens", "ingredients_text"])

        # Products WITHOUT a recipe: set manual allergens
        for slug, (allergens, text) in _MANUAL_PRODUCT_ALLERGENS.items():
            manual_product = slug_to_product.get(slug)
            if manual_product and not manual_product.recipe:
                manual_product.allergens = allergens
                manual_product.ingredients_text = text
                manual_product.save(update_fields=["allergens", "ingredients_text"])

    @staticmethod
    def _build_ingredients_text(
        ingredient_names: list[str],
        allergen_codes: set[str],
    ) -> str:
        """Build EU 1169/2011 compliant ingredients text with allergens in CAPS."""
        from core.constants import EU_ALLERGEN_HINTS

        # Build a set of lowercase allergen hint words for quick lookup
        allergen_words: set[str] = set()
        for code in allergen_codes:
            hints = EU_ALLERGEN_HINTS.get(code, ())
            allergen_words.update(hints)

        # Deduplicate while preserving order
        seen: set[str] = set()
        unique_names: list[str] = []
        for name in ingredient_names:
            lower = name.lower()
            if lower not in seen:
                seen.add(lower)
                unique_names.append(name)

        parts: list[str] = []
        for name in unique_names:
            name_lower = name.lower()
            # Check if any allergen hint matches this ingredient name
            is_allergen = any(hint in name_lower for hint in allergen_words)
            if is_allergen:
                parts.append(name.upper())
            else:
                parts.append(name.lower())
        return ", ".join(parts)
