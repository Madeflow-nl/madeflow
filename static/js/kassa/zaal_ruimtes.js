/*
 * Kassa "zaal": ruimtes als knoppen (PLAN_KASSA_ZOALS_DE_DEMO COMMIT_16, besloten 4).
 *
 * Pure functies, gelezen door zaal.js:
 * - kassaZaalRuimtes(tafels): de ruimtes in volgorde van de eerste tafel, met de nummers
 *   ("1-8", als alle namen getallen zijn) en hoeveel tafels er bezet zijn;
 * - kassaZaalFilter(tafels, ruimte): de tafels van die ruimte plus de tafels zonder ruimte;
 *   zonder ruimte (of zonder ruimtes in de zaak) alle tafels.
 * Een zaak zonder ruimtes krijgt geen knoppen en één vlak, zoals voorheen.
 *
 * Safari 14-safe (kassa-iPad): var, function-expressies, geen ?./spread/destructuring.
 */
(function () {
    function nummers(namen) {
        var getallen = namen.map(function (n) { return /^\d+$/.test(n) ? parseInt(n, 10) : NaN; });
        if (!getallen.length || getallen.some(isNaN)) return '';
        var laag = Math.min.apply(null, getallen);
        var hoog = Math.max.apply(null, getallen);
        return laag === hoog ? String(laag) : laag + '-' + hoog;
    }

    window.kassaZaalRuimtes = function (tafels) {
        var volgorde = [];
        var per = {};
        (tafels || []).forEach(function (t) {
            var naam = String(t.ruimte || '').trim();
            if (!naam) return;
            if (!per[naam]) {
                per[naam] = { naam: naam, namen: [], bezet: 0 };
                volgorde.push(naam);
            }
            per[naam].namen.push(String(t.naam));
            if (t.bezet) per[naam].bezet += 1;
        });
        return volgorde.map(function (naam) {
            var r = per[naam];
            return { naam: naam, nummers: nummers(r.namen), bezet: r.bezet };
        });
    };

    window.kassaZaalFilter = function (tafels, ruimte) {
        if (!ruimte) return tafels || [];
        // Een tafel zonder ruimte staat in elke ruimte: hij raakt nooit zoek.
        return (tafels || []).filter(function (t) {
            var r = String(t.ruimte || '').trim();
            return !r || r === ruimte;
        });
    };
})();
