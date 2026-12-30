/**
 * Receptversies: venster "in gebruik nemen" met datumkeuze en gevolgen (ADR-0023, B11).
 *
 * Vandaag of een dag tot 14 dagen vooruit; de zin "tot en met ... bak je nog vN; vanaf ... vM"
 * en de gevolgen uit GET proeven/<id>/gevolgen/ (allergenen, declaratie, batch, raakt
 * ook, verouderde basis). Mixin op de Alpine-component van recipe-detail/index.js.
 * Safari 14+ compatible.
 */

import { apiGet, apiPost } from '../shared/fetch.js';
import { toast } from '../shared/errors.js';
import { gettext, zin } from '../shared/taal.js';
import { gewichtTekst } from './schermgram.js';
import { datumKort, productZin } from './versies.js';

var BASE = '/recipes/api/recipes/';
var DAGEN_VOORUIT = 14;

/** ISO-datum (jjjj-mm-dd) van *d* in lokale tijd. */
function isoDatum(d) {
    function twee(n) { return (n < 10 ? '0' : '') + n; }
    return d.getFullYear() + '-' + twee(d.getMonth() + 1) + '-' + twee(d.getDate());
}

/** Datumkeuzes vanaf vandaag (pure functie): [{waarde: '' = vandaag of iso, tekst}]. */
function datumOpties(vandaag, taal) {
    var uit = [{ waarde: '', tekst: gettext('Vandaag') }];
    for (var i = 1; i <= DAGEN_VOORUIT; i++) {
        var d = new Date(vandaag.getFullYear(), vandaag.getMonth(), vandaag.getDate() + i, 12);
        uit.push({
            waarde: isoDatum(d),
            tekst: d.toLocaleDateString(taal || 'nl', { weekday: 'short', day: 'numeric', month: 'short' }),
        });
    }
    return uit;
}

/** De dag vóór een iso-datum, als iso (pure functie). */
function dagErvoor(iso) {
    var d = new Date(iso + 'T12:00:00');
    d.setDate(d.getDate() - 1);
    return isoDatum(d);
}

/** Stuksgewicht zoals in een zin: één decimaal. */

var versieDatumMixin = {
    /** Open het venster voor *proef* (een versie uit de lijst of de open proef). */
    openDatumVenster: async function (proef) {
        if (!proef) return;
        if (this.openVersie && this.openVersie.id === proef.id && (this.isDirty || this.prodDirty)) {
            toast('error', gettext('Sla de proef eerst op.'));
            return;
        }
        var g = await apiGet(BASE + this.recipeId + '/proeven/' + proef.id + '/gevolgen/');
        if (!g) return;
        var huidig = (this.versies || []).filter(function (x) { return x.status === 'in_gebruik'; })[0];
        this.qvId = null;
        this.datumVenster = {
            proef: proef,
            gevolgen: g,
            huidigNummer: huidig ? huidig.nummer : null,
            opties: datumOpties(new Date(), document.documentElement.lang),
            datum: '',
        };
    },
    sluitDatumVenster: function () {
        this.datumVenster = null;
    },
    /** "Tot en met ma 30 nov bak je nog v2; vanaf di 1 dec v3." */
    datumZin: function () {
        var dv = this.datumVenster;
        if (!dv) return '';
        // Een proef staat in de lijst met zijn naam, niet met zijn nummer; "bak je v3" bij een
        // lijst met v4, v2, v1 was niet te volgen (klikproef 11 dec 2026, punt 7).
        if (dv.proef.status === 'proef') {
            if (!dv.datum) {
                return zin(gettext('Vanaf vandaag bak je proef “%(naam)s”; die heet dan v%(nieuw)s.'), {
                    naam: dv.proef.naam, nieuw: dv.proef.nummer,
                });
            }
            return zin(gettext('Tot en met %(tot)s bak je nog v%(oud)s; vanaf %(van)s proef “%(naam)s”, die dan v%(nieuw)s heet.'), {
                tot: datumKort(dagErvoor(dv.datum)),
                oud: dv.huidigNummer || '?',
                van: datumKort(dv.datum),
                naam: dv.proef.naam,
                nieuw: dv.proef.nummer,
            });
        }
        if (!dv.datum) {
            return zin(gettext('Vanaf vandaag bak je v%(nieuw)s.'), { nieuw: dv.proef.nummer });
        }
        return zin(gettext('Tot en met %(tot)s bak je nog v%(oud)s; vanaf %(van)s v%(nieuw)s.'), {
            tot: datumKort(dagErvoor(dv.datum)),
            oud: dv.huidigNummer || '?',
            van: datumKort(dv.datum),
            nieuw: dv.proef.nummer,
        });
    },
    /** De gevolgen als losse zinnen (allergenen, batch, raakt ook, verouderde basis). */
    datumGevolgen: function () {
        var dv = this.datumVenster;
        if (!dv) return [];
        var g = dv.gevolgen || {};
        var uit = [];
        // Codes uit de api ("nuts") als naam in de schermtaal (filmopname 7 dec 2026).
        var namen = this.allergeenNamen || {};
        var naam = function (code) { return namen[code] || code; };
        if (g.basis_is_huidig === false) uit.push({ waarschuwing: true, tekst: gettext('Let op: sinds deze proef is er een andere stand in gebruik genomen; die wordt overschreven.') });
        // Er is hooguit één geplande versie per recept: een eerdere planning gaat terug naar proef
        // (hertest bakkersproef 9 dec 2026).
        (g.terug_naar_proef || []).forEach(function (v) {
            uit.push({ waarschuwing: true, tekst: zin(gettext('v%(nummer)s, gepland vanaf %(datum)s, gaat terug naar proef.'), { nummer: v.nummer, datum: datumKort(v.ingangsdatum) }) });
        });
        if (g.allergenen_erbij && g.allergenen_erbij.length) uit.push({ waarschuwing: true, tekst: zin(gettext('Allergenen erbij: %(lijst)s'), { lijst: g.allergenen_erbij.map(naam).join(', ') }) });
        if (g.allergenen_eraf && g.allergenen_eraf.length) uit.push({ waarschuwing: false, tekst: zin(gettext('Allergenen eraf: %(lijst)s'), { lijst: g.allergenen_eraf.map(naam).join(', ') }) });
        // Recepten die dit recept gebruiken (variant, brood met dit voordeeg) krijgen de allergenen
        // ook; hun producten krijgen na in gebruik nemen een melding (bakkersproef 9 dec 2026).
        (g.gebruikers || []).forEach(function (r) {
            if (r.allergenen_erbij && r.allergenen_erbij.length) uit.push({ waarschuwing: true, tekst: zin(gettext('Ook in %(recept)s: %(lijst)s erbij'), { recept: r.naam, lijst: r.allergenen_erbij.map(naam).join(', ') }) });
            // De declaratie van hun producten verandert mee, ook zonder nieuw allergeen.
            if (r.declaratie_anders) uit.push({ waarschuwing: false, tekst: zin(gettext('Ook in %(recept)s: de ingrediëntendeclaratie verandert.'), { recept: r.naam }) });
        });
        if (g.declaratie_anders) uit.push({ waarschuwing: false, tekst: gettext('De ingrediëntendeclaratie verandert.') });
        // De batch (R16g; was het stuksgewicht van het recept), zoals de versielijst hem noemt.
        if (g.batch && g.batch.oud && g.batch.nieuw && g.batch.oud !== g.batch.nieuw) {
            uit.push({ waarschuwing: false, tekst: gettext('Batch') + ' ' + gewichtTekst(parseFloat(g.batch.oud)) + ' → ' + gewichtTekst(parseFloat(g.batch.nieuw)) });
        }
        (g.producten || []).forEach(function (w) {
            uit.push({ waarschuwing: false, tekst: productZin(w) });
        });
        if (g.raakt_ook && g.raakt_ook.length) uit.push({ waarschuwing: true, tekst: zin(gettext('Raakt ook: %(lijst)s'), { lijst: g.raakt_ook.join(', ') }) });
        if (g.fout) uit.push({ waarschuwing: true, tekst: g.fout });
        return uit;
    },
    bevestigDatum: async function () {
        var dv = this.datumVenster;
        if (!dv || this.isSaving) return;
        var body = { geladen_bijgewerkt: dv.gevolgen.bijgewerkt };
        if (dv.datum) body.ingangsdatum = dv.datum;
        this.isSaving = true;
        try {
            var result = await apiPost(BASE + this.recipeId + '/proeven/' + dv.proef.id + '/in-gebruik/', body);
            if (!result.ok) {
                toast('error', (result.data && result.data.error) || gettext('In gebruik nemen mislukt'));
                return;
            }
            this.datumVenster = null;
            if (dv.datum) {
                toast('success', zin(gettext('v%(nummer)s gaat in op %(datum)s'), { nummer: dv.proef.nummer, datum: datumKort(dv.datum) }));
            } else {
                toast('success', zin(gettext('v%(nummer)s is nu in gebruik'), { nummer: dv.proef.nummer }));
            }
            if (this.openVersie && this.openVersie.id === dv.proef.id) {
                await this.openVersieInScherm(null);
            } else {
                await this.laadVersies();
            }
        } finally {
            this.isSaving = false;
        }
    },
};

/** Begin-state (index.js). */
function versieDatumState(state) {
    state.datumVenster = null;
    return state;
}

export { dagErvoor, datumOpties, versieDatumMixin, versieDatumState };
