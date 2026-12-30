/*
 * Kassa: het mandje als bonstrook (PLAN_KASSA_ZOALS_DE_DEMO, COMMIT_06/07).
 *
 * Twee helpers voor templates/kassa/_bon.html:
 * - kassaBonKop(plek, datum): "BALIE 1 · 10:26", de tweede regel van de bonkop;
 * - kassaBonSubregels(regel): wat onder een bonregel staat, in lijstvolgorde:
 *   personen (getal-lijst), gekozen keuzes ("Pistache 2×"), extra's ("+ Slagroom" met meerprijs),
 *   variant, opties en persoonlijke tekst ("» tekst").
 * Kleurstippen per keuze komen later (COMMIT_09-12); de regel draagt dan `kleur` mee.
 *
 * Safari 14-safe (kassa-iPad): var, function-expressies, geen ?./spread/destructuring.
 */
(function () {
    function tweeCijfers(n) {
        return (n < 10 ? '0' : '') + n;
    }

    /** Mixin voor verkoop.js: welke bonregel open staat en wat een tik op een regel doet. */
    window.kassaBonMixin = function () {
        return {
            bonGekozen: null,
            bonMeer: false,          // staat er onder de rand nog meer op de bon?
            bonBoven: false,         // en boven de rand (er is naar beneden gescrold)?

            /** Na een tik op een product: de bon scrolt naar onderen, waar het laatst toegevoegde staat. */
            bonNaarOnder: function (put) {
                if (put) put.scrollTo({ top: put.scrollHeight, behavior: 'smooth' });
            },

            bonMeerMeten: function (el) {
                if (!el) return;
                this.bonMeer = el.scrollTop + el.clientHeight < el.scrollHeight - 4;
                this.bonBoven = el.scrollTop > 4;
            },

            /** Met keuzelijsten: het keuzeblad. Anders: de aantal-knop open of dicht. */
            tikBonRegel: function (line, i) {
                if (line.keuzelijsten && line.keuzelijsten.length && window.keuzebladBewerk) {
                    var self = this;
                    this.bonGekozen = null;
                    window.keuzebladBewerk(line, function () { self.saveCart(); });
                    return;
                }
                this.bonGekozen = this.bonGekozen === i ? null : i;
            }
        };
    };

    window.kassaBonKop = function (plek, datum) {
        var d = datum || new Date();
        var tijd = tweeCijfers(d.getHours()) + ':' + tweeCijfers(d.getMinutes());
        var naam = String(plek || '').trim();
        return (naam ? naam.toUpperCase() + ' · ' : '') + tijd;
    };

    function isGetalLijst(lijst) {
        var keuzes = lijst.keuzes || [];
        return keuzes.length > 0 && keuzes.every(function (k) {
            return k.getal !== null && k.getal !== undefined && k.getal !== '';
        });
    }

    function bedrag(n) {
        return (Math.round(n * 100) / 100).toFixed(2).replace('.', ',');
    }

    /** Personen op de bon: de getallen uit de getal-lijsten (Personen), maal keuze-aantal en regel-aantal. */
    window.kassaBonPersonen = function (regels) {
        var som = 0;
        (regels || []).forEach(function (regel) {
            var gekozen = {};
            (regel.keuzes || []).forEach(function (k) { gekozen[k.keuze_id] = k.aantal || 1; });
            (regel.keuzelijsten || []).forEach(function (lijst) {
                if (!isGetalLijst(lijst)) return;
                (lijst.keuzes || []).forEach(function (k) {
                    if (gekozen[k.id]) som += (parseFloat(k.getal) || 0) * gekozen[k.id] * (regel.qty || 1);
                });
            });
        });
        return Math.round(som);
    };

    window.kassaBonSubregels = function (regel) {
        var uit = [];
        if (!regel) return uit;
        var gekozen = {};
        (regel.keuzes || []).forEach(function (k) { gekozen[k.keuze_id] = k.aantal || 1; });
        var heeftKeuzes = Object.keys(gekozen).length > 0;
        (regel.keuzelijsten || []).forEach(function (lijst) {
            var getal = isGetalLijst(lijst);
            (lijst.keuzes || []).forEach(function (k) {
                var n = gekozen[k.id];
                if (!n) return;
                var meer = parseFloat(k.meerprijs_incl) || 0;
                if (getal) {
                    uit.push({ soort: 'pers', tekst: k.naam });
                } else if ((lijst.min || 0) === 0) {
                    uit.push({ soort: 'extra', tekst: '+ ' + k.naam + (n > 1 ? ' ' + n + '×' : '') + (meer > 0 ? ' ' + bedrag(meer * n) : '') });
                } else {
                    uit.push({ soort: 'keuze', tekst: k.naam + (n > 1 ? ' ' + n + '×' : ''), kleur: k.kleur || '' });
                }
            });
        });
        // Personen bovenaan, zoals de demo, ook als de lijst Personen achteraan hangt.
        uit.sort(function (a, b) { return (a.soort === 'pers' ? 0 : 1) - (b.soort === 'pers' ? 0 : 1); });
        if (regel.variantName) uit.push({ soort: 'extra', tekst: regel.variantName });
        // Zonder keuzelijsten (of oude regels) staan de keuzes alleen als namen in optionNames.
        if (!heeftKeuzes && regel.optionNames && regel.optionNames.length) {
            uit.push({ soort: 'extra', tekst: regel.optionNames.join(', ') });
        }
        if (regel.customText) uit.push({ soort: 'tekst', tekst: '» ' + regel.customText });
        return uit;
    };
})();
