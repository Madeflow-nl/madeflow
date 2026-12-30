/**
 * Receptversies op het recept-detail-scherm (ADR-0023, PLAN_RECEPT_VERSIES B8b).
 *
 * Staat de schakelaar aan (detail.receptversies_aan), dan bewaart het scherm nooit meer
 * rechtstreeks: opslaan gaat naar de open proef (POST proeven/<id>/opslaan/). Zonder open proef
 * vraagt opslaan eerst een naam en maakt de proef. Een versie of proef openen herlaadt het
 * gewone detail-antwoord met ?versie=<id>, dus het scherm rekent en toont precies zoals bij een
 * recept. Gedeelde subrecepten zijn in een proef bewerkbaar; bij opslaan kiest de bakker per
 * subrecept "alleen dit recept" (eigen kopie) of "alle recepten".
 *
 * Schakelaar uit: alles hieronder delegeert naar het bestaande saveMixin.
 *
 * Safari 14+ compatible.
 */

import { apiGet, apiPost, isTimeoutError } from '../shared/fetch.js';
import { confirm, toast } from '../shared/errors.js';
import { gettext, zin } from '../shared/taal.js';
import { saveMixin } from './save.js';
import { gewichtTekst } from './schermgram.js';

var BASE = '/recipes/api/recipes/';

/**
 * De body voor proeven/<id>/opslaan/ met de getypte wijzigingen (R9c; pure functie): de lijst,
 * de kop, de getypte producten en de keuzes per gedeeld subrecept.
 */
function proefLijstBody(lijst, bijgewerkt, keuzes, producten) {
    var body = { wijzigingen: lijst.wijzigingen, geladen_bijgewerkt: bijgewerkt };
    // Naam, bereiding en voorraad (O2b): alleen als ze gewijzigd zijn.
    if (lijst.kop) body.kop = lijst.kop;
    if (producten && producten.length) body.producten = producten;
    if (keuzes && Object.keys(keuzes).length) body.subrecept_keuzes = keuzes;
    return body;
}

/** Wat opslaan doet: 'live' (schakelaar uit), 'proef' (open proef) of 'nieuw' (eerst een naam). */
function opslaanDoel(state) {
    if (!state.versiesAan || !state.recipeId || state.verseVariant) return 'live';
    if (state.openVersie && state.openVersie.status === 'proef') return 'proef';
    return 'nieuw';
}

var VELDNAMEN = {
    // De batch (R16g); het stuksgewicht van het recept staat niet meer in de versielijst.
    batch_g: function () { return gettext('batch'); },
    production_loss: function () { return gettext('productieverlies'); },
    bake_loss: function () { return gettext('bakverlies'); },
    default_quantity: function () { return gettext('aantal'); },
    batch_invoer: function () { return gettext('per batch'); },
    name: function () { return gettext('naam'); },
    notes: function () { return gettext('notities'); },
    category_id: function () { return gettext('categorie'); },
    prep_time_hours: function () { return gettext('bereidingstijd'); },
    input_mode: function () { return gettext('invoer'); },
    is_flour: function () { return gettext('meel'); },
    is_weekwater: function () { return gettext('weekwater'); },
    role: function () { return gettext('rol'); },
    is_main_dough_ingredient: function () { return gettext('hoofddeeg'); },
};
var EENHEDEN = { production_loss: '%', bake_loss: '%' };

function _getal(t) {
    if (t === null || t === undefined || t === '') return '';
    var n = parseFloat(t);
    if (isNaN(n)) return String(t);
    return String(Math.round(n * 100) / 100).replace('.', ',');
}

/**
 * Eén leesbare regel per verschil uit vergelijk_snapshots (pure functie).
 * "Water 70 → 72 %", "+ Zout 2 %", "− Rozijnen", "batch 6,500 kg → 6,566 kg" (gewichtTekst, zoals het scherm).
 * Niet alleen kleur: het teken + / − en de pijl dragen de betekenis (UI-anker rij 6).
 */
function wijzigingZin(w) {
    if (w.soort === 'stappen') return gettext('bereiding gewijzigd');
    if (w.soort === 'product') return productZin(w);
    if (w.veld === 'aanwezig') {
        if (w.oud === null) return '+ ' + w.naam + (w.nieuw ? ' ' + _getal(w.nieuw) + ' ' + w.eenheid : '');
        return '− ' + w.naam;
    }
    if (w.veld === 'maat') {
        // Gewichten zoals het scherm ze toont (kilo's vanaf 1000 g, schermgram.js); het opgeslagen %
        // van een pct-recept is van al het meel.
        if (w.gram_oud != null && w.gram_nieuw != null) {
            return w.naam + ' ' + gewichtTekst(w.gram_oud) + ' → ' + gewichtTekst(w.gram_nieuw);
        }
        return w.naam + ' ' + _getal(w.oud) + ' → ' + _getal(w.nieuw) + ' ' + w.eenheid;
    }
    var veld = VELDNAMEN[w.veld] ? VELDNAMEN[w.veld]() : w.veld;
    if (w.veld === 'batch_g') return veld + ' ' + gewichtTekst(parseFloat(w.oud)) + ' → ' + gewichtTekst(parseFloat(w.nieuw));
    var wie = w.naam ? w.naam + ': ' : '';
    if (typeof w.oud === 'boolean' || typeof w.nieuw === 'boolean') {
        return wie + veld + ' ' + (w.nieuw ? gettext('aan') : gettext('uit'));
    }
    if (w.veld === 'name' || w.veld === 'notes' || w.veld === 'category_id') return wie + veld + ' ' + gettext('gewijzigd');
    var eenheid = EENHEDEN[w.veld] ? ' ' + EENHEDEN[w.veld] : '';
    function waarde(x) {
        return x === null || x === undefined ? gettext('standaard') : _getal(x) + eenheid;
    }
    return wie + veld + ' ' + waarde(w.oud) + ' → ' + waarde(w.nieuw);
}

/**
 * Een productgetal dat met de versie meegaat (pure functie): "Boterkoek 42 → 40 per batch",
 * "Croissant 80 → 85 g per stuk". Leeg aantal = het aantal van het recept ("standaard").
 */
function productZin(w) {
    function waarde(x) {
        if (x === null || x === undefined) return gettext('standaard');
        return w.veld === 'weight_grams' ? x + ' g' : String(x);
    }
    var eind = w.veld === 'weight_grams' ? gettext('per stuk') : gettext('per batch');
    return w.naam + ' ' + waarde(w.oud) + ' → ' + waarde(w.nieuw) + ' ' + eind;
}

/** Korte datum in de taal van de pagina: "26 nov" (pure functie; leeg bij geen datum). */
function datumKort(iso, taal) {
    if (!iso) return '';
    var d = new Date(String(iso).length === 10 ? iso + 'T12:00:00' : iso);
    if (isNaN(d.getTime())) return '';
    return d.toLocaleDateString(taal || document.documentElement.lang || 'nl', { day: 'numeric', month: 'short' });
}

var VOLGORDE = { proef: 0, gepland: 1, in_gebruik: 2, eerder: 3 };

/**
 * De versielijst in weergavevolgorde (pure functie): proeven, gepland, in gebruik, eerder;
 * binnen elke groep nieuwste boven. Kindproeven van een ander hoofdrecept horen bij de proeven.
 */
function versieStappen(versies, openId) {
    return versies
        .filter(function (v) { return VOLGORDE[v.status] !== undefined; })
        .slice()
        .sort(function (a, b) { return (VOLGORDE[a.status] - VOLGORDE[b.status]) || (b.nummer - a.nummer); })
        .map(function (v) {
            var staat = v.status === 'in_gebruik' ? 'current' : (v.status === 'eerder' ? 'done' : 'upcoming');
            return Object.assign({}, v, {
                staat: staat,
                isOpen: v.id === openId,
                datum: datumKort(v.status === 'gepland' ? v.ingangsdatum : (v.in_gebruik_tot || v.bijgewerkt)),
                zinnen: (v.wijzigingen || []).map(wijzigingZin),
            });
        });
}

/**
 * De versielijst zoals de zijkolom hem toont (pure functie, wens productowner 5 dec 2026):
 * - een nieuwe proef die nog niet is opgeslagen staat er direct bovenaan als regel
 *   "niet opgeslagen" (id 'nieuw'; geen kaart om te openen, de proef bestaat nog niet);
 * - alleen de actieve versie heeft zijn wijzigingen open: de proef of versie die in het
 *   scherm staat, anders de versie in gebruik. De rest is dichtgeklapt; `wissel` draait
 *   dat per versie-id om (één klik).
 * opties: { openId, nieuweNaam, basisNummer, dirty, wissel: { <id>: true } }.
 */
function versieLijstScherm(versies, opties) {
    var o = opties || {};
    var wissel = o.wissel || {};
    var stappen = versieStappen(versies || [], o.openId || null);
    var actiefId = null;
    if (!o.nieuweNaam) {
        for (var i = 0; i < stappen.length; i++) {
            if (stappen[i].isOpen) actiefId = stappen[i].id;
        }
        if (actiefId === null) {
            for (var j = 0; j < stappen.length; j++) {
                if (stappen[j].status === 'in_gebruik') actiefId = stappen[j].id;
            }
        }
    }
    var lijst = stappen.map(function (v) {
        var standaardOpen = v.id === actiefId;
        return Object.assign(v, {
            nietOpgeslagen: !!(v.isOpen && v.status === 'proef' && o.dirty),
            uitgeklapt: wissel[v.id] ? !standaardOpen : standaardOpen,
        });
    });
    if (o.nieuweNaam) {
        lijst.unshift({
            id: 'nieuw', nummer: null, status: 'proef', naam: o.nieuweNaam, staat: 'upcoming',
            isOpen: true, nieuw: true, nietOpgeslagen: true, datum: '', zinnen: [],
            basis_nummer: o.basisNummer || null, uitgeklapt: true,
        });
    }
    return lijst;
}

var versiesMixin = {
    /** Na elk laden: schakelaar en open versie uit het detail-antwoord overnemen. */
    _versiesNaLaden: function () {
        var d = this.lastDetail || {};
        this.versiesAan = !!d.receptversies_aan;
        this.openVersie = d.versie || null;
        // Na opslaan of openen staan de getypte productgetallen in de proef (rekenblad).
        if (!this.isDirty && !this.prodDirty) this.maakGetypt = {};
        if (!this.openVersie) this.openVersieId = null;
        // Alleen met de schakelaar aan: uit = precies het gedrag van fase A (geen extra
        // reactieve wijziging op de kaarten tijdens het herladen).
        if (!this.versiesAan) return;
        for (var i = 0; i < this.cards.length; i++) {
            this.cards[i]._gedeeldBewerkbaar = true;
        }
        // Eerst de versielijst, dan de binnenkomst: met ?variant=nieuw beslist die lijst (open
        // proef?) of er live wordt opgeslagen. Zonder wachten was hij nog leeg (koude blik 7 dec 2026).
        var self = this;
        return Promise.resolve(this.laadVersies())
            .catch(function () { /* geen lijst: zoals voorheen, de binnenkomst gaat door */ })
            .then(function () { self._binnenkomstNaLaden(); });
    },

    versieLijst: function () {
        var basis = this.openVersie ? this.openVersie.nummer : this.inGebruikNummer();
        return versieLijstScherm(this.versies || [], {
            openId: this.openVersie ? this.openVersie.id : null,
            nieuweNaam: this.nieuweProefNaam,
            basisNummer: basis,
            dirty: this.isDirty || this.prodDirty,
            wissel: this.versieWissel,
        });
    },

    /** Wijzigingen van één versie open- of dichtklappen (één klik). */
    wisselVersie: function (id) {
        var w = Object.assign({}, this.versieWissel);
        if (w[id]) delete w[id];
        else w[id] = true;
        this.versieWissel = w;
    },

    /** Proefbanner: open proef weggooien (niets wordt hard verwijderd). */
    gooiOpenProefWeg: function () {
        var self = this;
        var proef = this.openVersie;
        if (!proef) return;
        confirm({
            title: gettext('Proef weggooien'),
            desc: zin(gettext('Proef “%(naam)s” weggooien? De versie in gebruik blijft zoals hij is.'), { naam: proef.naam }),
            confirmText: gettext('Weggooien'),
            danger: true,
            onConfirm: async function () {
                var result = await apiPost(BASE + self.recipeId + '/proeven/' + proef.id + '/weggooien/', {});
                if (!result.ok) {
                    toast('error', (result.data && result.data.error) || gettext('Weggooien mislukt'));
                    return;
                }
                self.isDirty = false;
                self.prodDirty = false;
                await self.openVersieInScherm(null);
            },
        });
    },

    /** Proefbanner: in gebruik nemen, met datumkeuze en gevolgen (versie-paneel.js). */
    neemOpenProefInGebruik: function () {
        return this.openDatumVenster(this.openVersie);
    },

    laadVersies: async function () {
        if (!this.versiesAan || !this.recipeId) return;
        var data = await apiGet(BASE + this.recipeId + '/versies/');
        this.versies = (data && data.versies) || [];
    },

    /** Open een versie of proef in het scherm (null = terug naar de versie in gebruik). */
    openVersieInScherm: function (versieId) {
        var self = this;
        var open = async function () {
            self.openVersieId = versieId || null;
            self.nieuweProefNaam = '';
            self.isDirty = false;
            self.prodDirty = false;
            await self.reloadAfterSave();
        };
        if (!this.isDirty && !this.prodDirty) return open();
        confirm({
            title: gettext('Niet-opgeslagen wijzigingen'),
            desc: gettext('Niet-opgeslagen wijzigingen gaan verloren. Doorgaan?'),
            confirmText: gettext('Doorgaan'),
            danger: true,
            onConfirm: open,
        });
        return undefined;
    },

    sluitProef: async function () {
        await this.openVersieInScherm(null);
    },

    saveStructure: async function () {
        if (opslaanDoel(this) === 'live') {
            await saveMixin.saveStructure.call(this);
            if (this._naOpslaanVerseVariant) this._naOpslaanVerseVariant();
            return undefined;
        }
        return this.saveAll();
    },

    saveAll: async function () {
        var doel = opslaanDoel(this);
        if (doel === 'live') {
            await saveMixin.saveAll.call(this);
            if (this._naOpslaanVerseVariant) this._naOpslaanVerseVariant();
            return undefined;
        }
        // Bekijkstand (binnenkomst.js): niets opslaan, ook niet via een sneltoets.
        if (this.inLeesStand && this.inLeesStand()) return;
        if (this.isSaving || (!this.isDirty && !this.prodDirty)) return;
        // Een net gekozen subrecept zonder gewicht: melden, niet opslaan (getypt.js).
        if (this._meldKoppelZonderGewicht && this._meldKoppelZonderGewicht()) return;
        // Een getypte naam die nog geen ingrediënt is: eerst de modal, ook naar een proef
        // (geannuleerd = niet opslaan; koude blik ecee1cee7, M2).
        if (this.controleerNieuweNamen && !(await this.controleerNieuweNamen())) return;
        if (doel === 'nieuw' && this.nieuweProefNaam) {
            // De naam kwam al uit het binnenkomst-venster.
            this.proefNaam = this.nieuweProefNaam;
            await this.maakProefEnBewaar();
            return;
        }
        if (doel === 'nieuw') {
            this.proefNaam = '';
            this.proefNaamOpen = true;
            return;
        }
        await this._bewaarProef({});
    },

    /** Naamvenster bevestigd: maak de proef (op basis van de open versie) en sla de stand erin op. */
    maakProefEnBewaar: async function () {
        var naam = (this.proefNaam || '').trim();
        if (!naam) {
            toast('error', gettext('Geef de proef een naam.'));
            return;
        }
        if (this._meldKoppelZonderGewicht && this._meldKoppelZonderGewicht()) return;
        // Ook hier de modal: het naamvenster kan open blijven terwijl de bakker verder typt (M2).
        if (this.controleerNieuweNamen && !(await this.controleerNieuweNamen())) return;
        // De server weigerde een getypt getal: geen lege proef aanmaken (koude blik 7f7b4953d, M5).
        if (this._lijstFout) {
            toast('error', this._lijstFout);
            return;
        }
        this.isSaving = true;
        try {
            var body = { naam: naam };
            if (this.openVersie) body.basis_id = this.openVersie.id;
            var result = await apiPost(BASE + this.recipeId + '/proeven/', body);
            if (!result.ok) {
                toast('error', (result.data && result.data.error) || gettext('Opslaan mislukt'));
                return;
            }
            this.proefNaamOpen = false;
            this.nieuweProefNaam = '';
            this.openVersieId = result.data.id;
            this.openVersie = { id: result.data.id, status: 'proef', naam: naam, nummer: result.data.nummer, bijgewerkt: result.data.bijgewerkt };
            // g of kg die de bakker koos voordat de proef bestond, nu naar de proef (eenheid.js;
            // eindproef 9 dec, de productowner "1a"). Vóór het opslaan: dat laadt de proef opnieuw.
            if (this._bewaarEenheden) await this._bewaarEenheden();
        } finally {
            this.isSaving = false;
        }
        await this._bewaarProef({});
    },

    /** Keuzevenster bevestigd: opnieuw opslaan met een keuze per gedeeld subrecept. */
    bevestigSubreceptKeuzes: async function () {
        var keuzes = {};
        for (var i = 0; i < this.subreceptKeuzes.length; i++) {
            var k = this.subreceptKeuzes[i];
            if (!k.keuze) {
                toast('error', gettext('Kies per gedeeld subrecept: alleen dit recept of alle recepten.'));
                return;
            }
            keuzes[String(k.id)] = k.keuze;
        }
        this.subreceptKeuzeOpen = false;
        await this._bewaarProef(keuzes);
    },

    _bewaarProef: async function (keuzes) {
        if (this._meldKoppelZonderGewicht()) return;
        var producten = this.maakProductenBody ? this.maakProductenBody() : [];
        // Getypte wijzigingen (R9c, getypt.js): de lijst op de stand van de proef.
        var lijst = this._lijstVerzoek(true);
        if (!lijst) return;
        if (this._lijstFout) {
            toast('error', this._lijstFout);
            return;
        }
        this.isSaving = true;
        try {
            var body = proefLijstBody(lijst, this.openVersie.bijgewerkt, keuzes, producten);
            var result = await apiPost(BASE + this.recipeId + '/proeven/' + this.openVersie.id + '/opslaan/', body);
            if (!result.ok) {
                var data = result.data || {};
                if (data.code === 'subrecept_keuze') {
                    this.subreceptKeuzes = (data.subrecepten || []).map(function (s) {
                        return { id: s.id, naam: s.naam, gebruikers: s.gebruikers || [], keuze: '' };
                    });
                    this.subreceptKeuzeOpen = true;
                    return;
                }
                toast('error', data.error || gettext('Opslaan mislukt'));
                return;
            }
            this.openVersie.bijgewerkt = result.data.bijgewerkt;
            this.isDirty = false;
            this.prodDirty = false;
            toast('success', zin(gettext('Proef “%(naam)s” opgeslagen'), { naam: this.openVersie.naam }));
            await this.reloadAfterSave();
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

/** Begin-state voor de versie-velden (index.js). */
function versieState(state) {
    state.versiesAan = false;
    state.versies = [];
    state.versieWissel = {};
    state.openVersieId = null;
    state.openVersie = null;
    state.proefNaam = '';
    state.proefNaamOpen = false;
    state.subreceptKeuzes = [];
    state.subreceptKeuzeOpen = false;
    return state;
}

export { datumKort, opslaanDoel, productZin, proefLijstBody, versieLijstScherm, versieStappen, versieState, versiesMixin, wijzigingZin };
