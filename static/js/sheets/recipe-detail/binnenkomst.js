/**
 * Binnenkomst en bekijkstand van het recept-detail-scherm (ADR-0023, commitplan
 * OVERZICHT_FASE_B_RUST R2; besluit productowner 27 nov 2026: "binnenkomst b").
 *
 * Met de schakelaar receptversies_aan opent elk recept in de bekijkstand, zonder venster
 * (klikproef 11 dec 2026 punt 12, Ruben L1 7 dec: het venster bij elke opening was een extra
 * klik voor wie alleen wil kijken). De kop-knop Wijzigen opent het venster: Bekijken
 * (voorop; Enter en Esc), Wijzigen in een nieuwe proef (naam meteen), of Verder met
 * een open proef. Zolang er geen proef open staat of klaarstaat, is het scherm
 * alleen-lezen (inLeesStand): de invoervelden zitten in een uitgeschakelde fieldset
 * en opslaan doet niets. Een nieuwe proef bestaat pas op de server bij de eerste
 * opslag (versies.js maakProefEnBewaar), zodat Wijzigen + Stoppen geen lege proef
 * achterlaat.
 *
 * Schakelaar uit of nieuw recept: geen venster, nooit alleen-lezen.
 *
 * Safari 14+ compatible.
 */

import { gettext } from '../shared/taal.js';
import { toast } from '../shared/errors.js';
import { datumKort } from './versies.js';

/** Alleen-lezen (pure functie): schakelaar aan, bestaand recept, geen proef open of klaar. */
function isLeesStand(state) {
    if (!state.versiesAan || !state.recipeId) return false;
    // Net gemaakt met "Variant maken": meteen wijzigen, zoals een nieuw recept.
    if (state.verseVariant) return false;
    if (state.nieuweProefNaam) return false;
    return !(state.openVersie && state.openVersie.status === 'proef');
}

/** Kwam het scherm van "Variant maken" (?variant=nieuw)? */
function verseVariantInUrl() {
    try { return new URLSearchParams(window.location.search).get('variant') === 'nieuw'; } catch (e) { return false; }
}

/** Kwam het scherm net van het aanmaken van een nieuw recept (?aangemaakt=1, save.js saveNew)? */
function netAangemaaktInUrl() {
    try { return new URLSearchParams(window.location.search).get('aangemaakt') === '1'; } catch (e) { return false; }
}

/** De parameters van binnenkomst uit de adresbalk: herladen of terug doet het niet nog eens. */
function _urlOpruimen() {
    try { window.history.replaceState(null, '', window.location.pathname); } catch (e) { /* oude browser */ }
}

/**
 * Gebruikt nog niets of niemand dit recept? (pure functie) Geen enkele versie, geen gekoppeld
 * product en niet in een ander recept. Zo is een recept dat "Variant maken" net maakte; alleen
 * dan mag ?variant=nieuw live opslaan. Een oude variant-URL uit de geschiedenis op een recept dat
 * intussen gebruikt wordt, opent het gewone venster (koude blik c0fc9a58e, laag).
 */
function isOngebruikt(versies, detail) {
    var d = detail || {};
    if ((versies || []).length) return false;
    if ((d.linked_products || []).length) return false;
    return !((d.used_in && d.used_in.recipes) || []).length;
}

/** Open proeven om mee verder te gaan (pure functie), nieuwste eerst. */
function openProeven(versies) {
    return (versies || [])
        .filter(function (v) { return v.status === 'proef'; })
        .slice()
        .sort(function (a, b) { return b.nummer - a.nummer; });
}

var binnenkomstMixin = {
    inLeesStand: function () {
        return isLeesStand(this);
    },

    inGebruikNummer: function () {
        var v = (this.versies || []).filter(function (x) { return x.status === 'in_gebruik'; })[0];
        return v ? v.nummer : 1;
    },

    versieDatumKort: function (iso) {
        return datumKort(iso);
    },

    proevenOmVerderTeGaan: function () {
        return openProeven(this.versies);
    },

    /** Na het eerste laden: alleen de binnenkomst-parameters afhandelen; geen venster. */
    _binnenkomstNaLaden: function () {
        if (this._binnenkomstGedaan) return;
        this._binnenkomstGedaan = true;
        if (verseVariantInUrl() && isOngebruikt(this.versies, this.lastDetail)) {
            this._startVerseVariant();
            return;
        }
        // Net aangemaakt (sessie Film, 7 dec 2026, bevinding 17): geen venster "v1 is in gebruik",
        // het recept staat er zoals na Bekijken. Wijzigen in de kop opent het venster wel.
        if (netAangemaaktInUrl()) {
            _urlOpruimen();
            return;
        }
        if (verseVariantInUrl()) _urlOpruimen();
    },

    /**
     * Net gemaakt met "Variant maken" (besluit productowner 7 dec 2026): geen venster, de naam staat
     * geselecteerd en de bakker voert alleen zijn extra's in. Het eerste opslaan gaat op het recept
     * zelf (er gebruikt het nog niemand), daarna is het een gewoon recept met versies.
     */
    /**
     * Na het eerste geslaagde opslaan van een verse variant: de pagina opnieuw openen, zodat de kop
     * de nieuwe naam toont en het recept verder gewoon met versies werkt.
     */
    _naOpslaanVerseVariant: function () {
        if (!this.verseVariant || this.isDirty || this.prodDirty) return;
        this.verseVariant = false;
        window.location.replace(window.location.pathname);
    },

    _startVerseVariant: function () {
        this.verseVariant = true;
        _urlOpruimen();
        setTimeout(function () {
            var veld = document.querySelector('[data-receptnaam]');
            if (veld) { veld.focus(); if (veld.select) veld.select(); }
        }, 0);
    },

    /** Kop-knop Wijzigen: hetzelfde venster, opnieuw. */
    wijzigen: function () {
        this.binnenkomstNaam = '';
        this.binnenkomstOpen = true;
    },

    kiesBekijken: function () {
        this.binnenkomstOpen = false;
    },

    kiesNieuweProef: function () {
        var naam = (this.binnenkomstNaam || '').trim();
        if (!naam) {
            toast('error', gettext('Geef de proef een naam.'));
            return;
        }
        this.nieuweProefNaam = naam;
        this.binnenkomstOpen = false;
    },

    kiesProef: async function (versieId) {
        this.binnenkomstOpen = false;
        await this.openVersieInScherm(versieId);
    },

    /** Kop-knop Stoppen: met niet-opgeslagen wijzigingen eerst vragen. */
    stoppen: async function () {
        if (this.isDirty || this.prodDirty) {
            this.stopVraagOpen = true;
            return;
        }
        await this._stopNu();
    },

    /** Terug naar de versie in gebruik, alleen-lezen; wijzigingen gaan weg. */
    _stopNu: async function () {
        this.stopVraagOpen = false;
        this.nieuweProefNaam = '';
        this.isDirty = false;
        this.prodDirty = false;
        await this.openVersieInScherm(null);
    },

    stopVerderWijzigen: function () {
        this.stopVraagOpen = false;
    },

    stopOpslaan: async function () {
        this.stopVraagOpen = false;
        await this.saveAll();
        // Opslaan kan om een keuze vragen (gedeeld subrecept) of mislukken: dan niet stoppen.
        if (!this.isDirty && !this.prodDirty) await this._stopNu();
    },
};

/** Begin-state (index.js). */
function binnenkomstState(state) {
    state.binnenkomstOpen = false;
    state.binnenkomstNaam = '';
    state.nieuweProefNaam = '';
    state.stopVraagOpen = false;
    state._binnenkomstGedaan = false;
    state.verseVariant = false;
    return state;
}

export { binnenkomstMixin, binnenkomstState, isLeesStand, isOngebruikt, openProeven };
