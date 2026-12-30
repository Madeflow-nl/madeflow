/**
 * Subrecept-regels voor het recept-detail 1-scherm (slot-regel).
 *
 * Vier verschijningsvormen per sectie:
 * - 'own'     eigen hoofddeeg (ook bij een basisdeeg-wrapper; inherited
 *             rijen blijven per-rij read-only)
 * - 'child'   direct subrecept dat in precies 1 recept zit: inline bewerkbaar,
 *             elke regel gaat als `kindregel` naar de server (getypt.js)
 * - 'locked'  direct subrecept in 2+ recepten (of basisdeeg: eigen flows):
 *             inhoud read-only met slot, bewerken via "Open recept"
 * - 'derived' dieper genest: hoeveelheid volgt uit het tussenliggende recept
 *
 * De composition-hoeveelheid (koppel-regel) is parent-eigendom en blijft ook
 * bij 'locked' bewerkbaar; de INHOUD van het child niet. Elk getal gaat als wijziging naar de
 * server (getypt.js); het scherm rekent niet (plan oude invoer weg, O7).
 *
 * Safari 14+ compatible.
 */

import { CARD_TYPES } from '../shared/constants.js';
import { leesGetal } from './schermgram.js';
import { toast } from '../shared/errors.js';
import { gettext, zin } from '../shared/taal.js';

/** Verschijningsvorm van een sectie volgens de slot-regel. */
function sectionEditMode(card) {
    if (card.type === CARD_TYPES.HOOFDDEEG) return 'own';
    if (card.isNested || (card.depth || 0) > 0) return 'derived';
    if (card.type === CARD_TYPES.BASISDEEG) return 'locked';
    if (!card.linked_recipe_id) return 'own';
    // Net gekoppeld, nog niet opgeslagen: de inhoud is niet geladen. Een regel erin zou bij
    // opslaan alle ingrediënten van het bestaande subrecept vervangen (koude blik 26 nov 2026).
    if (card._nogNietGeladen) return 'locked';
    // Gedeeld subrecept: alleen in een proef bewerkbaar (receptversies B8b); bij
    // opslaan kiest de bakker dan "alleen dit recept" of "alle recepten".
    if ((card.used_in_count || 0) >= 2 && !card._gedeeldBewerkbaar) return 'locked';
    return 'child';
}

/** Alpine-mixin: subrecept-acties bovenop de editing-mixin. */
var childrenMixin = {
    sectionMode: function (card) {
        return sectionEditMode(card);
    },
    canEditRows: function (card) {
        var mode = sectionEditMode(card);
        return mode === 'own' || mode === 'child';
    },
    isLocked: function (card) {
        return sectionEditMode(card) === 'locked';
    },

    onCompositionInput: function (card, value) {
        var hoofddeeg = this._hoofddeegCard();
        if (!hoofddeeg) return;
        // Het basisdeeg van een variant typen: een wijziging `basisdeeg`. De server maakt het
        // basisdeeg dat gewicht; een eigen regel ("Extra voor dit brood") en een eigen subrecept
        // houden hun gewicht en de batch groeit (V-variant-basisdeeg, besluit productowner 10 dec 2026,
        // "2a"; koude blik 11 dec 2026, H1). Als `batch` werd 2 kg in F87 de hele batch
        // (bakkersproef f87a5ff34). Zonder extra's is het basisdeeg de batch. Het scherm rekent
        // niets; het getal komt van de server. Ook een verse variant met alleen het basisdeeg (niet
        // op slot): bakkersproef hertest 10 dec 2026, rood 5.
        if (card === hoofddeeg && hoofddeeg.source) {
            var gram = parseFloat(leesGetal(String(value == null ? '' : value)));
            if (isNaN(gram) || gram <= 0) { this.cards = this.cards.slice(); return; }
            this._lijstBasisdeeg(gram);
            return;
        }
        // Een leeg subrecept weegt wat zijn regels wegen (besluit 2a): een getypt gewicht zou stil
        // 0 g worden (koude blik f87a5ff34 L2). Niets sturen, wel zeggen waarom.
        if (this.isLeegSub(card)) {
            toast('info', this.koppelDichtUitleg(card));
            this.cards = this.cards.slice();
            return;
        }
        // Het koppel gaat als wijziging naar de server (getypt.js, R9b2); het scherm rekent niet.
        this._lijstKoppel(card, value);
    },

    /**
     * Het gewichtveld van een subrecept staat dicht zolang het leeg is: het weegt wat zijn regels
     * wegen, een getypt getal zou verdwijnen (bakkersproef f87a5ff34, 10 dec 2026, oranje 2).
     */
    koppelDicht: function (card) {
        return this.isLeegSub(card);
    },
    /** De uitleg bij het dichte veld; '' als het open is. */
    koppelDichtUitleg: function (card) {
        if (!this.koppelDicht(card)) return '';
        return zin(gettext('%(naam)s weegt wat de regels erin wegen. Typ eerst een regel in %(naam)s.'), { naam: card.name || '' });
    },

    /** Een subrecept-kaart zonder één regel met een ingrediënt of subrecept (net aangemaakt). */
    isLeegSub: function (card) {
        if (!card || !card.linked_recipe_id || card._nogNietGeladen) return false;
        if (card === this._hoofddeegCard()) return false;
        return !(card.ingredients || []).some(function (i) { return i.ingredient_id || i.childRef; });
    },

    /** De koppelregel in het hoofddeeg die naar deze subrecept-kaart wijst. */
    _koppelRijVan: function (card) {
        var hoofddeeg = this._hoofddeegCard();
        if (!hoofddeeg) return null;
        for (var r = 0; r < hoofddeeg.ingredients.length; r++) {
            var rij = hoofddeeg.ingredients[r];
            if (rij.childRef && rij.childRef.cardId === card.id) return rij;
        }
        return null;
    },
    onChildNameInput: function (card, ing) {
        this.onNameInput(card, ing);
    },
};

export { sectionEditMode, childrenMixin };
