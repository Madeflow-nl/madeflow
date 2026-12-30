/**
 * Reserveer direct aan de toonbank: 'Toch verkopen?' als een verkoop in brood
 * zou happen dat een klant online aan het betalen is (keuze van de productowner 15 nov 2026).
 *
 * De picker-payload geeft per product ``vast_online`` ({aantal, minuten, vrij};
 * ``vrij`` is wat er ligt min alle reserveringen). Komt het mandje daarmee onder
 * nul, dan eerst bevestigen. De balie mag altijd doorverkopen: 'Toch verkopen'
 * gaat gewoon door; de server vangt het daarna op (geld terug aan de klant).
 */
(function () {
    'use strict';

    // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };
    function zin(fmt, waarden) {
        return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
    }

    function maak(tag, klasse, inhoud) {
        var el = document.createElement(tag);
        if (klasse) el.className = klasse;
        if (inhoud !== undefined && inhoud !== null) el.textContent = inhoud;
        return el;
    }

    function vraag(product, doorgaan) {
        var overlay = maak('div', 'rm-overlay');
        var kaart = maak('div', 'rm-kaart rm-kaart--op');
        kaart.setAttribute('role', 'alertdialog');
        kaart.setAttribute('aria-modal', 'true');
        kaart.setAttribute('aria-labelledby', 'rm-vraag-titel');
        var titel = maak('h2', 'rm-titel', gettext('Toch verkopen?'));
        titel.id = 'rm-vraag-titel';
        kaart.appendChild(titel);
        kaart.appendChild(maak('p', 'rm-info',
            zin(gettext('Dit %(product)s ligt vast voor een online reservering (nog %(minuten)s min). Verkoop je het toch, dan krijgt die klant zijn geld terug.'), {
                product: product.name,
                minuten: product.vast_online.minuten
            })));
        var knoppen = maak('div', 'rm-knoppen');
        var nee = maak('button', 'rm-knop rm-knop--nee', gettext('Nee'));
        nee.type = 'button';
        var ja = maak('button', 'rm-knop', gettext('Toch verkopen'));
        ja.type = 'button';
        knoppen.appendChild(nee);
        knoppen.appendChild(ja);
        kaart.appendChild(knoppen);
        overlay.appendChild(kaart);

        function weg() {
            if (overlay.parentNode) overlay.parentNode.removeChild(overlay);
        }
        nee.addEventListener('click', weg);
        ja.addEventListener('click', function () {
            weg();
            doorgaan();
        });
        document.body.appendChild(overlay);
        nee.focus();
    }

    /**
     * @param {object} detail     het product-picker:add-detail (met .product en .qty)
     * @param {number} inMandje   wat er van dit product al in het mandje zit
     * @param {function} doorgaan voegt het toe zoals altijd
     */
    window.kassaVastOnline = function (detail, inMandje, doorgaan) {
        var product = detail && detail.product;
        var vast = product && product.vast_online;
        if (!vast || vast.vrij - (inMandje || 0) - (detail.qty || 1) >= 0) {
            doorgaan();
            return;
        }
        vraag(product, doorgaan);
    };
})();
