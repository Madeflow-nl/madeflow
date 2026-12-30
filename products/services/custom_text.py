"""Service voor tekst-op-product configuratie.

Deze service is het fail-closed vangnet uit ADR-0002 Regel 2: als een caller
de Serializer of Form overslaat (management command, bulk import, shell,
toekomstige code-paden), dan vuurt hier alsnog de business rule check.

De regel: een `custom_text_fee` mag alleen gezet zijn als `allows_custom_text`
True is. Een inconsistente combinatie is een harde fout, niet een impliciete
correctie.
"""

from __future__ import annotations

from decimal import Decimal

from products.models import Product


class CustomTextConfigError(ValueError):
    """Business rule violation: fee gezet zonder allows_custom_text."""


def configure_custom_text(
    product: Product,
    allows: bool,
    fee: Decimal | None,
) -> None:
    """Configureer tekst-op-product voor een product.

    Args:
        product: Het product dat gewijzigd wordt. Wordt in-place gesaved.
        allows: True als de klant een persoonlijke tekst mag invullen.
        fee: Optionele meerprijs. Mag alleen gezet zijn als allows True is.

    Raises:
        CustomTextConfigError: Als allows False is maar fee niet None.

    Valid inputs:
        - (False, None): feature uit
        - (True, None): feature aan, gratis
        - (True, Decimal): feature aan met meerprijs
    """
    if not allows and fee is not None:
        raise CustomTextConfigError(
            "custom_text_fee kan alleen gezet worden als allows_custom_text True is"
        )

    product.allows_custom_text = allows
    product.custom_text_fee = fee
    product.save(update_fields=["allows_custom_text", "custom_text_fee"])
