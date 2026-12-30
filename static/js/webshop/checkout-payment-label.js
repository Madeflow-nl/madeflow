// Knoptekst van de eindactie, gedeeld door het checkoutformulier (checkout.js) en
// de onderbalk met betaalkeuze (checkout-drawer.js), zodat beide dezelfde
// vervolgstap noemen: bestellen zonder betaling, of de gekozen methode.
// Laden vóór beide scripts; zie templates/webshop/checkout.html.
// Teksten in de paginataal (49T013); zonder catalogus woordelijk NL. Het label van een
// betaalwijze komt van de server en wordt hier niet vertaald.
window.CheckoutPaymentLabel = (function () {
    'use strict';

    function gettext(s) {
        return window.django && typeof django.gettext === 'function' ? django.gettext(s) : s;
    }

    return {
        gettext: gettext,
        kies: function () { return gettext('Kies betaalwijze'); },
        cta: function (method, methods) {
            if (['on_account', 'cod'].indexOf(method) !== -1) return gettext('Bestelling plaatsen');
            var m = methods.find(function (p) { return p.value === method; });
            if (!m) return gettext('Betalen');
            // Een label van meer woorden is al een handeling ("Online betalen", "Payer en ligne");
            // één woord is een merk ("Bitcoin") en krijgt "Betaal met" ervoor.
            if (m.label.indexOf(' ') !== -1 || m.label.toLowerCase().indexOf('betal') !== -1) return m.label;
            return gettext('Betaal met %(methode)s').replace('%(methode)s', m.label);
        }
    };
})();
