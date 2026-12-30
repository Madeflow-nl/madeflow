// @ts-nocheck
/**
 * In welke eenheid de bakker gewichten typt: gram of kilo (productowner 6 dec 2026, "1c" en "2a").
 * Een standaard voor het recept (in de wizard en in de kolomkop "Gewicht") en per regel een
 * knopje g/kg. Wat de bakker kiest blijft staan en springt nooit vanzelf om; zonder keuze
 * toont het scherm zoals altijd (vanaf 1000 g in kg). Een manier van typen, geen
 * receptwijziging: de keuze gaat direct naar de server (POST .../eenheden/), buiten de
 * receptversies, en vraagt geen proef (recipes/services/recept_eenheid.py).
 * Per regel op het regel-id (R9b1): twee regels met hetzelfde ingrediënt kunnen elk een eigen
 * keuze hebben. Een nieuwe regel heeft nog geen id: zijn keuze staat tot het opslaan op een
 * tijdelijke sleutel ("nieuw-<uid>") en gaat niet naar de server.
 * Een regel van een subrecept hoort bij dat subrecept (koude blik 9 dec 2026): zijn keuze gaat
 * naar /eenheden/ van het subrecept, met diens eigen standaard (``eenheden`` per subrecept in het
 * detail-antwoord); de ouder krijgt alleen zijn eigen regels. Weigert de server (400), dan meldt
 * het scherm dat en zet het die keuze terug op wat de server kent: een foute sleutel gaat niet
 * steeds opnieuw mee. Safari 14+ compatible.
 */

import { toast } from '../shared/errors.js';
import { apiPost } from '../shared/fetch.js';
import { gettext } from '../shared/taal.js';
import { gewichtEenheid } from './schermgram.js';

/** De sleutel van een regel: het regel-id (regelsleutel in recept_eenheid.py), anders tijdelijk. */
function regelsleutel(ing) {
    if (!ing) return '';
    if (ing.regel_id != null && ing.regel_id !== '') return String(ing.regel_id);
    return ing.uid != null && ing.uid !== '' ? 'nieuw-' + ing.uid : '';
}

/**
 * Waar een keuze heen gaat (pure functie, eindproef 9 dec 2026, de productowner "1a"): in een proef naar die
 * proef ({versie}); met receptversies aan en nog geen proef (een nieuwe proef die nog niet bestaat)
 * nergens (null: het scherm houdt hem vast tot de proef er is); anders naar het recept ({}).
 */
function eenheidDoel(s, recipeId) {
    if (recipeId || !s.versiesAan) return {};
    var v = s.openVersie;
    if (!v) return null;
    return v.status === 'proef' || v.status === 'gepland' ? { versie: v.id } : {};
}

/** In een proef: elke regel met een sleutel uit het proefdetail, ook negatief (pure functie). */
function proefRegels(regels) {
    var uit = {};
    Object.keys(regels || {}).forEach(function (k) { if (/^-?\d+$/.test(k) && k !== '0') uit[k] = regels[k]; });
    return uit;
}

/** Alleen de regels met een regel-id gaan naar de server (pure functie). */
function bewaarbareRegels(regels) {
    var uit = {};
    Object.keys(regels || {}).forEach(function (k) { if (/^\d+$/.test(k)) uit[k] = regels[k]; });
    return uit;
}

/**
 * De keuze uit het detail-antwoord (pure functie); een nieuw recept begint in gram. De regels van
 * de subrecepten staan er op hun eigen regel-id bij (een regel-id is uniek over alle recepten).
 */
function eenhedenUit(detail) {
    var e = (detail && detail.eenheden) || null;
    if (!e) return { standaard: detail ? '' : 'g', regels: {} };
    var regels = {};
    ((detail && detail.components) || []).forEach(function (c) {
        Object.assign(regels, (c.eenheden && c.eenheden.regels) || {});
    });
    return { standaard: e.standaard || '', regels: Object.assign(regels, e.regels || {}) };
}

/** Per subrecept zijn standaard uit het detail-antwoord (pure functie): {recept-id: 'g'|'kg'|''}. */
function kindStandaarden(detail) {
    var uit = {};
    ((detail && detail.components) || []).forEach(function (c) {
        if (c.child_recipe_id != null) uit[c.child_recipe_id] = (c.eenheden && c.eenheden.standaard) || '';
    });
    return uit;
}

/**
 * De bewaarbare keuzes per recept (pure functie): een regel van een kaart met een subrecept
 * (``linked_recipe_id``) bij dat subrecept, een eigen regel bij *eigen*. Een sleutel die op geen
 * kaart staat (een weggehaalde regel) gaat nergens heen. {recept-id: {regel-id: eenheid}}.
 */
function regelsPerRecept(cards, regels, eigen) {
    var uit = {};
    (cards || []).forEach(function (kaart) {
        var recept = kaart.linked_recipe_id || eigen;
        (kaart.ingredients || []).forEach(function (rij) {
            var sleutel = rij.regel_id != null ? String(rij.regel_id) : '';
            if (!/^\d+$/.test(sleutel) || !regels || !regels[sleutel]) return;
            uit[recept] = uit[recept] || {};
            uit[recept][sleutel] = regels[sleutel];
        });
    });
    return uit;
}

/** De keuze na wisselen van een regel (pure functie): gelijk aan de standaard valt weg. */
function metRegel(eenheden, ing, eenheid) {
    var regels = Object.assign({}, eenheden.regels || {});
    var sleutel = regelsleutel(ing);
    if (!sleutel) return eenheden;
    if (eenheid === eenheden.standaard) delete regels[sleutel];
    else regels[sleutel] = eenheid;
    return { standaard: eenheden.standaard || '', regels: regels };
}

/** Een regel om hem na opslaan terug te vinden: zijn recept, ingrediënt en naam. */
function _herken(kaart, rij) {
    return { recept: kaart.linked_recipe_id || 0, ingredient: rij.ingredient_id, naam: String(rij.name || '').trim().toLowerCase() };
}

/** Is *rij* (na herladen) de regel die *keuze* onthield? Op ingrediënt, zonder ingrediënt op naam. */
function _zelfde(keuze, kaart, rij) {
    if ((kaart.linked_recipe_id || 0) !== keuze.recept) return false;
    if (keuze.ingredient != null) return rij.ingredient_id === keuze.ingredient;
    return String(rij.name || '').trim().toLowerCase() === keuze.naam;
}

/**
 * Vóór opslaan (pure functie): de eigen keuze van regels zonder regel-id, met de regel-ids die er
 * al waren. Null als er geen is.
 */
function nieuweKeuzes(cards, eenheden) {
    var regels = (eenheden && eenheden.regels) || {};
    var bekend = {};
    var keuzes = [];
    (cards || []).forEach(function (kaart) {
        (kaart.ingredients || []).forEach(function (rij) {
            if (rij.regel_id != null && rij.regel_id !== '') bekend[rij.regel_id] = true;
            else if (regels['nieuw-' + rij.uid]) keuzes.push(Object.assign(_herken(kaart, rij), { eenheid: regels['nieuw-' + rij.uid] }));
        });
    });
    return keuzes.length ? { bekend: bekend, keuzes: keuzes } : null;
}

/**
 * Na herladen (pure functie): elke onthouden keuze op de eerste nieuwe regel (een regel-id dat er
 * vóór opslaan niet was) met hetzelfde recept en ingrediënt. {regel-id: eenheid}.
 */
function keuzesOpRegelId(onthouden, cards) {
    var uit = {};
    if (!onthouden) return uit;
    onthouden.keuzes.forEach(function (keuze) {
        (cards || []).some(function (kaart) {
            return (kaart.ingredients || []).some(function (rij) {
                var id = rij.regel_id;
                if (id == null || onthouden.bekend[id] || uit[String(id)] || !_zelfde(keuze, kaart, rij)) return false;
                uit[String(id)] = keuze.eenheid;
                return true;
            });
        });
    });
    return uit;
}

var eenheidState = function () {
    return { eenheden: { standaard: 'g', regels: {} } };
};

var eenheidMixin = {
    eenheidStandaard: function () {
        return (this.eenheden && this.eenheden.standaard) || '';
    },
    /** De eenheid van een regel: eigen keuze, anders de standaard, anders leeg (automatisch). */
    eenheidVanRij: function (ing) {
        var e = this.eenheden || {};
        var sleutel = regelsleutel(ing);
        return (sleutel && (e.regels || {})[sleutel]) || e.standaard || '';
    },
    /** Na het laden (common/load.js): de keuze van het recept en van zijn subrecepten. */
    _laadEenheden: function (detail) {
        this.eenheden = eenhedenUit(detail || {});
        this._kindStandaard = kindStandaarden(detail);
        var bekend = { eigen: ((detail && detail.eenheden) || {}).regels || {} };
        ((detail && detail.components) || []).forEach(function (c) {
            bekend[c.child_recipe_id] = (c.eenheden && c.eenheden.regels) || {};
        });
        this._eenheidBekend = bekend;
    },
    /** Het subrecept van de kaart waar *ing* op staat, of null voor een eigen regel. */
    _eenheidRecept: function (ing) {
        var sleutel = regelsleutel(ing);
        var kaart = (this.cards || []).find(function (c) {
            return (c.ingredients || []).some(function (rij) { return rij === ing || (sleutel && regelsleutel(rij) === sleutel); });
        });
        return (kaart && kaart.linked_recipe_id) || null;
    },
    /** Het knopje naast een gewicht: de regel van g naar kg of terug, bij zijn eigen recept. */
    wisselRijEenheid: function (ing) {
        if (!regelsleutel(ing)) return false;
        var nu = this.eenheidVanRij(ing) || gewichtEenheid(this.toonGram ? this.toonGram(ing) : ing.amount_grams);
        this.eenheden = metRegel(this.eenheden || {}, ing, nu === 'kg' ? 'g' : 'kg');
        var kind = this._eenheidRecept(ing);
        if (kind) this._bewaarKindEenheden(kind);
        else this._bewaarEenheden();
        return true;
    },
    /** De standaard van het recept (wizard, kolomkop); eigen regelkeuzes blijven staan. */
    zetStandaardEenheid: function (eenheid) {
        if (eenheid !== 'g' && eenheid !== 'kg') return false;
        var regels = {};
        var oud = (this.eenheden && this.eenheden.regels) || {};
        Object.keys(oud).forEach(function (k) { if (oud[k] !== eenheid) regels[k] = oud[k]; });
        this.eenheden = { standaard: eenheid, regels: regels };
        this._bewaarEenheden();
        return true;
    },
    eenheidKnopTitel: function () {
        return gettext('Wissel tussen gram en kilo');
    },
    /** Voor opslaan: de keuzes van nieuwe regels (zie _herlaadNaOpslaan in save.js). */
    _nieuweEenheden: function () {
        return nieuweKeuzes(this.cards, this.eenheden);
    },
    /** Na herladen: die keuzes op hun nieuwe regel-id, en naar de server. */
    _zetNieuweEenheden: function (onthouden) {
        var regels = keuzesOpRegelId(onthouden, this.cards);
        if (!Object.keys(regels).length) return Promise.resolve(null);
        this.eenheden = {
            standaard: this.eenheidStandaard(),
            regels: Object.assign({}, (this.eenheden && this.eenheden.regels) || {}, regels),
        };
        return this._bewaarEenheden();
    },
    /** Naar de server; een nieuw recept bewaart zijn keuze na de eerste opslag (save.js). Alleen
     * de eigen regels: die van een subrecept gaan naar dat subrecept (_bewaarKindEenheden). */
    _bewaarEenheden: function (recipeId) {
        var id = recipeId || this.recipeId;
        if (!id) return Promise.resolve(null);
        var doel = eenheidDoel(this, recipeId);
        if (doel === null) return Promise.resolve(null);
        if (doel.versie) {
            // In een proef: alles in één keer naar die proef, ook de regels van subrecepten.
            return this._postEenheden(id, this.eenheidStandaard(), proefRegels((this.eenheden || {}).regels), 'eigen', doel.versie);
        }
        var self = this;
        var per = regelsPerRecept(this.cards, (this.eenheden || {}).regels, id);
        var eigen = this._postEenheden(id, this.eenheidStandaard(), per[id] || {}, 'eigen');
        // Een nieuwe regel van een subrecept die na opslaan zijn regel-id kreeg (_zetNieuweEenheden).
        var kinden = recipeId ? [] : Object.keys(per).filter(function (r) { return String(r) !== String(id); });
        return Promise.all([eigen].concat(kinden.map(function (k) { return self._bewaarKindEenheden(k); })))
            .then(function (uit) { return uit[0]; });
    },
    /** De keuze van de regels van subrecept *kind* naar zijn eigen /eenheden/, met zijn standaard. */
    _bewaarKindEenheden: function (kind) {
        var doel = eenheidDoel(this);
        if (doel === null) return Promise.resolve(null);
        if (doel.versie) return this._bewaarEenheden();
        var per = regelsPerRecept(this.cards, (this.eenheden || {}).regels, this.recipeId);
        return this._postEenheden(kind, ((this._kindStandaard || {})[kind]) || '', per[kind] || {}, kind);
    },
    /** POST /eenheden/ van *recept*. Bij 400 een melding en de keuze van dat recept terug op wat
     * de server kent (*bekend*: 'eigen' of het subrecept-id, uit het laden of het laatste antwoord). */
    _postEenheden: function (recept, standaard, regels, bekend, versie) {
        var self = this;
        var body = versie ? { versie: versie, standaard: standaard, regels: regels } : { standaard: standaard, regels: regels };
        return apiPost('/recipes/api/recipes/' + recept + '/eenheden/', body)
            .then(function (antwoord) {
                var kent = self._eenheidBekend || (self._eenheidBekend = {});
                if (antwoord && antwoord.ok) {
                    kent[bekend] = ((antwoord.data && antwoord.data.eenheden) || {}).regels || {};
                    return antwoord;
                }
                toast('error', (antwoord && antwoord.data && antwoord.data.error) || gettext('Opslaan mislukt'));
                var over = Object.assign({}, (self.eenheden || {}).regels || {});
                Object.keys(regels).forEach(function (k) { delete over[k]; });
                self.eenheden = { standaard: self.eenheidStandaard(), regels: Object.assign(over, kent[bekend] || {}) };
                return antwoord;
            })
            .catch(function () { return null; });
    },
};

export { bewaarbareRegels, eenheidDoel, eenheidMixin, proefRegels, eenheidState, eenhedenUit, keuzesOpRegelId, kindStandaarden, metRegel, nieuweKeuzes, regelsPerRecept, regelsleutel };
