/**
 * Gevolg en meel in het receptscherm (ADR-0023, commitplan OVERZICHT_FASE_B_RUST R5; mockup
 * docs/mockups/recept_scherm_zo_wordt_het.html, akkoord productowner 27 nov 2026).
 *
 * - meetKaarten: meel, werkend water, hydratatie en allergenen over de hele boom zoals het
 *   scherm hem toont (rowGrams). Zelfde regels als de server (_hydration_summary): meel =
 *   regels met is_flour, water = categorie 'vloeistof' zonder weekwater, koppelregels tellen
 *   niet (hun subrecept staat als eigen kaart in de lijst).
 * - Onder de boom: "Meel totaal 551 g · hydratatie 67%".
 * - Gevolgkader (vast onderaan de structuurkaart) tegen de stand van vóór de eerste wijziging
 *   (terug.js bewaart die meting als _gevolgBegin): wat er veranderde, de batch voor en na
 *   (PLAN_RECEPT_BATCHGEWICHT, 4 dec 2026: in kilo's, met stuks of stuksgewicht), hydratatie,
 *   nieuwe allergenen, en de waarschuwing dat een getypt meelgewicht alle percentages verschuift.
 *
 * Safari 14+ compatible.
 */

import { gettext, ngettext, zin } from '../shared/taal.js';
import { gewichtEenheid, gewichtGetal, gewichtTekst, gewichtTekstIn, gramTekst } from './schermgram.js';
import { kgTekst } from './batchkop.js';
import { kopGetallen } from './kop.js';

/**
 * Hele stuks uit een hoeveelheid deeg (pure functie), of null zonder gewicht per stuk. Met een
 * marge van twee honderdste stuk: het stuksgewicht is op de cent afgerond, en 42 stuks uit
 * 6310 g werd anders 41 met 150 g "over" (koude blik 5 dec 2026). 123,7 blijft 123.
 */
function heleStuks(deeg, perStuk) {
    var d = parseFloat(deeg);
    var p = parseFloat(perStuk);
    if (!(p > 0) || !(d >= 0)) return null;
    return Math.floor(d / p + 0.02);
}

/** Eén decimaal met komma, zonder ",0" (pure functie): 67 -> "67", 73.46 -> "73,5". */
function eenDecimaal(n) {
    return String(Math.round(n * 10) / 10).replace('.', ',');
}

/**
 * Meting van de kaarten (pure functie). *gramVan(card, ing)* geeft de grammen zoals het
 * scherm ze toont. Per regel-uid: naam, grammen, percentage en of het een eigen regel is.
 * *toonVan(ing)* en *keer*: bij N keer het recept het getal van de server per regel (`toon`),
 * zodat Gevolg zegt wat het veld toont (klikproef 9 dec: 0,29 x 37 = 10,7 naast 10,9 g).
 */
function meetKaarten(cards, gramVan, hoofddeegId, toonVan, keer) {
    var m = { meel: 0, water: 0, deeg: 0, allergenen: [], regels: {}, meelUit: [], keer: keer > 1 && toonVan ? keer : 1 };
    for (var c = 0; c < (cards || []).length; c++) {
        var card = cards[c];
        var eigen = card.id === hoofddeegId;
        var meelHier = 0;
        for (var r = 0; r < (card.ingredients || []).length; r++) {
            var ing = card.ingredients[r];
            var g = gramVan(card, ing);
            if (eigen && g != null) m.deeg += g;
            if (ing.childRef) {
                // Koppelregel in het hoofddeeg: het voordeeg-gewicht zelf hoort in "wat veranderde"
                // (testbakkerij R7, A); meel, water en allergenen komen uit zijn eigen kaart.
                if (eigen) m.regels[ing.uid] = { naam: ing.name || '', gram: g, pct: ing.percentage, eigen: true, meel: false, koppel: true };
                continue;
            }
            m.regels[ing.uid] = { naam: ing.name || '', gram: g, pct: ing.percentage, eigen: eigen, meel: !!ing.is_flour };
            if (m.keer > 1) m.regels[ing.uid].toon = toonVan(ing);
            // Een regel zonder grammen (net toegevoegd) brengt zijn allergenen al wel mee.
            var a = ing.allergens || [];
            for (var i = 0; i < a.length; i++) if (m.allergenen.indexOf(a[i]) < 0) m.allergenen.push(a[i]);
            if (g == null) continue;
            if (ing.is_flour) { m.meel += g; meelHier += g; }
            if (ing.category === 'vloeistof' && !ing.is_weekwater) m.water += g;
        }
        if (!eigen && meelHier > 0 && card.name) m.meelUit.push(card.name);
    }
    m.hydratatie = m.meel > 0 ? (m.water / m.meel) * 100 : null;
    return m;
}

/**
 * De allergenen voor het zijpaneel (pure functie): wat de server bij het laatste opslaan afleidde,
 * aangevuld met de allergenen van de regels die nu in het scherm staan. Een nieuw recept met
 * 1000 g Speltbloem zei "geen allergenen afgeleid" tot na opslaan (klikproef 11 dec 2026, punt 6).
 * Nooit minder dan de server: een regel die eruit is, verdwijnt pas na opslaan uit het paneel
 * (een allergeen te veel tot opslaan is veilig, een te weinig niet).
 * *server*: [{code, label, sources}], *namen*: {code: naam in de schermtaal}.
 */
function allergenenMetRegels(server, cards, namen) {
    var uit = (server || []).map(function (a) { return { code: a.code, label: a.label, sources: (a.sources || []).slice() }; });
    var per = {};
    uit.forEach(function (a) { per[a.code] = a; });
    (cards || []).forEach(function (card) {
        (card.ingredients || []).forEach(function (ing) {
            if (ing.childRef) return;  // koppelregel: zijn allergenen staan op de kaart van het voordeeg
            (ing.allergens || []).forEach(function (code) {
                var a = per[code];
                if (!a) {
                    a = { code: code, label: (namen || {})[code] || code, sources: [] };
                    per[code] = a;
                    uit.push(a);
                }
                if (ing.name && a.sources.indexOf(ing.name) < 0) a.sources.push(ing.name);
            });
        });
    });
    return uit;
}

/** "a, b en c" (pure functie). */
function opsomming(namen) {
    if (namen.length < 2) return namen.join('');
    return zin(gettext('%(begin)s en %(laatste)s'), { begin: namen.slice(0, -1).join(', '), laatste: namen[namen.length - 1] });
}

/**
 * Het gewicht van *regel* zoals het op het scherm staat bij weergave *f* (10x, ...): bij Nx het
 * getal van de server als de meting op dit aantal is gedaan, anders N keer 1x (pure functie).
 * *deel*: 'getal' of 'eenheid' voor een zin die de eenheid één keer noemt; anders getal en eenheid.
 * De enige plek waar een gevolgzin een gewicht omzet (Gevolg en het venster bij een %).
 */
function tekst(regel, stand, f, deel) {
    var toon = stand.keer === f && f > 1 ? regel.toon : null;
    var gram = toon != null ? toon : (regel.gram || 0) * f;
    if (deel === 'getal') return gewichtGetal(gram);
    if (deel === 'eenheid') return gewichtEenheid(gram);
    return gewichtTekst(gram);
}

/** Zinnen over de regels (pure functie): veranderd, erbij, weg. */
function regelZinnen(begin, nu, schaal) {
    // *schaal*: de weergave-keuze (10x, ...); de zinnen noemen de gewichten zoals ze er staan.
    var f = schaal > 0 ? schaal : 1;
    var zinnen = [];
    var uid;
    for (uid in nu.regels) {
        if (!Object.prototype.hasOwnProperty.call(nu.regels, uid)) continue;
        var n = nu.regels[uid];
        var b = begin.regels[uid];
        if (!b) {
            // Pas met grammen: een regel die je nog benoemt is geen wijziging (testbakkerij R7, D).
            if (n.naam && n.gram > 0) zinnen.push(zin(gettext('%(naam)s erbij: %(gewicht)s'), { naam: n.naam, gewicht: tekst(n, nu, f) }));
        } else if (b.gram != null && n.gram != null && tekst(b, begin, f) !== tekst(n, nu, f)) {
            zinnen.push(zin(gettext('%(naam)s %(oud)s → %(nieuw)s'), { naam: n.naam, oud: tekst(b, begin, f), nieuw: tekst(n, nu, f) }));
        }
    }
    for (uid in begin.regels) {
        if (Object.prototype.hasOwnProperty.call(begin.regels, uid) && !nu.regels[uid] && begin.regels[uid].naam) {
            zinnen.push(zin(gettext('%(naam)s weg'), { naam: begin.regels[uid].naam }));
        }
    }
    return zinnen;
}

/**
 * Voordegen (koppelregels van het hoofddeeg) die in gram meeschoven tussen *begin* en *nu*
 * (pure functie; metingen van meetKaarten). Per voordeeg naam, het percentage van vóór de
 * wijziging en de grammen voor en na zoals Gevolg ze noemt. Voor het venster bij een %
 * (typuitleg.js; de productowner 10 dec 2026, "1a": desem 60 → 59 g moet het venster zelf zeggen).
 */
function voordeegMee(begin, nu, schaal) {
    var f = schaal > 0 ? schaal : 1;
    var uit = [];
    if (!begin || !nu) return uit;
    for (var uid in nu.regels) {
        if (!Object.prototype.hasOwnProperty.call(nu.regels, uid)) continue;
        var n = nu.regels[uid];
        var b = begin.regels[uid];
        if (!n.koppel || !b || b.gram == null || n.gram == null) continue;
        // Dezelfde getallen als Gevolg (tekst): het scherm rekent hier niets zelf.
        var nieuw = tekst(n, nu, f);
        if (tekst(b, begin, f) === nieuw) continue;
        var pct = parseFloat(b.pct);
        var zelfde = tekst(b, begin, f, 'eenheid') === tekst(n, nu, f, 'eenheid');
        uit.push({
            naam: n.naam,
            pct: pct > 0 ? eenDecimaal(pct) : null,
            // "60 → 59 g": de eenheid één keer als beide in dezelfde eenheid staan.
            oud: zelfde ? tekst(b, begin, f, 'getal') : tekst(b, begin, f),
            nieuw: nieuw,
        });
    }
    return uit;
}

/**
 * Typte de bakker het gewicht van een meelregel in het hoofddeeg (pure functie)? Dan verschuiven
 * alle percentages terwijl de andere gewichten blijven staan; dat is het enige geval waarin een
 * regel die hij niet aanraakte een ander percentage krijgt.
 */
function bloemInGrammen(begin, nu, getypt) {
    for (var uid in nu.regels) {
        if (!Object.prototype.hasOwnProperty.call(nu.regels, uid)) continue;
        var n = nu.regels[uid];
        var b = begin.regels[uid];
        if (!n.eigen || !n.meel || !getypt || getypt[uid] !== 'gram') continue;
        if (b && b.gram != null && n.gram != null && gewichtTekst(b.gram) !== gewichtTekst(n.gram)) return true;
    }
    return false;
}

/**
 * De zinnen over de batch (pure functie). *b* en *n*: meting vóór en nu.
 */
function batchZinnen(b, n, schaal, schaalBegin) {
    // *schaal*: de weergave-keuze (10x, ...), alleen voor het deeg bij per stuk.
    // *schaalBegin*: dezelfde keuze met de factor van het begin. Per stuk telt de weergave in
    // stuks van het product; een ander gewicht per stuk verschuift de factor, en dan stond er
    // "Deeg blijft 1,070 kg" bij een stuk dat 1,150 kg werd (sessie Film, 7 dec 2026).
    var f = schaal > 0 ? schaal : 1;
    var fb = schaalBegin > 0 ? schaalBegin : f;
    var zinnen = [];
    if (!n.batch) {
        // Per stuk is er geen batch: het kader noemt het deeg zoals het op het scherm staat, dus
        // mee met de weergave-keuze. Eerst stond er "Batch 1,21 → 1,23 kg" terwijl het scherm op
        // 10x stond met 12,075 → 12,285 kg (klikproef Masteluin, 6 dec 2026).
        var deegOud = gewichtTekst(b.deeg * fb);
        var deegNieuw = gewichtTekst(n.deeg * f);
        if (deegOud === deegNieuw) {
            zinnen.push(zin(gettext('Deeg blijft %(gewicht)s'), { gewicht: deegNieuw }));
            return zinnen;
        }
        zinnen.push(zin(gettext('Deeg %(oud)s → %(nieuw)s'), { oud: deegOud, nieuw: deegNieuw }));
    } else {
        // Gelijk zoals het er staat: in kilo's. Zout van 11 naar 13 g op één brood gaf anders
        // "Batch 0,92 → 0,92 kg" (koude blik 5 dec 2026).
        if (gewichtTekst(b.deeg) === gewichtTekst(n.deeg)) {
            zinnen.push(zin(gettext('Batch blijft %(kg)s kg'), { kg: kgTekst(n.deeg) }));
            return zinnen;
        }
        // Een klein verschil dat in twee decimalen kilo wegvalt (14 g zout op 6 kg) staat er precies:
        // "Batch 6,000 kg → 6,002 kg". Eerst stond er "Batch blijft 6,00 kg" naast de hint "de batch
        // verandert mee" (klikproef 6 dec 2026).
        if (kgTekst(b.deeg) === kgTekst(n.deeg)) {
            zinnen.push(zin(gettext('Batch %(oud)s → %(nieuw)s'), { oud: gewichtTekst(b.deeg), nieuw: gewichtTekst(n.deeg) }));
        } else {
            zinnen.push(zin(gettext('Batch %(oud)s → %(nieuw)s kg'), { oud: kgTekst(b.deeg), nieuw: kgTekst(n.deeg) }));
        }
    }
    if (n.batch && n.producten && n.producten.length) {
        // Per batch met producten: de stuks staan op het product, niet op het recept. Eerst stond
        // er "De batch blijft 1 stuks; een stuk wordt 2480 → 2527 g" bij een plaat van 50
        // (bakkersproef hertest 10 dec 2026, oranje 8).
        zinnen = zinnen.concat(productZinnen(b.producten || [], n.producten));
    } else if (n.batch && n.aantal > 1 && b.stuk != null && n.stuk != null && gramTekst(b.stuk) !== gramTekst(n.stuk)) {
        zinnen.push(zin(gettext('De batch blijft %(aantal)s stuks; een stuk wordt %(oud)s → %(nieuw)s g.'), {
            aantal: n.aantal, oud: gramTekst(b.stuk), nieuw: gramTekst(n.stuk),
        }));
    } else if (!n.batch && b.stuk > 0 && n.stuk > 0 && gramTekst(b.stuk) !== gramTekst(n.stuk)) {
        // Per stuk zonder kuip: een getypt gewicht maakt het stuk zwaarder, het aantal blijft
        // (PLAN_RECEPT_STUK_OF_BATCH, besluit 1c). Anders stond er "1 stuks van 88 g (was 0)".
        zinnen.push(zin(gettext('Het stuk wordt %(oud)s → %(nieuw)s g.'), {
            oud: gramTekst(b.stuk), nieuw: gramTekst(n.stuk),
        }));
    } else if (!n.batch && n.stuk > 0 && n.factor > 0) {
        var per = n.stuk * n.factor;
        var stuks = heleStuks(n.deeg, per);
        var was = heleStuks(b.deeg, per);
        // Alleen als het aantal hele stuks verandert: 14 g bloemen erbij op één brood van 800 g
        // blijft één brood, en "Dat is 1 stuks (was 1)" zegt dan niets.
        if (stuks !== was) {
            zinnen.push(zin(gettext('Dat is %(stuks)s stuks van %(stuk)s g (was %(was)s).'), {
                stuks: stuks, stuk: gramTekst(n.stuk), was: was,
            }));
        }
    }
    return zinnen;
}

/**
 * Per product met stuks per batch (pure functie): stuks en afwegen per stuk, als er iets
 * verandert. *voor*, *nu*: [{id, naam, stuks, afwegen}].
 */
function productZinnen(voor, nu) {
    var oud = {};
    voor.forEach(function (p) { oud[p.id] = p; });
    var zinnen = [];
    nu.forEach(function (p) {
        var o = oud[p.id];
        if (!o || !(p.stuks > 0) || !(p.afwegen > 0) || !(o.afwegen > 0)) return;
        var stuksAnders = o.stuks !== p.stuks;
        var afwegenAnders = gramTekst(o.afwegen) !== gramTekst(p.afwegen);
        if (!stuksAnders && !afwegenAnders) return;
        zinnen.push(zin(gettext('%(naam)s: %(stuks)s stuks per batch; afwegen per stuk %(oud)s → %(nieuw)s g.'), {
            naam: p.naam,
            stuks: stuksAnders && o.stuks > 0 ? o.stuks + ' → ' + p.stuks : p.stuks,
            oud: gramTekst(o.afwegen),
            nieuw: gramTekst(p.afwegen),
        }));
    });
    return zinnen;
}

/** Een getal uit de lijst in gram ('kg' maal 1000); NaN zonder getal. Pure functie. */
function lijstGram(w) {
    var g = parseFloat(String(w.waarde).replace(',', '.'));
    return w.eenheid === 'kg' ? g * 1000 : g;
}

/**
 * Een batch getypt vóór de eerste eigen regel met een gewicht (pure functie, lijst van
 * getypt.js): op een leeg recept krijgt die regel dan de hele batch (recept_leeg_vel.py, rood 4).
 * {sleutel, getypt, batch} in gram, of null als er niets verspringt.
 */
function batchVoorEersteRegel(lijst) {
    var batch = null;
    for (var i = 0; i < (lijst || []).length; i++) {
        var w = lijst[i];
        if (w.veld === 'batch') batch = lijstGram(w);
        var regel = !w.kind && (w.veld === 'nieuwe_regel' || w.veld === 'regel') && (w.eenheid === 'g' || w.eenheid === 'kg');
        if (!regel || !(lijstGram(w) > 0)) continue;
        var getypt = lijstGram(w);
        if (!(batch > 0) || gramTekst(batch) === gramTekst(getypt)) return null;
        return { sleutel: w.sleutel, getypt: getypt, batch: batch };
    }
    return null;
}

/** De zin bij batchVoorEersteRegel (pure functie); *naam*: de naam van die regel. */
function batchSprongZin(sprong, naam) {
    var batch = gewichtTekst(sprong.batch);
    return zin(gettext('Je typte de batch (%(batch)s) vóór de eerste regel. Daarom krijgt %(naam)s de hele batch: %(batch)s in plaats van %(getypt)s. Wat je daarna typt, houdt zijn gewicht en de batch groeit mee.'), {
        batch: batch, naam: naam || gettext('de eerste regel'), getypt: gramTekst(sprong.getypt) + ' g',
    });
}

/**
 * Wat _getypt onthoudt bij een getypt percentage (pure functie): het getal, anders 'pct'.
 * Komt van feature (da0974ca0, de gele melding bij een zelf getypt percentage). Die melding is
 * hier vervangen door bloemInGrammen, dat alleen naar 'gram' kijkt; de functie blijft omdat
 * index.js hem op beide takken zo aanroept.
 */
function getyptPct(rij) {
    var pct = parseFloat(String(rij.percentage).replace(',', '.'));
    return isNaN(pct) ? 'pct' : pct;
}

/**
 * V-gevolg (R12b; tekst akkoord productowner 8 dec, 1a): een basisdeeg of subrecept dat in andere
 * recepten zit. *recepten* = `used_in.recipes` van het detail-antwoord (alleen de eigen bakkerij,
 * recipe_detail_context). Pure functie; '' als het deeg nergens in zit.
 */
function deegZitIn(recepten) {
    var lijst = recepten || [];
    if (!lijst.length) return '';
    return zin(ngettext(
        'Dit deeg zit in %(aantal)s recept (%(namen)s). Daar schuiven de grammen mee; het werkvel ook.',
        'Dit deeg zit in %(aantal)s recepten (%(namen)s). Daar schuiven de grammen mee; het werkvel ook.',
        lijst.length
    ), { aantal: lijst.length, namen: lijst.map(function (r) { return r.name; }).join(', ') });
}

var gevolgMixin = {
    /** Regel boven de opslagknop bij wijzigen: waar dit deeg nog meer in zit (V-gevolg). */
    vGevolgTekst: function () {
        if (!this.recipeId || (this.inLeesStand && this.inLeesStand())) return '';
        var d = this.lastDetail || {};
        return deegZitIn(d.used_in && d.used_in.recipes);
    },

    /** Was het recept leeg bij openen (nieuw, of opgeslagen zonder regels en subrecepten)? */
    _leegVel: function () {
        if (!this.recipeId) return true;
        var d = this.lastDetail || {};
        return !(d.ingredients || []).length && !(d.components || []).length;
    },

    /** De naam van de nieuwe regel met tijdelijke sleutel *sleutel*; '' als die er niet is. */
    _naamVanSleutel: function (sleutel) {
        for (var i = 0; i < (this.cards || []).length; i++) {
            var rijen = this.cards[i].ingredients || [];
            for (var j = 0; j < rijen.length; j++) {
                if (rijen[j]._nieuwSleutel === sleutel) return rijen[j].name || '';
            }
        }
        return '';
    },

    _meetStand: function () {
        var self = this;
        var hoofddeeg = this._hoofddeegCard();
        // Bij N keer het recept ook het getal van de server per regel (weergave.js, toonGram).
        var keer = this.weergaveGetoond ? this.weergaveGetoond() : 1;
        var toonVan = keer > 1 && this.toonGram ? function (ing) { return self.toonGram(ing); } : null;
        var m = meetKaarten(this.cards, function (card, ing) { return self.rowGrams(card, ing); }, hoofddeeg ? hoofddeeg.id : null, toonVan, keer);
        var k = kopGetallen(this);
        m.naBakken = k && !k.batch && this._heeftStuksgewicht() ? k.naBakken : null;
        // Voor de batchzinnen: per batch het afgeleide stuksgewicht, per stuk het vaste.
        m.batch = !!(k && k.batch);
        // Per stuk met een product staat het eindgewicht van het recept niet op het scherm (maak.js):
        // de productie rekent met het productgewicht, dus geen zin "Het stuk wordt 243 → 250 g".
        var metProduct = !!(k && !k.batch && this.maakSoort && this.maakSoort() === 'producten');
        m.stuk = k && !metProduct && (k.batch || this._heeftStuksgewicht()) ? k.naBakken : null;
        m.aantal = k ? k.aantal : null;
        // Per batch: de stuks en het afweeggewicht per product (productZinnen).
        m.producten = m.batch ? (this.rekenbladProducten || []).filter(function (p) {
            return !p.per_stuk && p.stuks > 0;
        }).map(function (p) {
            return { id: p.id, naam: p.naam, stuks: p.stuks, afwegen: parseFloat(p.afwegen) };
        }) : null;
        m.factor = k ? k.factor : null;
        return m;
    },

    /** "Meel totaal 29,762 kg · hydratatie 67%" onder de boom; null zonder meel. */
    meelRegel: function () {
        if (!this.recipeId) return null;
        var m = this._meetStand();
        if (!(m.meel > 0)) return null;
        return {
            // In de eenheid van het recept, zoals het subtotaal (klikproef 9 dec).
            // Bij N keer het recept het meel van de server (weergave.js).
            meel: gewichtTekstIn(this.weergaveMeel ? this.weergaveMeel(m.meel) : m.meel, this.eenheidStandaard ? this.eenheidStandaard() : ''),
            hydratatie: m.hydratatie != null ? eenDecimaal(m.hydratatie) : null,
            uit: opsomming(m.meelUit).toLowerCase(),
        };
    },

    /**
     * Hydratatie voor het productieblok en "Over dit recept": zoals het scherm nu staat, gelijk
     * aan de meelregel (testbakkerij R7, B). Zonder meel op het scherm: wat de server rekende.
     */
    hydratatieTekst: function () {
        var m = this.recipeId && this.cards ? this._meetStand() : null;
        if (m && m.meel > 0 && m.hydratatie != null) return eenDecimaal(m.hydratatie);
        var h = this.sideHydration && this.sideHydration();
        var p = h ? parseFloat(h.percentage) : NaN;
        return isNaN(p) ? '' : eenDecimaal(p);
    },

    heeftGevolg: function () {
        return !!this._gevolgBegin && this._historie.length > 0;
    },

    gevolgZinnen: function () {
        if (!this.heeftGevolg()) return [];
        var b = this._gevolgBegin;
        var n = this._meetStand();
        // De zinnen noemen de gewichten zoals ze er staan: bij N keer het recept N keer (weergave.js).
        var f = this.weergaveGetoond ? this.weergaveGetoond() : 1;
        var zinnen = regelZinnen(b, n, f);
        // Een leeg recept met de batch vóór de eerste regel: zeg waarom die regel de batch werd
        // (bakkersproef f87a5ff34, 10 dec 2026, oranje 1; het gedrag zelf blijft).
        var sprong = this._leegVel() ? batchVoorEersteRegel(this._lijst) : null;
        if (sprong) zinnen.unshift(batchSprongZin(sprong, this._naamVanSleutel(sprong.sleutel)));
        zinnen = zinnen.concat(batchZinnen(b, n, f, f));
        if (b.hydratatie != null && n.hydratatie != null && eenDecimaal(b.hydratatie) !== eenDecimaal(n.hydratatie)) {
            zinnen.push(zin(gettext('Hydratatie %(oud)s → %(nieuw)s%'), { oud: eenDecimaal(b.hydratatie), nieuw: eenDecimaal(n.hydratatie) }));
        }
        return zinnen;
    },

    gevolgLetOp: function () {
        if (!this.heeftGevolg()) return [];
        var b = this._gevolgBegin;
        var n = this._meetStand();
        var letOp = [];
        var erbij = n.allergenen.filter(function (a) { return b.allergenen.indexOf(a) < 0; });
        if (erbij.length) {
            var namen = this.allergeenNamen || {};
            var naam = function (code) { return namen[code] || code; };
            // Zonder receptversies gaat Opslaan meteen live (koude blik R4-R6, 3).
            var tekst = this.versiesAan
                ? gettext('Allergenen: %(was)s + %(erbij)s. Etiket en webshop krijgen dit pas als je de proef in gebruik neemt.')
                : gettext('Allergenen: %(was)s + %(erbij)s. Na opslaan gelden ze meteen voor etiket en webshop.');
            letOp.push(zin(tekst, { was: opsomming(b.allergenen.map(naam)) || '-', erbij: opsomming(erbij.map(naam)) }));
        }
        if (bloemInGrammen(b, n, this._getypt)) {
            letOp.push(gettext('Je wijzigde de bloem in grammen. Daardoor verschuiven alle percentages; de gewichten van de andere regels blijven staan.'));
        }
        return letOp;
    },
};

export { allergenenMetRegels, batchSprongZin, batchVoorEersteRegel, batchZinnen, productZinnen, bloemInGrammen, heleStuks, deegZitIn, opsomming, eenDecimaal, getyptPct, gevolgMixin, meetKaarten, regelZinnen, voordeegMee };
