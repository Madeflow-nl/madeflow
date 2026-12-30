/**
 * Reorder-flow: vul winkelwagen uit cart-items in een json_script tag.
 * Gebruikt door confirmation, account-bestellingen en products entry-points.
 * Safari 14 baseline: alleen JSON, localStorage, document.getElementById,
 * CustomEvent. Geen Array.at(), structuredClone(), Object.hasOwn(),
 * crypto.randomUUID().
 *
 * Bij skippedCount > 0 dispatched dit een 'reorder-skipped' CustomEvent dat
 * page-local Alpine-componenten oppakken om een toast te tonen. Navigatie
 * wordt 1.5s vertraagd zodat de klant de toast ziet voor de page-overgang.
 */
/**
 * Toasttekst voor overgeslagen regels als hele zin met meervoud (46T006); zonder
 * catalogus NL.
 * @param {number} aantal
 * @returns {string}
 */
function reorderOvergeslagenTekst(aantal) {
    var ngettext = window.django && typeof django.ngettext === 'function'
        ? django.ngettext
        : function (enkel, meer, n) { return n === 1 ? enkel : meer; };
    var fmt = ngettext('%(aantal)s regel is niet meer beschikbaar', '%(aantal)s regels zijn niet meer beschikbaar', aantal);
    return fmt.replace('%(aantal)s', String(aantal));
}

function reorderFromOrder(dataElementId, skippedCount) {
    var el = document.getElementById(dataElementId);
    if (!el) {
        console.error('reorderFromOrder: data-element niet gevonden', dataElementId);
        return;
    }
    try {
        var items = JSON.parse(el.textContent);
        localStorage.setItem('cart', JSON.stringify(items));
        window.dispatchEvent(new CustomEvent('cart-updated'));
        if (skippedCount > 0) {
            window.dispatchEvent(new CustomEvent('reorder-skipped', {
                detail: { count: skippedCount, tekst: reorderOvergeslagenTekst(skippedCount) }
            }));
            setTimeout(function () {
                window.location.href = '/winkelwagen/';
            }, 1500);
            return;
        }
        window.location.href = '/winkelwagen/';
    } catch (e) {
        console.error('reorderFromOrder: kan cart niet vullen', e);
    }
}

window.reorderFromOrder = reorderFromOrder;
window.reorderOvergeslagenTekst = reorderOvergeslagenTekst;
