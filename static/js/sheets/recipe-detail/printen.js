/**
 * "Recept printen" (productowner 9 dec 2026, "1a"; vervangt "Bakkaart printen", dat het werkvel van vandaag
 * voor alle producten gaf). Drukt het recept af zoals het op het scherm staat: op het gekozen aantal
 * (1x, 10x, ×N; de getallen van de server), met de subrecepten en de bereiding. Geen eigen rekenwerk
 * en geen PDF: de printstijl (`_recipe_print.css`) laat menu's, knoppen, zijbalk en Gevolg weg en
 * zet er een kop boven met naam, aantal, datum en in een proef de proefnaam.
 * Safari 14+ compatible.
 */

import { gettext } from '../shared/taal.js';

/** "9 december 2026" in de taal van de pagina (pure functie op *datum*). */
function printDatum(datum) {
    var taal = (document.documentElement && document.documentElement.lang) || 'nl';
    try {
        return new Intl.DateTimeFormat(taal, { day: 'numeric', month: 'long', year: 'numeric' }).format(datum);
    } catch (e) {
        return datum.toISOString().slice(0, 10);
    }
}

/** Tekst voor CSS `content` (pure functie): aanhalingstekens en backslash ontsnapt. */
function cssTekst(tekst) {
    return '"' + String(tekst == null ? '' : tekst).replace(/\\/g, '\\\\').replace(/"/g, '\\"').replace(/\n/g, ' ') + '"';
}

/**
 * De paginastijl voor het printen (pure functie): de voet op elk vel zoals het werkvel ("recept ·
 * bakkerij · datum", "vel N van M") in de @page-margevakken.
 */
function paginaStijl(kop) {
    var links = [gettext('Recept'), kop.naam, kop.bakkerij, kop.datum].filter(Boolean).join(' · ');
    return '@page { @bottom-left { content: ' + cssTekst(links) + '; }'
        + ' @bottom-right { content: ' + cssTekst(gettext('vel') + ' ') + ' counter(page) '
        + cssTekst(' ' + gettext('van') + ' ') + ' counter(pages); } }';
}

var KLEUREN = ['accent', 'text_accent', 'text', 'text_light', 'border', 'border_light'];

var printenMixin = {
    /** De kop boven het afgedrukte recept. */
    printKop: function (datum) {
        var n = this.weergaveGetoond ? this.weergaveGetoond() : 1;
        var afdruk = this.afdruk || {};
        return {
            naam: this.recipeName || '',
            aantal: n + ' ' + gettext('keer het recept'),
            datum: printDatum(datum || new Date()),
            proef: this.proefInScherm ? this.proefInScherm() : '',
            bakkerij: afdruk.bakkerij || '',
            logo: afdruk.logo || '',
        };
    },

    /** Kleuren van de bakkerij (brandkit, zoals werkvel en pakbon) en de voet per vel. */
    _printStijlZetten: function (kop) {
        var kleuren = (this.afdruk && this.afdruk.kleuren) || {};
        var root = document.documentElement;
        KLEUREN.forEach(function (naam) {
            if (kleuren[naam]) root.style.setProperty('--rp-' + naam.replace('_', '-'), kleuren[naam]);
        });
        var el = document.getElementById('rp-pagina');
        if (!el) {
            el = document.createElement('style');
            el.id = 'rp-pagina';
            document.head.appendChild(el);
        }
        el.textContent = paginaStijl(kop);
    },

    /**
     * Open de ingeklapte blokken, print, en zet ze daarna terug (afterprint). De printkop leest
     * `printen` en `printKopNu` (detail.html).
     */
    receptPrinten: function () {
        var self = this;
        var dicht = (this.cards || []).filter(function (c) { return c.collapsed; });
        dicht.forEach(function (c) { c.collapsed = false; });
        this.printKopNu = this.printKop();
        this._printStijlZetten(this.printKopNu);
        this.printen = true;
        this.cards = (this.cards || []).slice();
        var terug = function () {
            window.removeEventListener('afterprint', terug);
            dicht.forEach(function (c) { c.collapsed = true; });
            self.cards = (self.cards || []).slice();
            self.printen = false;
        };
        window.addEventListener('afterprint', terug);
        // Eén tik zodat Alpine de open blokken en de kop eerst tekent.
        return new Promise(function (klaar) {
            setTimeout(function () {
                window.print();
                klaar();
            }, 50);
        });
    },
};

var printenState = function (state, config) {
    state.printen = false;
    state.printKopNu = null;
    state.afdruk = (config && config.afdruk) || null;
};

export { cssTekst, paginaStijl, printDatum, printenMixin, printenState };
