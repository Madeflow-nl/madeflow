/**
 * Kaart "Over dit recept" in de bekijkstand (ADR-0023, commitplan OVERZICHT_FASE_B_RUST R3):
 * de feiten van het recept zonder invoervakken. Het deeg uit kop.js (receptDeeg), zodat kop
 * en kaart hetzelfde zeggen. Safari 14+ compatible.
 */

import { gettext, zin } from '../shared/taal.js';
import { gramTekst } from './schermgram.js';
import { verliesTekst } from './kop.js';

var overMixin = {
    /**
     * Feiten als [label, waarde]-paren: het deeg en het verlies van het recept, hydratatie en
     * voorraad. Geen afwegen per stuk, na bakken of stuks per batch (besluit productowner 9 dec 2026: het
     * receptscherm gaat alleen over het recept); een voordeeg zonder verlies (dat hoort bij het brood).
     */
    overFeiten: function () {
        var feiten = [];
        var deeg = this.receptDeeg();
        if (deeg > 0) feiten.push([gettext('Deeg'), gramTekst(deeg) + ' g']);
        var k = this.rekenbladKop;
        if (deeg > 0 && k && k.factor && !this.isVoordeegScherm()) {
            // Een bewust ingevulde 0 is geen standaard.
            var leeg = function (v) { return v == null || String(v).trim() === ''; };
            var standaard = leeg(this.productionLoss) && leeg(this.bakeLoss);
            feiten.push([gettext('Verlies'), verliesTekst(k.factor) + (standaard ? ' ' + gettext('(bakkerij-standaard)') : '')]);
        }
        var h = this.sideHydration && this.sideHydration();
        if (h && h.percentage != null && this.hydratatieTekst()) feiten.push([gettext('Hydratatie'), this.hydratatieTekst() + '%']);
        if (this.houdVoorraad) {
            feiten.push([gettext('Voorraad'), this.uitgang === 'verbruik' ? gettext('bijgehouden, verbruik per gram') : gettext('bijgehouden, verkoop per stuk')]);
        }
        return feiten;
    },

};

export { overMixin };
