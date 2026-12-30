/**
 * Catalogus per variant: een product met varianten wordt een regel per variant.
 *
 * Gedeeld door de klant-productkiezer (_add_product_mixin.js: wijzig bestelling,
 * wijzig vaste bestelling, eenmalig toevoegen) en het self-service ophaalpunt
 * (selfservice_pickup.js). Een hoofdproduct met varianten is niet los te
 * bestellen (sinds 28 sep 2026: voorraad en prijs horen bij de variant), dus
 * deze schermen mogen het nooit als regel sturen.
 *
 * Een variant zonder eigen prijs is niet te koop in deze categorie en valt weg;
 * hij leent nooit de vanaf-prijs van het hoofdproduct.
 *
 * Safari 14 baseline: geen optional chaining, geen Array.prototype.flatMap.
 */
window.perVariantCatalogus = function (items) {
  var uit = [];
  for (var i = 0; i < items.length; i++) {
    var p = items[i];
    var varianten = p.variants || [];
    if (varianten.length === 0) { uit.push(p); continue; }
    for (var j = 0; j < varianten.length; j++) {
      var v = varianten[j];
      if (!v.price) continue;
      uit.push({
        id: v.id,
        name: p.name + ' (' + v.variant_name + ')',
        price: v.price,
        image: p.image,
        image_small: p.image_small,
        categories: p.categories,
      });
    }
  }
  return uit;
};
