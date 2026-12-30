/**
 * Opslaan voor het recept-detail 1-scherm: één verzoek naar opslaan/ (R12b).
 *
 * De body is de lijst getypte wijzigingen met de kop (getypt.js); de server rekent en bewaart. Het
 * scherm bouwt geen eigen opslag-payload meer (plan oude invoer weg, O8).
 *
 * Safari 14+ compatible.
 */

import { apiPost, isTimeoutError } from '../shared/fetch.js';
import { toast } from '../shared/errors.js';
import { gettext, zin } from '../shared/taal.js';
import { alleenProductie } from './getypt-nieuw.js';

var STRUCTURE_URL = '/recipes/api/recipes/';  // + id + /opslaan/

var saveMixin = {
    /**
     * Eén POST naar opslaan/ (R12b): de lijst getypte wijzigingen met de kop, één transactie.
     * true bij succes (toast bij falen).
     */
    _postOpslaan: async function () {
        // Een net gekozen subrecept zonder gewicht: melden, niet opslaan (getypt.js). Anders gaf
        // de lijst een lege opslag met "opgeslagen" en was het subrecept weg.
        if (this._meldKoppelZonderGewicht()) return false;
        // De lijst getypte wijzigingen met de kop (R9b2, getypt.js); null = niet te bewerken.
        var body = this._lijstVerzoek(true);
        if (!body) return false;
        if (this.lastDetail && this.lastDetail.updated_at) body.loaded_updated_at = this.lastDetail.updated_at;
        var result = await apiPost(STRUCTURE_URL + this.recipeId + '/opslaan/', body);
        if (!result.ok) {
            toast('error', (result.data && result.data.error) || gettext('Opslaan mislukt'));
            return false;
        }
        // Verse guard-stand direct overnemen: een retry mag geen 409 krijgen op de eigen save.
        if (result.data && result.data.updated_at && this.lastDetail) {
            this.lastDetail.updated_at = result.data.updated_at;
        }
        return true;
    },

    /**
     * Herladen na opslaan. Een nieuwe regel met een eigen g/kg had nog geen regel-id: die keuze
     * gaat mee naar zijn nieuwe regel-id (eenheid.js), anders volgde hij na opslaan de standaard.
     */
    _herlaadNaOpslaan: async function () {
        var nieuw = this._nieuweEenheden ? this._nieuweEenheden() : null;
        await this.reloadAfterSave();
        if (nieuw) await this._zetNieuweEenheden(nieuw);
    },

    /** Opslaan (harnas en saveStructure). */
    _postStructure: function () {
        return this._postOpslaan();
    },

    /** Opslaan zonder productiewijziging (harnas); met een productiewijziging via saveAll. */
    saveStructure: async function () {
        if (this.isSaving || !this.recipeId) return;
        // Een getypte naam die nog geen ingrediënt is: eerst de modal (aanmaken is een keuze).
        if (this.controleerNieuweNamen && !(await this.controleerNieuweNamen())) return;
        // Staat er ook een productiewijziging klaar (bijv. het stuksgewicht dat in
        // 'Alleen dit ingrediënt' meebewoog), dan moet die mee: saveAll doet beide.
        if (this.prodDirty) {
            await this.saveAll();
            return;
        }
        this.isSaving = true;
        try {
            if (await this._postStructure()) {
                toast('success', gettext('Recept opgeslagen!'));
                this.isDirty = false;
                // Verse server-staat inladen (normalisaties, ids) en herrekenen.
                await this._herlaadNaOpslaan();
            }
        } catch (err) {
            if (isTimeoutError(err)) {
                toast('error', gettext('Opslaan timeout - probeer opnieuw'));
            } else {
                toast('error', zin(gettext('Opslaan mislukt: %(fout)s'), { fout: err.message }));
            }
        } finally {
            this.isSaving = false;
        }
    },

    /** Eerste opslag van een nieuw recept: create-endpoint + doorklik. */
    saveNew: async function () {
        if (this.isSaving) return;
        if (!this.recipeName || !this.recipeName.trim()) {
            toast('error', gettext('Geef het recept eerst een naam'));
            return;
        }
        if (this._meldKoppelZonderGewicht()) return;
        if (this.controleerNieuweNamen && !(await this.controleerNieuweNamen())) return;
        this.isSaving = true;
        try {
            // De lijst en de kop (O4): de server maakt het recept met de regel "leeg vel".
            var payload = this._lijstVerzoek(true);
            if (!payload) return;
            // Alleen een productiekeuze (per batch) en nog geen regel: dezelfde melding als de
            // server bij aanmaken, nu pas bij opslaan (bakkersproef hertest 10 dec 2026, oranje 11).
            if (!payload.wijzigingen.length || alleenProductie(payload.wijzigingen)) {
                toast('error', gettext('Voeg minstens één ingrediënt of subrecept toe.'));
                return;
            }
            var result = await apiPost('/recipes/api/recipes/create/', payload);
            if (result.ok && result.data && result.data.id) {
                // De keuze g of kg uit de wizard hoort bij het nieuwe recept (eenheid.js).
                if (this._bewaarEenheden) await this._bewaarEenheden(result.data.id);
                toast('success', gettext('Recept aangemaakt!'));
                this.isDirty = false;
                this.prodDirty = false;
                // ?aangemaakt=1: het scherm opent zonder het venster "v1 is in gebruik" (binnenkomst.js).
                window.location.href = '/recipes/' + result.data.id + '/?aangemaakt=1';
            } else {
                toast('error', (result.data && result.data.error) || gettext('Aanmaken mislukt'));
            }
        } catch (err) {
            toast('error', zin(gettext('Aanmaken mislukt: %(fout)s'), { fout: err.message }));
        } finally {
            this.isSaving = false;
        }
    },

    /**
     * Eén Opslaan-knop, één verzoek (R12b): alle getypte wijzigingen (recept en productie) en de
     * kop in één transactie; daarna één verse reload. Weigert de server, dan is niets bewaard en
     * blijven beide dirty-vlaggen staan.
     * Zonder recipeId is dit de eerste opslag van een nieuw recept.
     */
    saveAll: async function () {
        if (!this.recipeId) {
            await this.saveNew();
            return;
        }
        if (this.isSaving) return;
        if (!this.isDirty && !this.prodDirty) return;
        // De server weigerde de getypte wijziging (V-rest0, K3): opslaan blijft uit tot de bakker
        // het getal verbetert (getypt.js).
        if (this._lijstFout) {
            toast('error', this._lijstFout);
            return;
        }
        if (this.controleerNieuweNamen && !(await this.controleerNieuweNamen())) return;
        this.isSaving = true;
        try {
            if (!(await this._postOpslaan())) return;
            this.isDirty = false;
            this.prodDirty = false;
            toast('success', gettext('Recept opgeslagen!'));
            await this._herlaadNaOpslaan();
        } catch (err) {
            if (isTimeoutError(err)) {
                toast('error', gettext('Opslaan timeout - probeer opnieuw'));
            } else {
                toast('error', zin(gettext('Opslaan mislukt: %(fout)s'), { fout: err.message }));
            }
        } finally {
            this.isSaving = false;
        }
    },
};

export { saveMixin };
