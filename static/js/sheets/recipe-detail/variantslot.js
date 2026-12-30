/**
 * Eigen regels van een variant op slot (plan "Recepten: één rekenbron", 5 dec 2026).
 *
 * Een variant op een basisdeeg met eigen regels of een ander koppel heeft het batchgewicht op
 * slot (batchkop.js, batchOpSlot). Een eigen regel typ je in gram of in %; de server laat het
 * basisdeeg staan en de batch groeit (getypt.js; het scherm rekent niet, plan oude invoer weg O7).
 * Tot 11 dec 2026 was het gramveld dicht. De eigen losse regels staan in het blok "Extra voor dit
 * brood" naast het gedeelde deeg (productowner 11 dec 2026, "1 ok" = a).
 *
 * Safari 14+ compatible.
 */
import { CARD_TYPES } from '../shared/constants.js';
import { toast } from '../shared/errors.js';
import { gettext } from '../shared/taal.js';

var variantslotMixin = {
    /** Is dit een eigen losse regel in het hoofddeeg van een variant op slot? */
    eigenRegelOpSlot: function (card, ing) {
        if (!ing || ing.inherited || ing.childRef) return false;
        return card === this._hoofddeegCard() && this.batchOpSlot();
    },

    /**
     * Het gramveld van een eigen regel is open: de server laat het basisdeeg staan en de batch
     * groeit met het verschil (calc/pas_toe/variant.py, zet_regel). Rozijnen 250 g in een variant
     * moet echt meetellen (productowner 11 dec 2026, "1 ok" = a); tot dan nam het gramvak niets aan.
     * Dicht alleen op een nieuwe regel zonder ingrediënt (productowner 10 dec 2026, "4a").
     */
    gramOpSlot: function (card, ing) {
        return this.wachtOpIngredient(card, ing);
    },

    /** Het hoofddeeg van een variant: het gedeelde basisdeeg met de eigen regels van dit brood. */
    isVariantDeeg: function (card) {
        return !!card && card.type === CARD_TYPES.HOOFDDEEG && !!card._basisChain;
    },

    /**
     * Het blok "Extra voor dit brood" (productowner 11 dec 2026, "1 ok" = a): de eigen losse regels van een
     * variant en de knoppen om er een toe te voegen, naast het gedeelde deeg. Een lijst met het
     * hoofddeeg (de regels staan in zijn kaart), of leeg voor een gewoon recept.
     */
    variantExtraBlok: function () {
        var hoofddeeg = this._hoofddeegCard ? this._hoofddeegCard() : null;
        return this.isVariantDeeg(hoofddeeg) ? [hoofddeeg] : [];
    },

    /**
     * Het procentveld van zo'n regel is open, behalve op een meelregel (die is het anker) en op een
     * nieuwe regel zonder ingrediënt (productowner 10 dec 2026, "4a").
     */
    pctOpSlot: function (card, ing) {
        return this.eigenRegelOpSlot(card, ing) && !ing.is_flour && !this.wachtOpIngredient(card, ing);
    },

    /**
     * Een nieuwe regel zonder gekozen ingrediënt in een variant op slot: gram en % zijn dicht tot er
     * een ingrediënt is, met de hint "Kies eerst een ingrediënt" (productowner 10 dec 2026, "4a"). Een
     * getypt % wachtte daar stil en het gramvak nam niets aan (recepten-oranje 10 dec, punt 4).
     */
    wachtOpIngredient: function (card, ing) {
        return this.eigenRegelOpSlot(card, ing) && !ing.ingredient_id && ing.regel_id == null;
    },

    /** De eerste regel van *card* die op een ingrediënt wacht, of null. */
    legeRegelOpSlot: function (card) {
        var self = this;
        return ((card && card.ingredients) || []).filter(function (ing) { return self.wachtOpIngredient(card, ing); })[0] || null;
    },

    /**
     * Vóór opslaan: een regel zonder ingrediënt in een variant op slot verdween stil (proef
     * opgeslagen, regel weg). Nu een melding en niet opslaan. true = gemeld.
     */
    _meldLegeRegelOpSlot: function () {
        var self = this;
        var leeg = (this.cards || []).some(function (card) { return !!self.legeRegelOpSlot(card); });
        if (!leeg) return false;
        toast('error', gettext('Kies eerst een ingrediënt voor de nieuwe regel, of haal de regel weg.'));
        return true;
    },

    _ververs: function () {
        this.cards = this.cards.slice();
    },

    /**
     * Kan dit recept niet naar per batch? Dan weigeren met een melding en de keuze terugzetten,
     * vóór er iets wordt vastgelegd of opgeslagen (de server weigert pas na de structuuropslag).
     * - Een variant op een basisdeeg: het basisdeeg heeft geen gewicht.
     * - Een subrecept zonder hoeveelheid: de server eist bij per batch een gewicht op elk onderdeel.
     * Geeft true als er geweigerd is.
     */
    weigerPerBatch: function () {
        var hoofddeeg = this._hoofddeegCard();
        if (!hoofddeeg) return false;
        // Een subrecept zonder hoeveelheid, behalve als de bakker zijn gewicht in deze ronde typte.
        var getypt = this._getypt || {};
        var leeg = hoofddeeg.ingredients.some(function (rij) { return rij.childRef && rij.koppelLeeg && !getypt[rij.uid]; });
        if (!hoofddeeg.source && !leeg) return false;
        this.batchInvoer = false;
        var tekst = hoofddeeg.source
            ? gettext('Een variant op een basisdeeg kan niet per batch.')
            : gettext('Geef eerst elk subrecept een gewicht; dan kan dit recept per batch.');
        if (window.showToast) window.showToast('info', tekst);
        this._ververs();
        return true;
    },

};

export { variantslotMixin };
