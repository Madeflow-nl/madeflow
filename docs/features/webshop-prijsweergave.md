# Prijsweergave op de webshop

## Wat het doet

Prijzen op de publieke webshop staan met twee decimalen op het scherm
(`EUR 4,75`, niet `EUR 4,750000`) en **inclusief btw** zodra de
prijscategorie zo staat ingesteld. Dat geldt voor de winkelrij, de
productpagina, de `og:price`-meta en de Product-JSON-LD: alle vier noemen
dezelfde cent.

## Waarom het bestaat

`ProductPrice.price` is een `DecimalField` met **zes** decimalen
(`products/models/pricing.py:228`). Dat is er met opzet: inkoopprijzen en
recept-berekeningen hebben die precisie nodig. Maar een prijs die zo uit de
database naar een template gaat, verschijnt letterlijk als `4,750000` op de
pagina van de klant.

Dat gebeurde op de homepage. `get_featured_products()` rondde alleen af in de
tak die btw optelt; kwam een product langs de andere tak, dan ging de rauwe
waarde door. Dat overkomt elk product zonder btw-categorie, en elke bakkerij
met een prijscategorie die exclusief btw toont.

**Tweede ronde, 23 okt 2026: de btw ontbrak op de productpagina.** De
btw-optelling zat alleen in `zet_weergaveprijzen()` (het pad van de winkelrij).
De servergerenderde productpagina riep `weergaveprijs(get_default_price())` aan,
en dat rondde alleen af. Bij Graanwinkel De Halm stond Tarwebloem Lennox daardoor op de
productpagina en in de Product-JSON-LD op **3,44** terwijl de winkel **3,75**
vraagt; Roggemeel 3,21 tegen 3,50, Speltbloem 4,36 tegen 4,75. Google en
AI-antwoorden publiceerden dus een prijs van ruim acht procent te laag. De bug
bleef onzichtbaar omdat de bestaande tests producten zonder btw-categorie
gebruiken, en dan rekenen beide takken hetzelfde uit.

De fix: één functie `winkelprijs()` beslist wat de bezoeker ziet, en die loopt
voor de omrekening en de afronding via `pricing/utils.py` (`price_excl_to_incl`
en `quantize_for_display`), de canon uit ADR-0006. `zet_weergaveprijzen()` en de
productpagina gaan er beide langs; `weergaveprijs()` is vervallen.

## Waar de code leeft

- `shop/services/homepage_service.py` → `winkelprijs(bedrag_excl, product,
  categorie)`. Elke plek die een prijs aan een template of aan markup geeft hoort
  hier langs. De btw-omrekening zelf staat in `pricing/utils.py` (ADR-0006), niet
  hier.
- Aanroepers: `zet_weergaveprijzen()` en daarmee `get_featured_products()`
  (homepage en thema-homepage), `pages/services_winkel.py` (de winkelblokken) en
  `shop/views/errors.py` (producten op de 404-pagina); en
  `shop/views/homepage.py` → `product_detail()` (productpagina, `og:price` en
  Product-JSON-LD).
- `shop/services/boeklink.py` → `_weergave()` doet hetzelfde voor de boeklink en
  gebruikt dezelfde canon uit `pricing/utils.py`. Die twee horen nog samen te
  komen; zie `docs/plans/…`.

## Hoe je het test

```
python manage.py test shop.tests_services_winkelprijs \
    shop.tests_productpagina_prijs_btw shop.tests
```

- `test_product_zonder_btw_categorie_wordt_alleen_afgerond` - de afrondings-kern.
- `test_categorie_die_incl_toont_telt_de_btw_erbij` - de kern van de tweede
  ronde: 3,440367 excl op 9% is de 3,75 die de klant betaalt.
- `test_jsonld_noemt_dezelfde_prijs_als_de_pagina` - de markup is wat Google en
  AI-antwoorden publiceren, dus die moet de winkelprijs noemen.
- `test_zakelijke_categorie_toont_prijs_exclusief_btw` - een categorie die excl
  toont hoort de btw er niet bij te rekenen.
- `test_geen_prijs_blijft_geen_prijs` - `None` mag geen `0,00` worden, anders
  lijkt een product zonder prijs gratis.
- `test_homepage_uses_retail_price` (in `shop/tests.py`) - bevat sinds de eerste
  fix ook `assertNotContains(response, "7,500000")`.

## Wat je hier niet moet doen

- **Niet** afronden met `|floatformat:2` in het template als oplossing. Dan is
  het opgelost op die ene plek en staat de volgende pagina weer met zes
  decimalen. Rond af waar de prijs aan de context wordt toegevoegd.
- **Niet** `winkelprijs()` gebruiken om mee te rekenen. Het is een
  presentatie-bedrag; bedragen die optellen tot een ordertotaal horen hun volle
  precisie te houden tot het eind.
- **Niet** de btw ergens anders opnieuw uitrekenen. `pricing/utils.py` is de
  canon (ADR-0006); een eigen `* (1 + rate)` ernaast is precies hoe de
  productpagina acht procent ging afwijken van de winkel.
- **Niet** een test schrijven met een product zonder btw-categorie als je de
  btw-weergave wilt bewijzen. Dan rekenen beide takken hetzelfde uit en ziet de
  test het verschil niet.
- **Niet** `None` vervangen door `Decimal("0.00")`. Een product zonder prijs is
  iets anders dan een gratis product, en de templates tonen dat verschil.
- Let op: `assertContains(response, "7,50")` is geen bewijs dat de prijs klopt.
  `"7,500000"` bevat `"7,50"`, en precies daardoor stond deze bug jarenlang
  onder een groene test.
