/**
 * Receptversies: quickview-paneel per versie of proef (ADR-0023, PLAN_RECEPT_VERSIES B10).
 *
 * In de stijl van de bestelling: kop met pijlen, vakjes, wijzigingen in kaders en tegelknoppen
 * (In gebruik nemen via versie-datum.js, Openen, Zet terug, Vergelijk via versie-vergelijk.js,
 * Weggooien). Mixin op de Alpine-component van recipe-detail/index.js; versies.js levert de lijst.
 * Safari 14+ compatible.
 */

import { apiPost } from '../shared/fetch.js';
import { confirm, toast } from '../shared/errors.js';
import { gettext, zin } from '../shared/taal.js';
import { datumKort, versieStappen, wijzigingZin } from './versies.js';

var BASE = '/recipes/api/recipes/';

/** Herleidbaarheid (B12): hoe vaak er met deze versie gebakken is, uit de ovenmeldingen. */
function gebakkenVakjes(g) {
    if (!g.dagen) return [[gettext('Bakdagen'), gettext('nog niet gemeld')], [gettext('Laatst gebakken'), '-']];
    var stuks = zin(gettext('%(n)s st.'), { n: g.stuks });
    return [[gettext('Bakdagen'), g.dagen + ' · ' + stuks], [gettext('Laatst gebakken'), datumKort(g.laatste)]];
}

var versiePaneelMixin = {
    // ---- Quickview ----
    qvLijst: function () {
        return versieStappen(this.versies || [], this.openVersie ? this.openVersie.id : null);
    },
    qvVersie: function () {
        var lijst = this.qvLijst();
        for (var i = 0; i < lijst.length; i++) if (lijst[i].id === this.qvId) return lijst[i];
        return null;
    },
    qvPositie: function () {
        var lijst = this.qvLijst();
        for (var i = 0; i < lijst.length; i++) if (lijst[i].id === this.qvId) return i;
        return -1;
    },
    openQv: function (id) {
        this._qvTerug = document.activeElement;
        this.qvId = id;
    },
    sluitQv: function () {
        this.qvId = null;
        if (this._qvTerug && this._qvTerug.focus) this._qvTerug.focus();
    },
    qvStap: function (delta) {
        var lijst = this.qvLijst();
        var i = this.qvPositie() + delta;
        if (i >= 0 && i < lijst.length) this.qvId = lijst[i].id;
    },
    qvTitel: function (v) {
        if (!v) return '';
        return v.status === 'proef' ? v.naam : 'v' + v.nummer;
    },
    qvBadge: function (v) {
        if (!v) return { klasse: '', tekst: '' };
        if (v.status === 'proef') return { klasse: 'warning', tekst: v.isOpen ? gettext('Proef, open') : gettext('Proef') };
        if (v.status === 'gepland') return { klasse: 'neutral', tekst: gettext('Gepland') };
        if (v.status === 'in_gebruik') return { klasse: 'accent', tekst: gettext('In gebruik') };
        return { klasse: 'success', tekst: gettext('Eerder') };
    },
    /** De vier vakjes van het paneel: [[label, waarde], ...]. */
    qvVakjes: function (v) {
        if (!v) return [];
        var basis = v.basis_nummer ? 'v' + v.basis_nummer : '-';
        var door = v.door || '-';
        if (v.status === 'proef') {
            return [
                [gettext('Opgeslagen'), datumKort(v.bijgewerkt)],
                [gettext('Op basis van'), basis],
                [gettext('Door'), door],
                [gettext('Status'), v.isOpen ? gettext('open in het scherm') : gettext('bewaard')],
            ];
        }
        if (v.status === 'gepland') {
            return [
                [gettext('Gaat in op'), datumKort(v.ingangsdatum)],
                [gettext('Uit proef'), v.naam || '-'],
                [gettext('Door'), door],
                [gettext('Status'), gettext('gepland')],
            ];
        }
        var van = datumKort(v.in_gebruik_van || v.aangemaakt);
        var tot = v.status === 'in_gebruik' ? gettext('nu') : datumKort(v.in_gebruik_tot);
        var vakjes = [
            [gettext('In gebruik'), van + ' – ' + tot],
            [gettext('Door'), door],
            [gettext('Uit proef'), v.naam || '-'],
            [gettext('Op basis van'), basis],
        ];
        return v.gebakken ? vakjes.concat(gebakkenVakjes(v.gebakken)) : vakjes;
    },
    qvZinnen: function (v) {
        return v ? (v.wijzigingen || []).map(wijzigingZin) : [];
    },

    /** Openen: de versie of proef in het scherm; in gebruik = de live stand. */
    qvOpenen: function (v) {
        this.qvId = null;
        return this.openVersieInScherm(v.status === 'in_gebruik' ? null : v.id);
    },

    /** Zet terug: een nieuwe proef op basis van deze versie, en die openen. */
    qvZetTerug: async function (v) {
        var naam = zin(gettext('terug naar v%(nummer)s'), { nummer: v.nummer });
        var result = await apiPost(BASE + this.recipeId + '/proeven/', { naam: naam, basis_id: v.id });
        if (!result.ok) {
            toast('error', (result.data && result.data.error) || gettext('Terugzetten mislukt'));
            return;
        }
        this.qvId = null;
        toast('success', zin(gettext('Proef “%(naam)s” gemaakt; neem hem in gebruik om terug te gaan.'), { naam: naam }));
        await this.openVersieInScherm(result.data.id);
    },

    /** Vergelijk: de grammen van deze versie in de grijze kolom. */
    qvVergelijk: async function (v) {
        this.qvId = null;
        await this.zetVergelijk(v);
    },

    qvWeggooien: function (v) {
        var self = this;
        confirm({
            title: gettext('Proef weggooien'),
            desc: zin(gettext('Proef “%(naam)s” weggooien? De versie in gebruik blijft zoals hij is.'), { naam: v.naam }),
            confirmText: gettext('Weggooien'),
            danger: true,
            onConfirm: async function () {
                var result = await apiPost(BASE + self.recipeId + '/proeven/' + v.id + '/weggooien/', {});
                if (!result.ok) {
                    toast('error', (result.data && result.data.error) || gettext('Weggooien mislukt'));
                    return;
                }
                self.qvId = null;
                if (self.vergelijkId === v.id) self.stopVergelijk();
                if (self.openVersie && self.openVersie.id === v.id) {
                    self.isDirty = false;
                    self.prodDirty = false;
                    await self.openVersieInScherm(null);
                } else {
                    await self.laadVersies();
                }
            },
        });
    },

};

/** Begin-state (index.js). */
function versiePaneelState(state) {
    state.qvId = null;
    return state;
}

export { gebakkenVakjes, versiePaneelMixin, versiePaneelState };
