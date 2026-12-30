/**
 * Melding "N ingrediënten nog aanvullen" boven de boom van het receptscherm.
 *
 * Het detail-antwoord (ingredients_aanvullen) noemt de ingrediënten van dit recept, hele boom,
 * waarvan de allergenen nog niemand bevestigde, met wat er openstaat. Alleen lezen; bevestigen
 * gaat via de nieuw-ingrediënt-modal of Aandacht nodig op de ingrediëntenpagina.
 *
 * Safari 14+ compatible.
 */

import { apiGet } from '../shared/fetch.js';
import { gettext, zin } from '../shared/taal.js';

var VOORSTEL_URL = '/recipes/api/ingredients/voorstel/?name=';

/**
 * Een regel waarvan de naam nog gecontroleerd moet worden: een getypte naam (de server kiest bij
 * opslaan op naam, niet op id, ook als de regel eerst een ander ingrediënt had) of een regel zonder
 * ingrediënt. Subrecepten en geërfde regels tellen niet. Bestaat de naam al, dan blijft het stil.
 */
function isLosseNaam(ing) {
    if (!ing || !ing.name || !ing.name.trim() || ing.childRef || ing.inherited) return false;
    return !ing.ingredient_id || !!ing._getypt;
}

var aanvullenMixin = {
    /** Ingrediënten van dit recept waarvan de allergenen nog niemand bevestigde (hele boom). */
    sideAanvullen: function () {
        return (this.lastDetail && this.lastDetail.ingredients_aanvullen) || [];
    },

    aanvullenTekst: function () {
        var lijst = this.sideAanvullen();
        var namen = lijst.map(function (i) { return i.name; }).join(', ');
        if (lijst.length === 1) {
            return zin(gettext('1 ingrediënt nog aanvullen: %(namen)s'), { namen: namen });
        }
        return zin(gettext('%(aantal)s ingrediënten nog aanvullen: %(namen)s'), { aantal: lijst.length, namen: namen });
    },
};

/**
 * Nieuw ingrediënt: typt de bakker een naam die niet bestaat, dan opent de modal "Nieuw ingrediënt"
 * (soort, allergenen, voeding, prijs) in plaats van een stille aanmaak bij het opslaan. Geannuleerd
 * is niets aangemaakt: de tekst blijft staan en de vraag komt terug bij Enter, bij het verlaten van
 * de regel en vóór opslaan.
 */
var nieuwIngredientMixin = {
    /** true = de regel is in orde (bestaand, gekozen of aangemaakt); false = geannuleerd. */
    /**
     * De bakker verlaat het naamveld (Tab, klik elders): het keuzelijstje sluit. Open gelaten
     * ligt het over de knop eronder, en een klik daarop koos stil "Water 2" (bakkersproef 10 dec
     * 2026, punt 5). Een klik in het lijstje zelf telt niet als verlaten (mousedown.prevent). Dan
     * de gewone controle van de naam.
     */
    naamVerlaten: function (card, ing) {
        if (this.activeIngredientUid === ing.uid) this.closeIngredientAutocomplete();
        return this.controleerNieuweNaam(card, ing);
    },

    controleerNieuweNaam: async function (card, ing) {
        if (!isLosseNaam(ing)) return true;
        var naam = ing.name.trim();
        if (ing._naamOk === naam.toLowerCase()) return true;
        if (!window.NieuwIngredientModal) return true;
        // Loopt er al een controle (de bakker verliet de regel en klikte meteen op Opslaan): wachten
        // in plaats van stil false, anders deed de eerste klik op Opslaan niets (7 dec 2026). Was
        // het dezelfde regel, dan geldt die uitslag (een geannuleerd venster komt niet meteen terug).
        var lopend = this._nimLopend;
        if (lopend) {
            var uitslag = await lopend.belofte;
            return lopend.ing === ing ? uitslag : this.controleerNieuweNaam(card, ing);
        }
        var belofte = this._controleerNaam(ing, naam);
        this._nimLopend = { ing: ing, belofte: belofte };
        try {
            return await belofte;
        } finally {
            if (this._nimLopend && this._nimLopend.belofte === belofte) this._nimLopend = null;
        }
    },

    /** De eigenlijke controle van één naam (alleen via controleerNieuweNaam, één tegelijk). */
    _controleerNaam: async function (ing, naam) {
        var voorstel = null;
        try {
            voorstel = await apiGet(VOORSTEL_URL + encodeURIComponent(naam));
        } catch (err) {
            voorstel = null;
        }
        // Geen antwoord van de server: het oude gedrag (de server maakt aan bij opslaan).
        if (!voorstel) return true;
        if (voorstel.bestaat) {
            // De naam is een bestaand ingrediënt: koppel de regel er meteen aan, zodat soort
            // (meel telt mee) en allergenen kloppen zonder eerst op te slaan.
            this._koppelRegel(ing, voorstel.bestaat);
            ing._naamOk = naam.toLowerCase();
            return true;
        }
        var gemaakt = await window.NieuwIngredientModal.open({ naam: naam, voorstel: voorstel });
        if (!gemaakt) return false;
        this._koppelRegel(ing, gemaakt);
        ing._naamOk = gemaakt.name.toLowerCase();
        if (this.naamGewijzigd) this.naamGewijzigd(null, ing); else this.markDirty();
        // Na het venster verder op het gewicht van deze regel (klikronde productowner 8 dec 2026, punt 5).
        this._focusGram(ing);
        return true;
    },

    /** Zet de cursor in het gramveld van een regel (na het venster "Nieuw ingrediënt"). */
    _focusGram: function (ing) {
        var zet = function () {
            var rij = document.querySelector('[data-ing-uid="' + ing.uid + '"]');
            var veld = rij && rij.querySelector('.ing-amount-input');
            if (veld) veld.focus();
        };
        if (this.$nextTick) this.$nextTick(zet); else zet();
        this._naarGram = ing;
    },

    /**
     * Koppel een regel aan een ingrediënt (id, soort, allergenen, prijs, meel-vlag) zonder de focus
     * te verplaatsen: dit draait ook als de bakker de regel net verlaten heeft.
     */
    _koppelRegel: function (ing, r) {
        ing.ingredient_id = r.id;
        ing.name = r.name || ing.name;
        ing.category = r.category || 'overig';
        ing.allergens = r.allergens || [];
        ing.cost_per_kg = r.cost_per_kg ? parseFloat(r.cost_per_kg) : null;
        ing.is_flour = r.category === 'bloem';
        ing.childRef = null;
    },

    /** Enter in de naam: eerst de naam afronden, dan pas de volgende regel. */
    naamAfrondenEnVolgende: async function (card, ing) {
        // De keuzelijst bleef open achter het venster voor een nieuw ingrediënt (L5).
        this.closeIngredientAutocomplete();
        this._naarGram = null;
        if (!(await this.controleerNieuweNaam(card, ing))) return;
        // Kwam het venster, dan staat de cursor al op het gewicht van deze regel.
        if (this._naarGram === ing) return;
        this.addRowAny(card, ing);
    },

    /** Vóór opslaan: elke losse naam in het scherm langs; geannuleerd = niet opslaan. */
    controleerNieuweNamen: async function () {
        for (var i = 0; i < this.cards.length; i++) {
            var card = this.cards[i];
            for (var j = 0; j < (card.ingredients || []).length; j++) {
                if (!(await this.controleerNieuweNaam(card, card.ingredients[j]))) return false;
            }
        }
        return true;
    },
};

export { aanvullenMixin, nieuwIngredientMixin };
