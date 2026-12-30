/**
 * De batchkop van het receptscherm: wat de bakker per keer maakt ("Ik maak per keer 50,0 kg
 * deeg"). De productenlijst ernaast (`batchkopRegels`, `productRegels`) is weg sinds R9e: geen
 * sjabloon riep hem nog aan; het productblok komt van de server (R16b).
 *
 * Visueel anker: docs/plans/PLAN_RECEPT_BATCHGEWICHT_MOCKUP.html (besluiten de productowner 4 dec 2026).
 * Het batchveld staat alleen bij "per batch": daar zijn de getypte grammen de batch. Per stuk
 * is er geen kuip (PLAN_RECEPT_STUK_OF_BATCH, besluit 1c). Pure functies bovenaan (browser-unit-getest).
 */
import { leesGetal } from './schermgram.js';

function _round2(n) {
    return Math.round(n * 100) / 100;
}

/**
 * Het getypte batchgewicht in grammen, of null. De eenheid van het veld is kilo; "kg" en "g"
 * mogen er uitdrukkelijk bij ("500 g").
 */
function leesBatch(invoer) {
    var tekst = String(invoer == null ? '' : invoer).toLowerCase();
    var getal = parseFloat(leesGetal(tekst.replace(/[^0-9,.\-]/g, '')));
    if (!(getal > 0)) return null;
    var inGram = /\d\s*g/.test(tekst) && tekst.indexOf('kg') < 0;
    return _round2(inGram ? getal : getal * 1000);
}

/** Batchgewicht in kilo als tekst: "50,0" vanaf 10 kg, "6,00" eronder; leeg zonder gewicht. */
function kgTekst(gram) {
    var g = parseFloat(gram);
    if (!(g > 0)) return '';
    return (g / 1000).toFixed(g < 10000 ? 2 : 1).replace('.', ',');
}

var batchkopMixin = {
    /** Het vak batchgewicht per stuk (zijpaneel, R16e): getypt sinds het laden, anders de batch
     * van het rekenblad van de server. */
    batchVeld: function () {
        return this.batchG != null && this.batchG !== '' ? this.batchG : this.rekenbladBatch;
    },
    /** Het batchgewicht in grammen: de batch van het rekenblad van de server (R9a). */
    batchkopGram: function () {
        return this.rekenbladBatch > 0 ? this.rekenbladBatch : null;
    },
    batchKgTekst: function () {
        return kgTekst(this.batchkopGram());
    },
    /**
     * Op slot: een variant op een basisdeeg met eigen regels of een ander koppel. Daar bouwen
     * scherm en productie hun invoer voor de rekenmotor nog verschillend op. Tot de ene
     * rekenbron er is (plan "Recepten: één rekenbron", 5 dec 2026) blijft het hoofddeeg daar
     * op zijn percentages; alleen het basisdeeg mag wel.
     */
    batchOpSlot: function () {
        var hoofddeeg = this._hoofddeegCard ? this._hoofddeegCard() : null;
        if (!hoofddeeg || !hoofddeeg.source) return false;
        return (hoofddeeg.ingredients || []).some(function (rij) { return !rij.inherited; });
    },
    /**
     * Is het batchveld een invoerveld? Alleen in de wijzigstand: per batch zijn de getypte
     * grammen de batch, en die wijzigen is een receptwijziging.
     */
    batchVeldOpen: function () {
        return !this.batchOpSlot() && !this.inLeesStand();
    },

    /** Het veld is gewijzigd: verwerk de invoer en zet daarna de nette weergave terug. */
    batchVeldGewijzigd: function (veld) {
        var self = this;
        var zetTerug = function () { veld.value = self.batchKgTekst(); };
        var uit = this.onBatchInput(veld.value);
        if (uit && typeof uit.then === 'function') uit.then(zetTerug, zetTerug);
        else zetTerug();
    },

    onBatchInput: function (waarde) {
        var gram = leesBatch(waarde);
        if (gram == null || !this.batchInvoer || this.inLeesStand()) { this.cards = this.cards.slice(); return false; }
        var hoofddeeg = this._hoofddeegCard();
        if (!hoofddeeg) return false;
        // De batch gaat als wijziging naar de server (getypt.js, R9b2); het scherm schaalt niets.
        return this._lijstBatch(gram, waarde);
    },
};

export { batchkopMixin, kgTekst, leesBatch };
