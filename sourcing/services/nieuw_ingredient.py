"""Service: een nieuw ingredient aanmaken vanuit de pakbon-review en meteen koppelen.

Een bewuste handmatige actie van de bakker (nooit automatische AI-aanmaak; dat blijft
verboden, zie het plan). Atomisch: het ingredient ontstaat, de regel koppelt, een aanwezig
stuks-voorraadprofiel (gewicht per stuk) zet meteen de inhoud + ``netto_gewicht_g`` voor via
dezelfde reken-bron als de edit-buitendeur, en de alias leert - alles samen of niets.
"""

from __future__ import annotations

from decimal import Decimal

from django.db import transaction
from django.utils.translation import gettext as _

from recipes.models import Ingredient
from recipes.services.ingredient_crud import create_ingredient
from recipes.services.recipe_import.units import to_grams
from sourcing.models import Leveringsregel
from sourcing.services.leveringsregel_edit import set_regel_inhoud
from sourcing.services.match import learn_alias


def maak_en_koppel_ingredient(
    regel: Leveringsregel,
    *,
    naam: str,
    is_organic: bool = False,
    gewicht_per_stuk_g: Decimal | None = None,
) -> Ingredient:
    """Maak een nieuw ingredient (tenant-scoped) en koppel de regel eraan, atomisch.

    Staat de regel in stuks (een niet-massa-eenheid) en is er een gewicht-per-stuk, dan
    wordt dat het inhoud-per-stuk profiel zodat ``30 stuks`` x ``60 g`` = ``1800 g`` netto
    in de massabalans telt (na bevestigen; de gate blijft). De pakbonregel zelf blijft
    ``30 stuks`` - de bonwaarheid gaat niet verloren.

    Het ingredient ontstaat via ``ingredient_crud.create_ingredient``, dezelfde deur als de
    kennisbank en de recept-paden, zodat het meteen categorie, allergeen-suggestie en
    NEVO-voedingswaarden krijgt. Eerder ontstond het hier kaal: een via de pakbon aangemaakte
    "Pindakaas" droeg dan geen pinda-allergeen, en dat is etiket-informatie.
    """
    # audit: geen gebruikersactie - de view (pakbon_regel_nieuw_ingredient) logt zelf.
    tenant = regel.levering.tenant
    with transaction.atomic():
        ingredient, extras = create_ingredient(
            tenant,
            naam.strip(),
            is_organic=is_organic,
            gewicht_per_stuk_g=gewicht_per_stuk_g,
        )
        if extras["existing"]:
            # Fail-closed vangnet (ADR-0002 regel 2): de buitendeur weigert een bestaande naam,
            # actief of gearchiveerd. Komen we hier tóch, dan zou koppelen betekenen dat
            # is_organic en gewicht_per_stuk_g stil in de prullenbak verdwijnen op een record
            # dat de bakker niet bedoelde. Liever luid stoppen.
            raise ValueError(
                _("'%(naam)s' bestaat al; koppel dat ingredient in plaats van een nieuw.")
                % {"naam": ingredient.name}
            )
        regel.ingredient = ingredient
        regel.save(update_fields=["ingredient"])
        eenheid_is_massa = (
            bool(regel.eenheid) and to_grams(Decimal("1"), regel.eenheid).grams is not None
        )
        if gewicht_per_stuk_g is not None and not eenheid_is_massa:
            set_regel_inhoud(
                regel,
                inhoud_per_stuk=gewicht_per_stuk_g,
                inhoud_eenheid="g",
                inkoopprijs=regel.inkoopprijs,
                prijs_soort=regel.prijs_soort,
                # Van de bon, niet van dit formulier: het nieuwe ingredient verandert
                # niets aan hoeveel stuks er in een colli zitten.
                stuks_per_colli=regel.stuks_per_colli,
                prijs_incl_btw=regel.prijs_incl_btw,
            )
        learn_alias(regel)
    return ingredient
