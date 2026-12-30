/**
 * Strakke kop van het recept-detail-scherm (ADR-0023, commitplan OVERZICHT_FASE_B_RUST R3;
 * mockup docs/mockups/recept_scherm_zo_wordt_het.html, akkoord productowner 27 nov 2026).
 *
 * - kopZin: "940 g deeg" onder de titel; alleen het recept (besluit productowner 9 dec 2026).
 * - statuspil: welke versie in gebruik is, of in welke proef je werkt.
 * - isVoordeegScherm: een subrecept zonder product toont geen stuk-, verlies- en
 *   voorraadblokken (die horen bij het brood waar het in zit).
 * De kaart "Over dit recept" staat in over.js.
 *
 * De getallen komen van het rekenblad van de server (`kop`, R9a); de kop telt niets zelf uit.
 * Safari 14+ compatible.
 */

import { apiGet } from '../shared/fetch.js';
import { gettext, zin } from '../shared/taal.js';
import { gewichtTekstIn, gramTekst, schermGram } from './schermgram.js';
import { kgTekst } from './batchkop.js';
import { datumKort } from './versies.js';

/**
 * Subrecept zonder eigen product (pure functie): wordt alleen in andere recepten gebruikt.
 * Een basisdeeg van een variant telt niet: dat is een gewoon recept met stuks en verlies
 * (Broodje aap als basis van Broodje aap met noten; sessie variantregel, 7 dec 2026).
 */
function isVoordeeg(detail) {
    var d = detail || {};
    var recepten = ((d.used_in && d.used_in.recipes) || []).filter(function (r) {
        return r.rol !== 'basisdeeg';
    });
    return recepten.length > 0 && !(d.linked_products || []).length;
}

/**
 * Verlies als tekst, als percentage van het deeg: factor 1 / 0,85 -> "15%" (pure functie; besluit
 * De productowner 10 dec 2026: afwegen = verkoop / (1 - verlies)).
 */
function verliesTekst(factor) {
    return String(Math.round((1 - 1 / factor) * 1000) / 10).replace('.', ',') + '%';
}

/**
 * De getallen van de kop (pure functie), zoals de server ze gaf (`rekenbladKop`): de batch, het
 * aantal, wat één stuk na bakken weegt, wat er per stuk afgewogen wordt en de verliesfactor.
 * Per stuk zonder ingevuld stuksgewicht, of zonder rekenblad: null.
 */
function kopGetallen(s) {
    var k = s.rekenbladKop;
    var aantal = parseInt(s.quantity, 10) || 0;
    if (!k || !(k.deeg > 0) || aantal < 1) return null;
    if (s.batchInvoer) {
        return { batch: true, deeg: k.deeg, aantal: aantal, naBakken: k.stuk, factor: k.factor };
    }
    if (!s._stuksgewichtIngevuld) return null;
    return {
        batch: false, deeg: k.deeg, aantal: k.aantal,
        afwegen: k.afwegen, naBakken: k.stuk, factor: k.factor,
    };
}

/**
 * Wat er met de proef aan de hand is, voor de titel van het proefkader (pure functie):
 * nieuw = bestaat nog niet op de server; dirty = opgeslagen proef met wijzigingen erbij.
 */
function proefKaderZin(s) {
    var gebakken = zin(gettext('er wordt nog met v%(nummer)s gebakken'), { nummer: s.inGebruik });
    if (s.nieuw) return gettext('nog niet opgeslagen') + ' · ' + gebakken;
    if (s.dirty) return gettext('niet opgeslagen wijzigingen') + ' · ' + gebakken;
    return gettext('nog niet in gebruik') + ' · ' + gebakken;
}

var kopMixin = {
    isVoordeegScherm: function () {
        // Op de opgeslagen stand (koude blik R3, punt 3): zet de bakker in een proef voorraad
        // aan, dan verdwijnt het blok niet onder zijn hand; na opslaan is het geen voordeeg meer.
        var d = this.lastDetail || {};
        return !!this.versiesAan && !!this.recipeId && !d.batch_invoer && !d.houd_voorraad && isVoordeeg(d);
    },

    /** Geen product en geen aantal (1): het recept is alleen deeg, zonder stuk (typuitleg.js). */
    alleenDeeg: function () {
        if (!this.maakSoort || this.maakSoort() !== 'geenproduct') return false;
        return (parseInt(this.quantity, 10) || 1) === 1;
    },

    /** Een gewicht in de eenheid van het recept, zoals het subtotaal (klikproef 9 dec). */
    _gewichtTekst: function (gram) {
        return gewichtTekstIn(gram, this.eenheidStandaard ? this.eenheidStandaard() : '');
    },

    /** Het deeg van één keer het recept, van het rekenblad van de server (R9a); 0 zonder. */
    receptDeeg: function () {
        var k = this.rekenbladKop;
        var deeg = k && k.deeg > 0 ? k.deeg : this.rekenbladBatch;
        return deeg > 0 ? deeg : 0;
    },

    /**
     * De kop onder de titel: alleen het deeg, voor elk recept (besluit productowner 9 dec 2026: "dit gaat
     * toch over recept niet over product"). Afwegen per stuk, na bakken en stuks per batch horen
     * bij het product en het werkvel. Zonder enig gewicht zegt het scherm dat (regel 7).
     */
    kopZin: function () {
        if (!this.recipeId) return '';
        var deeg = this.receptDeeg();
        if (deeg > 0) return zin(gettext('%(gewicht)s deeg'), { gewicht: this._gewichtTekst(deeg) });
        var inOuder = this.voordeegInOuder;
        if (inOuder) {
            return zin(gettext('%(gewicht)s in %(naam)s'), { gewicht: this._gewichtTekst(inOuder.gram), naam: inOuder.naam });
        }
        return this.rekenbladHeeftGewicht === false ? gettext('Nog geen gewicht') : '';
    },

    /**
     * Een voordeeg zonder eigen gewicht (alleen procenten): wat het weegt in het brood (klikproef
     * 9 dec 2026, de productowner "4a": Poolish 126 g in Pain de campagne, apart "Nog geen gewicht"). Het brood
     * waar de bakker vandaan kwam (?van=), anders het enige; het gewicht komt van het rekenblad van
     * dat brood (``koppels``), het scherm rekent niets.
     */
    _laadVoordeegInOuder: function () {
        this.voordeegInOuder = null;
        if (!this.recipeId || this.rekenbladHeeftGewicht !== false || !this.isVoordeegScherm()) return Promise.resolve(null);
        var d = this.lastDetail || {};
        var recepten = ((d.used_in && d.used_in.recipes) || []).filter(function (r) { return r.rol !== 'basisdeeg'; });
        var ouder = (this.terugRecept && this.terugRecept()) || (recepten.length === 1 ? recepten[0] : null);
        if (!ouder) return Promise.resolve(null);
        var self = this;
        var kind = String(this.recipeId);
        return apiGet('/recipes/api/recipes/' + ouder.id + '/rekenblad/')
            .then(function (blad) {
                var gram = blad && blad.koppels ? parseFloat(blad.koppels[kind]) : NaN;
                if (gram > 0) self.voordeegInOuder = { gram: gram, naam: ouder.name };
                return self.voordeegInOuder;
            })
            .catch(function () { return null; });
    },

    _inGebruikVersie: function () {
        return (this.versies || []).filter(function (v) { return v.status === 'in_gebruik'; })[0] || null;
    },

    /** Statuspil in bekijkstand: "in gebruik sinds 3 nov · 12 bakdagen". */
    statusSinds: function () {
        var v = this._inGebruikVersie();
        if (!v) return gettext('in gebruik');
        var delen = [];
        if (v.in_gebruik_van) delen.push(zin(gettext('in gebruik sinds %(datum)s'), { datum: datumKort(v.in_gebruik_van) }));
        else delen.push(gettext('in gebruik'));
        if (v.gebakken && v.gebakken.dagen) delen.push(zin(gettext('%(n)s bakdagen'), { n: v.gebakken.dagen }));
        return delen.join(' · ');
    },

    /** Naam van de proef waar je in werkt (open of nog niet opgeslagen), anders ''. */
    proefInScherm: function () {
        if (this.nieuweProefNaam) return this.nieuweProefNaam;
        return this.openVersie && this.openVersie.status === 'proef' ? this.openVersie.naam : '';
    },

    /** Tweede regel in de titel van het proefkader (detail.html). */
    proefKaderStand: function () {
        return proefKaderZin({
            nieuw: !!this.nieuweProefNaam,
            dirty: this.isDirty || this.prodDirty,
            inGebruik: this.inGebruikNummer(),
        });
    },

    /** "In gebruik nemen" kan pas als de proef opgeslagen is en er niets meer openstaat. */
    kanInGebruikNemen: function () {
        return !!(this.openVersie && this.openVersie.status === 'proef') &&
            !this.nieuweProefNaam && !this.isDirty && !this.prodDirty && !this.isSaving;
    },
};

export { isVoordeeg, kopGetallen, kopMixin, proefKaderZin, verliesTekst };
