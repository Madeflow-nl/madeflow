/**
 * Het blok "Wat maak je per keer" van het receptscherm (PLAN_RECEPT_STUK_OF_BATCH deel B;
 * mockup v3 in de vault, mockup-per-stuk-per-batch-v2-5-dec-2026.html, akkoord productowner 5 dec 2026).
 *
 * Eén vraag bovenaan: "Maak je altijd dezelfde hoeveelheid deeg?" Ja = per batch (de kuip ligt
 * vast, per product de stuks; het stuksgewicht volgt), nee = per stuk (per product het gewicht;
 * het deeg volgt de bestellingen, er is geen kuip).
 *
 * De getallen per product komen van de server (rekenblad, `producten`; zelfde functie als
 * productie). Dit bestand rekent niets om, het zet ze alleen in regels en zinnen (ADR-0027).
 * De producten komen met het rekenblad mee en volgen zo ook een wijziging direct.
 *
 * Rustiger (klikproef productowner 6 dec 2026, mockup-blok-rustiger-6-dec-2026.html in de vault, deel A):
 * bij Bekijken alleen een overzicht van één of twee regels, zonder vraag, uitleg of invulvak. De
 * vraag, de kuip en de tabel staan er alleen bij wijzigen (een proef, of de schakelaar uit).
 * Stuks per batch en gewicht per stuk gaan mee met de receptversie (besluit productowner 6 dec 2026:
 * "dit hoort bij de logica van het versiebeheer, en instellen wanneer het ingaat"). In een proef
 * staan de vakken open; wat de bakker typt, staat in `maakGetypt` en gaat mee met Opslaan en het
 * voorbeeld (`producten`, `maakProductenBody`). Naast een getal dat anders is dan in de versie in
 * gebruik staat "was 42 in v1" (`in_gebruik` per product, van de server). Bij Bekijken één regel
 * "Gaat in op 9 dec (v3): ..." als er een geplande versie is. Zonder receptversies staan ze hier
 * alleen-lezen: dan wijzig je ze op het productscherm (het directe opslaan vanaf dit blok is weg).
 *
 * Info met Wijzigen (idee de productowner 6 dec 2026, mockup-weergave-aantal-6-dec-2026.html in de vault):
 * het gewicht per stuk en de stuks per batch staan in de tabel als tekst, met een knop Wijzigen.
 * Die opent een venster "Let op: je wijzigt het gewicht van Croissant" dat zegt waar het
 * doorwerkt (webshop, etiket, productie). Bevestigen zet het getal in `maakGetypt`, zoals het
 * invulvak dat deed: het gaat in met de versie. "Op dit scherm pas je het recept aan, niet het
 * eindproduct."
 *
 * Per stuk met een product staat het eindgewicht van het recept niet meer op het scherm ("Het
 * recept rekent met 243 g" naast een product van 143 g begreep niemand): de productie rekent met
 * het gewicht van het product, en de weergave-keuze (weergave.js) telt daar ook mee. Het getal
 * zelf blijft opgeslagen zoals het was (geen opgeslagen getal verandert zonder dat de bakker het
 * typt). Zonder product is het het enige gewicht en staat het vak er nog.
 */
import { gettext, zin } from '../shared/taal.js';
import { gramTekst } from './schermgram.js';

/** Bij elk verliesveld het veld met de standaard van de bakkerij. */
var _STANDAARD = { productionLoss: 'tenantProductionLoss', bakeLoss: 'tenantBakeLoss' };
import { datumKort, wijzigingZin } from './versies.js';

/** Getypte stuks: een heel getal van 1 of meer, leeg = het aantal van het recept (pure functie). */
function leesStuks(invoer) {
    var tekst = String(invoer == null ? '' : invoer).trim();
    if (tekst === '') return { leeg: true, stuks: null };
    if (!/^\d+$/.test(tekst)) return null;
    var n = parseInt(tekst, 10);
    return n >= 1 ? { leeg: false, stuks: n } : null;
}

/** Getypt gewicht per stuk: hele grammen, 1 of meer; leeg telt niet (pure functie). */
function leesGram(invoer) {
    var tekst = String(invoer == null ? '' : invoer).trim();
    if (!/^\d+$/.test(tekst)) return null;
    var n = parseInt(tekst, 10);
    return n >= 1 && n <= 100000 ? n : null;
}

/**
 * "was 42 in v1" naast een vak (pure functie): alleen als het getal van de versie in gebruik
 * anders is dan wat er nu staat. *veld*: 'stuks_per_batch' of 'weight_grams'.
 */
function wasTekst(inGebruik, veld, nu) {
    if (!inGebruik || !(veld in inGebruik)) return '';
    var oud = inGebruik[veld];
    if ((oud == null ? null : oud) === (nu == null ? null : nu)) return '';
    var waarde = oud == null ? gettext('standaard') : (veld === 'weight_grams' ? oud + ' g' : String(oud));
    return zin(gettext('was %(waarde)s in v%(nummer)s'), { waarde: waarde, nummer: inGebruik.nummer });
}

/**
 * De regel bij Bekijken voor een geplande versie (pure functie): "Gaat in op 9 dec (v3):
 * Boterkoek 42 → 40 per batch". *zinnen*: de wijzigingen als tekst; zonder wijzigingen alleen
 * de datum en het nummer.
 */
function gaatInOpTekst(datum, nummer, zinnen) {
    var kop = zin(gettext('Gaat in op %(datum)s (v%(nummer)s)'), { datum: datum, nummer: nummer });
    return zinnen && zinnen.length ? kop + ': ' + zinnen.join(', ') : kop;
}

/** De getypte getallen als `producten` voor proef opslaan en het voorbeeld (pure functie). */
function productenBody(getypt) {
    return Object.keys(getypt || {}).map(function (id) {
        return Object.assign({ product_id: parseInt(id, 10) }, getypt[id]);
    });
}

/**
 * Mag het gewicht van deze regel in de proef gewijzigd worden onder een recept per batch? (pure
 * functie) Alleen een product dat per stuk rekent, in een proef, zonder getypt eigen aantal.
 */
function kanGewicht(o) {
    return !!o.perBatch && !!o.inProef && !!o.perStuk && (o.stuks === '' || o.stuks == null);
}

/** Onder dit stuksgewicht (na bakken) krijgt de zin een waarschuwing: 100 per batch leek 100 g. */
var KLEIN_STUK = 5;

function _gram(gram) {
    return gram == null ? '-' : gramTekst(gram) + ' g';
}

/**
 * De regels van de producttabel uit het rekenblad (pure functie). Per batch: stuks, afwegen,
 * gebakken; per stuk: hoeveel uit de batch, gebakken (het productgewicht) en afwegen. `klein`: het stuk weegt na
 * bakken minder dan 5 g.
 */
function maakRegels(producten) {
    return (producten || []).map(function (p) {
        return {
            id: p.id,
            naam: p.naam,
            variant: p.variant_van != null,
            stuks: p.stuks,
            stuksEigen: p.stuks_eigen,
            // Per batch zonder eigen aantal naast andere producten: per stuk, zoals het werkvel.
            perStuk: !!p.per_stuk,
            // Per stuk, of zo'n product onder een batch: hoeveel er met dat gewicht uit één batch
            // gaan (van de server, R16b; het scherm rekent het niet).
            uitBatch: p.uit_batch == null ? null : p.uit_batch,
            gewicht: p.gewicht,
            afwegen: p.afwegen,
            gebakken: p.gebakken,
            // Verlies in % waarmee afwegen uit gebakken volgt (van de server, de productowner 9 dec 2026).
            verlies: p.verlies_pct == null ? null : p.verlies_pct,
            klein: p.gebakken != null && p.gebakken < KLEIN_STUK,
            inGebruik: p.in_gebruik || null,
            // De batch geeft een ander gewicht per stuk dan het product: de bakker kiest (10 dec 2026).
            keuze: p.gewicht_keuze || null,
        };
    });
}

/**
 * De uitleg van "per batch", in het witte blokje achter het info-teken van de keuzetegel (pure
 * functie). Geen lange zin maar een kop, een regel per product en een slotregel (productowner 6 dec
 * 2026: "een beetje een onoverzichtelijke tekst, maak het leesbaarder"):
 *   Eén batch is 1,40 kg deeg
 *   - 42 x Boterkoek van 33 g
 *   - óf 4 x Boterkoek rond van 350 g
 *   Meer besteld dan er in één batch gaan? ... 43 x Boterkoek = 2 batches.
 * Eén batch is de vaste maat, niet het enige wat je maakt (productowner 5 dec 2026). Geeft null als er
 * niets uit te leggen is (per stuk, geen deeg, of geen product met stuks).
 */
function maakUitleg(o) {
    var regels = (o.regels || []).filter(function (r) { return r.stuks > 0 && r.afwegen != null; });
    if (!o.perBatch || !o.kg || !regels.length) return null;
    var eerste = regels[0];
    return {
        kop: zin(gettext('Eén batch is %(kg)s kg deeg'), { kg: o.kg }),
        regels: regels.map(function (r, i) {
            var tekst = zin(gettext('%(stuks)s x %(naam)s van %(gram)s'), { stuks: r.stuks, naam: r.naam, gram: _gram(r.afwegen) });
            return i === 0 ? tekst : gettext('óf') + ' ' + tekst;
        }),
        slot: zin(
            gettext('Meer besteld dan er in één batch gaan? Dan maakt de productie een batch extra: %(besteld)s x %(naam)s = 2 batches.'),
            { besteld: eerste.stuks + 1, naam: eerste.naam }
        ),
        letop: regels.some(function (r) { return r.klein; })
            ? gettext('Let op: een stuk weegt minder dan 5 g. Klopt het aantal stuks?') : '',
    };
}

/** De uitleg van "per stuk", zelfde vorm: een kop en twee korte regels. */
function perStukUitleg() {
    return {
        kop: gettext('Geen vaste hoeveelheid deeg'),
        regels: [gettext('Je maakt zoveel als er besteld is.'), gettext('Elk stuk blijft even zwaar.')],
        slot: '',
        letop: '',
    };
}

/**
 * Het rustige overzicht bij Bekijken, per stuk (pure functie): per product [naam, gewicht], als
 * regels onder elkaar in de stijl van "Over dit recept" (productowner 7 dec 2026: één doorlopende zin
 * met komma's brak midden in een productnaam af).
 */
/**
 * Verkoopgewicht, verlies en afweeggewicht naast elkaar (pure functie): "verkoop 600 g · verlies
 * 15 % · afwegen 690 g". Alle drie van de server; zonder verlies of afwegen alleen het gewicht
 * (productowner 9 dec 2026: "anders raak je in de war").
 */
function gewichtenTekst(r) {
    if (r.gebakken == null || r.afwegen == null || r.verlies == null) return _gram(r.gebakken);
    return zin(gettext('verkoop %(verkoop)s · verlies %(verlies)s · afwegen %(afwegen)s'), {
        verkoop: _gram(r.gebakken),
        verlies: String(r.verlies).replace('.', ',') + ' %',
        afwegen: _gram(r.afwegen),
    });
}

function maakStukLijst(regels) {
    return (regels || []).map(function (r) { return [r.naam, gewichtenTekst(r)]; });
}

/**
 * Het rustige overzicht bij Bekijken, per batch (pure functie): een lijst regels.
 * "1,40 kg deeg: 42 x Boterkoek van 33 g", daarna "óf 4 x Boterkoek rond van 33 g".
 */
function maakOverzicht(o) {
    var regels = o.regels || [];
    if (!o.perBatch) return [];
    var batch = regels.filter(function (r) { return !r.perStuk && r.stuks > 0; });
    var los = regels.filter(function (r) { return r.perStuk || !(r.stuks > 0); });
    var uit = batch.map(function (r, i) {
        var tekst = r.verlies == null || r.gebakken == null
            ? zin(gettext('%(stuks)s x %(naam)s van %(gram)s'), { stuks: r.stuks, naam: r.naam, gram: _gram(r.afwegen) })
            : zin(gettext('%(stuks)s x %(naam)s: %(gewichten)s'), { stuks: r.stuks, naam: r.naam, gewichten: gewichtenTekst(r) });
        return i === 0 ? tekst : gettext('óf') + ' ' + tekst;
    });
    if (uit.length && o.kg) uit[0] = zin(gettext('%(kg)s kg deeg: %(rest)s'), { kg: o.kg, rest: uit[0] });
    if (!o.kg) uit.unshift(gettext('Nog geen deeg per batch ingevuld'));
    los.forEach(function (r) {
        uit.push(zin(gettext('%(naam)s: per stuk, %(gram)s'), { naam: r.naam, gram: gewichtenTekst(r) }));
    });
    return uit;
}

var maakMixin = {
    /** De vraag, de kuip en de tabel: alleen bij wijzigen (een proef, of de schakelaar uit). */
    maakWizard: function () {
        return !this.inLeesStand();
    },
    maakOverzicht: function () {
        if (this.maakSoort() !== 'producten') return [];
        return maakOverzicht({ perBatch: !!this.batchInvoer, kg: this.batchKgTekst(), regels: this.maakRegels() });
    },
    maakStukLijst: function () {
        if (this.maakSoort() !== 'producten' || this.batchInvoer) return [];
        return maakStukLijst(this.maakRegels());
    },

    /**
     * Het blok staat op elk recept, met en zonder rekenblad (besluit 1b), ook op een nieuw, leeg
     * recept: dat begint met dezelfde wizard (productowner 6 dec 2026: "dat kan mooi met diezelfde wizard
     * als eerste en dan maak je recept toch?").
     */
    maakAan: function () {
        // Behalve op een desem- of voordeegscherm: de band bovenin en de zijbalk "Gebruikt in"
        // zeggen al waar het in zit (fixronde klikproef 9 dec, punt 7).
        return !this.isVoordeegScherm();
    },
    /** Een nieuw recept dat nog niet is opgeslagen: nog geen product, geen versie. */
    maakNieuw: function () {
        return !this.recipeId;
    },
    /**
     * Zonder product: per batch "Eén batch geeft 42 stuks" (de batch van een opgeslagen recept).
     * Per stuk vraagt het blok geen aantal, nieuw of opgeslagen: dat volgt uit het product, deeg /
     * (productgewicht x verlies) (besluit productowner 9 dec, 1a; 5a vervalt). Een nieuw recept per batch
     * ook niet (de stuks per batch horen bij het product), en niet bij een verbruik-artikel.
     */
    maakAantalAan: function () {
        if (this.maakSoort() !== 'geenproduct' || this.maakNieuw() || !this.batchInvoer) return false;
        return !(this.isVerbruikBatch && this.isVerbruikBatch());
    },
    _maakProducten: function () {
        return this.rekenbladProducten || [];
    },
    /** 'zitin' (voordeeg), 'producten' of 'geenproduct'. */
    maakSoort: function () {
        if (this.isVoordeegScherm()) return 'zitin';
        return this._maakProducten().length ? 'producten' : 'geenproduct';
    },
    maakRegels: function () {
        return maakRegels(this._maakProducten());
    },
    /** Een open (of nieuwe) proef: de vakken gaan mee met de versie (Opslaan, in gebruik nemen). */
    maakInProef: function () {
        if (!this.versiesAan) return false;
        return !!this.nieuweProefNaam || (!!this.openVersie && this.openVersie.status === 'proef');
    },
    /** Stuks per product invullen: alleen in een proef (ze gaan mee met de versie). */
    maakStuksOpen: function () {
        return !!this.batchInvoer && this.maakInProef();
    },
    /** Zonder receptversies: de getallen staan op het product; het blok verwijst ernaar. */
    maakNaarProduct: function () {
        return !this.versiesAan && this.maakSoort() === 'producten';
    },
    /** Wat er in het vak staat: het getypte getal, anders dat van de proef. */
    maakStuksWaarde: function (regel) {
        var g = (this.maakGetypt || {})[regel.id];
        var stuks = g && 'stuks_per_batch' in g ? g.stuks_per_batch : regel.stuksEigen;
        return stuks == null ? '' : stuks;
    },
    maakGewichtWaarde: function (regel) {
        var g = (this.maakGetypt || {})[regel.id];
        var gram = g && 'weight_grams' in g ? g.weight_grams : regel.gewicht;
        return gram == null ? '' : gram;
    },
    /** "was 42 in v1": alleen in een proef, naast een getal dat anders is dan in gebruik. */
    maakWas: function (regel, veld) {
        if (!this.maakInProef()) return '';
        var nu = veld === 'weight_grams' ? this.maakGewichtWaarde(regel) : this.maakStuksWaarde(regel);
        return wasTekst(regel.inGebruik, veld, nu === '' ? null : nu);
    },
    /** In een proef: een getal onthouden voor Opslaan en het voorbeeld (geen eigen POST). */
    _maakInProef: function (regel, veld, waarde) {
        // Een nieuwe proef op live: de getallen gaan met de lijst naar het voorbeeld (R9d).
        this._bewaarStap();
        var getypt = Object.assign({}, this.maakGetypt || {});
        getypt[regel.id] = Object.assign({}, getypt[regel.id] || {});
        getypt[regel.id][veld] = waarde;
        // Met een eigen aantal volgt het gewicht uit het deeg: een getypt gewicht vervalt dan.
        if (veld === 'stuks_per_batch' && waarde != null) delete getypt[regel.id].weight_grams;
        // Nieuwe stuks of een nieuw gewicht: een eerdere keuze tussen batch- en productgewicht
        // geldt niet meer; de vraag komt terug in plaats van stil opnieuw toegepast te worden.
        if (veld !== 'gewicht_keuze') delete getypt[regel.id].gewicht_keuze;
        this.maakGetypt = getypt;
        this.prodDirty = true;
        this.triggerCalculate();
        return true;
    },
    /** `producten` voor proef opslaan en het voorbeeld van een proef. */
    maakProductenBody: function () {
        return productenBody(this.maakGetypt);
    },
    /** Bij Bekijken: de geplande versie in één regel ("Gaat in op 9 dec (v3): ..."), of ''. */
    maakGaatInOp: function () {
        var gepland = (this.versies || []).filter(function (v) { return v.status === 'gepland' && !v.hoort_bij; })[0];
        if (!gepland) return '';
        var producten = (gepland.wijzigingen || []).filter(function (w) { return w.soort === 'product'; });
        return gaatInOpTekst(datumKort(gepland.ingangsdatum), gepland.nummer, producten.map(wijzigingZin));
    },
    /**
     * Per batch: de bovenste regel zonder eigen stuks is het recept-aantal (default_quantity),
     * waar elk product zonder eigen getal op terugvalt. Die regel schrijft het recept (versie,
     * Opslaan), niet het product; de kaart Productie heeft geen Batchgrootte meer (stap 9).
     */
    maakIsRecept: function (index) {
        if (!this.batchInvoer) return false;
        var regels = this.maakRegels();
        for (var i = 0; i < regels.length; i++) {
            if (regels[i].stuksEigen == null && !regels[i].perStuk) return i === index;
        }
        return false;
    },
    maakReceptAantal: function (veld) {
        var gelezen = leesStuks(veld.value);
        if (!gelezen || gelezen.leeg) { veld.value = this.quantity; return false; }
        if (String(gelezen.stuks) === String(this.quantity)) return false;
        this.onProdInput('quantity', String(gelezen.stuks));
        return true;
    },
    /** Per stuk: het gewicht per product invullen, zelfde regel als de stuks (3a). */
    maakGewichtOpen: function () {
        return !this.batchInvoer && this.maakInProef();
    },
    /** Het verlies in het vak van de wizard: het eigen getal, anders de standaard van de bakkerij. */
    maakVerliesTekst: function (veld) {
        var eigen = this[veld];
        var waarde = eigen == null || String(eigen).trim() === '' ? this[_STANDAARD[veld]] : eigen;
        return String(waarde == null ? 0 : waarde).replace('.', ',');
    },
    /** Staan beide verliezen op de standaard van de bakkerij (geen eigen getal)? */
    maakVerliesStandaard: function () {
        var leeg = function (v) { return v == null || String(v).trim() === ''; };
        return leeg(this.productionLoss) && leeg(this.bakeLoss);
    },
    /**
     * Verlies getypt in de wizard. Gelijk aan de standaard = geen eigen getal: het recept volgt dan
     * ook een latere wijziging van de standaard. De getypte grammen blijven staan (onProdInput).
     */
    maakVerliesGewijzigd: function (veld, invoer) {
        var getal = parseFloat(String(invoer.value).replace(',', '.'));
        if (isNaN(getal) || getal < 0 || getal >= 100) { invoer.value = this.maakVerliesTekst(veld); return false; }
        var standaard = parseFloat(this[_STANDAARD[veld]]) || 0;
        this.onProdInput(veld, getal === standaard ? '' : String(getal));
        invoer.value = this.maakVerliesTekst(veld);
        return true;
    },
    /** Gewicht per stuk gewijzigd in een proef: gaat mee met Opslaan (geen eigen POST). */
    maakGewichtGewijzigd: async function (regel, veld) {
        var gram = leesGram(veld.value);
        var terug = function () { veld.value = regel.gewicht == null ? '' : regel.gewicht; };
        if (gram == null || !this.maakGewichtOpen()) { terug(); return false; }
        if (String(gram) === String(this.maakGewichtWaarde(regel))) return false;
        return this._maakInProef(regel, 'weight_grams', gram);
    },
    /** Stuks per batch gewijzigd in een proef: gaat mee met Opslaan (geen eigen POST). */
    maakStuksGewijzigd: async function (regel, veld) {
        var gelezen = leesStuks(veld.value);
        var terug = function () { veld.value = regel.stuksEigen == null ? '' : regel.stuksEigen; };
        if (!gelezen || !this.maakStuksOpen()) { terug(); return false; }
        var nu = this.maakStuksWaarde(regel);
        if ((nu === '' ? null : nu) === gelezen.stuks) return false;
        return this._maakInProef(regel, 'stuks_per_batch', gelezen.stuks);
    },
    /** De vraag bij een product waarvan het gewicht niet is wat de batch per stuk geeft. */
    maakKeuzeVraag: function (regel) {
        var k = regel.keuze;
        if (!k) return '';
        return zin(gettext('Je batch geeft %(batch)s g per stuk, %(naam)s is %(gewicht)s g. Wat klopt?'),
            { batch: gramTekst(k.batch_gewicht), naam: regel.naam, gewicht: gramTekst(k.gewicht) });
    },
    maakKeuzeBatch: function (regel) {
        return zin(gettext('Het product wordt %(batch)s g'), { batch: gramTekst(regel.keuze.batch_gewicht) });
    },
    maakKeuzeStuk: function (regel) {
        var k = regel.keuze;
        return k.stuks_voorstel
            ? zin(gettext('Het product blijft %(gewicht)s g, een batch geeft dan %(stuks)s stuks'), { gewicht: gramTekst(k.gewicht), stuks: k.stuks_voorstel })
            : zin(gettext('Het product blijft %(gewicht)s g'), { gewicht: gramTekst(k.gewicht) });
    },
    /** Kiezen kan alleen in een proef (het gaat mee met de versie); anders wijs ik de weg. */
    maakKeuzeOpen: function () {
        return this.maakInProef();
    },
    /** 'batch': het gewicht van het product volgt de batch; 'stuk': het product houdt zijn gewicht. */
    maakKiesGewicht: function (regel, keuze) {
        if (!this.maakKeuzeOpen() || !regel.keuze) return false;
        return this._maakInProef(regel, 'gewicht_keuze', keuze);
    },
    maakGramTekst: function (gram) {
        return _gram(gram);
    },
    /** Per stuk: het gewicht zoals het in de tabel staat (het getypte getal, anders de proef). */
    maakGewichtTekst: function (regel) {
        var gram = this.maakGewichtWaarde(regel);
        return gram === '' ? _gram(regel.gebakken) : _gram(gram);
    },
    /** De kolom Stuks staat alleen per batch: per stuk is er geen batch (eindproef 9 dec, "4a"). */
    maakStuksKolom: function () {
        return !!this.batchInvoer;
    },
    /** De stuks zoals ze in de tabel staan (de kolom staat alleen per batch, R16i 1a). */
    maakStuksTekst: function (regel, index) {
        if (this.maakIsRecept(index)) return String(this.quantity);
        var stuks = this.maakStuksWaarde(regel);
        if (stuks !== '') return String(stuks);
        if (regel.stuks != null) return String(regel.stuks);
        // Per stuk onder een batchrecept: wat er met dit gewicht uit één batch gaat (productowner 6 dec
        // 2026: een gekoppeld product heeft een gewicht, dus ook een aantal). Niet ingevuld, het
        // volgt: daarom licht (maakStuksVolgt). Per stuk ook (punt 7: geen losse regel meer).
        if (!this.batchInvoer) return '-';
        return regel.uitBatch ? zin(gettext('%(aantal)s uit één batch'), { aantal: regel.uitBatch }) : '-';
    },
    /**
     * Onder "106 uit één batch": "per stuk", hetzelfde woord als het overzicht "Wat maak je per
     * keer" (klikproef 11 dec 2026, punt 8). Alleen bij een product dat per stuk rekent onder
     * een recept per batch, zonder getypt aantal; anders leeg.
     */
    maakPerStukTekst: function (regel, index) {
        if (!this.batchInvoer || !regel.perStuk || this.maakIsRecept(index)) return '';
        if (this.maakStuksWaarde(regel) !== '' || regel.stuks != null) return '';
        return gettext('per stuk');
    },
    /** De stuks zijn uitgerekend en niet ingevuld: licht, zoals afwegen en gebakken. */
    maakStuksVolgt: function (regel, index) {
        return !!this.batchInvoer && !this.maakIsRecept(index) && this.maakStuksWaarde(regel) === '' && regel.stuks == null && !!regel.uitBatch;
    },
    /** Zonder verlies is afwegen even zwaar als gebakken; dat zegt de tabel er dan bij. */
    maakGeenVerlies: function (regel) {
        return regel.afwegen != null && regel.gebakken != null && regel.afwegen === regel.gebakken;
    },
    /** Welk getal Wijzigen op deze regel opent. */
    _maakVeld: function (index) {
        if (!this.batchInvoer) return 'weight_grams';
        return this.maakIsRecept(index) ? 'quantity' : 'stuks_per_batch';
    },
    /** De knop Wijzigen: het recept-aantal altijd bij wijzigen, een productgetal alleen in een proef. */
    maakKanWijzigen: function (index) {
        return this._maakVeld(index) === 'quantity' || this.maakInProef();
    },
    /**
     * Per batch: een product dat per stuk rekent (geen eigen aantal naast andere producten, of
     * een variant zonder eigen aantal) heeft een eigen gewicht. Dat wijzig je ook in de proef,
     * in hetzelfde venster als de stuks (koude blik 6 dec 2026: het zat anders overal op slot;
     * De productowner 6 dec 2026: één knop Wijzigen, stuks en gewicht in het venster).
     * Niet zodra er in deze proef een eigen aantal voor getypt is: dan volgt het uit het deeg
     * (behalve na keuze b: dan houdt het product zijn gewicht en rekent het per stuk).
     */
    maakKanGewicht: function (regel) {
        // Alleen een in deze proef getypt aantal telt: het aantal dat bij keuze b bleef staan
        // (klikproef 10 dec 2026) zet het gewicht niet op slot, dat product rekent per stuk.
        var g = (this.maakGetypt || {})[regel.id] || {};
        var getypt = 'stuks_per_batch' in g && g.gewicht_keuze !== 'stuk' ? g.stuks_per_batch : null;
        return kanGewicht({
            perBatch: !!this.batchInvoer, inProef: this.maakInProef(), perStuk: regel.perStuk,
            stuks: getypt,
        });
    },
    /** "was 20 g in v1" naast het gewicht van zo'n product. */
    maakWasGewicht: function (regel) {
        return this.batchInvoer && regel.perStuk ? this.maakWas(regel, 'weight_grams') : '';
    },
    /** Per batch: het gebakken gewicht in de tabel; bij een product per stuk het getypte getal. */
    maakGebakkenTekst: function (regel) {
        return this.maakKanGewicht(regel) ? this.maakGewichtTekst(regel) : _gram(regel.gebakken);
    },
    maakVensterOpen: function (regel, index) {
        if (!this.maakKanWijzigen(index)) return false;
        var veld = this._maakVeld(index);
        var nu = veld === 'quantity' ? this.quantity
            : (veld === 'weight_grams' ? this.maakGewichtWaarde(regel) : this.maakStuksWaarde(regel));
        var venster = { regel: regel, veld: veld, waarde: nu == null ? '' : String(nu), fout: '' };
        // Per batch, product dat per stuk rekent: stuks en gewicht samen in één venster.
        if (veld === 'stuks_per_batch' && this.maakKanGewicht(regel)) {
            var gram = this.maakGewichtWaarde(regel);
            venster.veld = 'beide';
            venster.gewicht = gram == null ? '' : String(gram);
        }
        this.maakVenster = venster;
        return true;
    },
    maakVensterTitel: function () {
        var v = this.maakVenster;
        if (!v) return '';
        if (v.veld === 'beide') return zin(gettext('Let op: je wijzigt %(naam)s'), { naam: v.regel.naam });
        return zin(v.veld === 'weight_grams'
            ? gettext('Let op: je wijzigt het gewicht van %(naam)s')
            : gettext('Let op: je wijzigt het aantal stuks per batch van %(naam)s'), { naam: v.regel.naam });
    },
    maakVensterIntro: function () {
        var v = this.maakVenster;
        if (!v) return '';
        return v.veld === 'weight_grams'
            ? gettext('Het recept zelf blijft gelijk. Het gewicht van het product verandert in:')
            : gettext('Daarmee verandert het gewicht per stuk. Dat werkt door in:');
    },
    /** Waar het getal doorwerkt, als lijst. */
    maakVensterGevolgen: function () {
        var v = this.maakVenster;
        if (!v) return [];
        var productie = v.veld === 'weight_grams' || (v.veld === 'beide' && !this.maakVensterGewichtVolgt())
            ? gettext('de productie: hoeveel deeg er per besteld stuk wordt gemaakt')
            : gettext('de productie: hoeveel batches er nodig zijn voor de bestellingen');
        return [gettext('de webshop'), gettext('het etiket en de voedingswaarde per stuk'), productie];
    },
    maakVensterLabel: function () {
        var v = this.maakVenster;
        if (!v) return '';
        return v.veld === 'weight_grams' ? gettext('Gebakken gewicht in gram') : gettext('Stuks per batch');
    },
    /** Venster met stuks en gewicht: is er een aantal getypt, dan volgt het gewicht uit het deeg. */
    maakVensterGewichtVolgt: function () {
        var v = this.maakVenster;
        return !!v && v.veld === 'beide' && String(v.waarde == null ? '' : v.waarde).trim() !== '';
    },
    maakVensterGewichtLabel: function () {
        return gettext('Gebakken gewicht in gram');
    },
    maakVensterStuksHint: function () {
        return this.maakVensterGewichtVolgt()
            ? gettext('Met een aantal volgt het gewicht uit het deeg.')
            : gettext('Leeg laten: het product rekent per stuk, met zijn eigen gewicht.');
    },
    /** Wanneer het ingaat: met de versie, of (zonder receptversies) bij opslaan. */
    maakVensterGaatIn: function () {
        return this.maakInProef()
            ? gettext('Gaat in wanneer deze versie in gebruik gaat, niet eerder.')
            : gettext('Gaat in wanneer je het recept opslaat.');
    },
    /** Bevestigen: het getal gaat mee met Opslaan, zoals het invulvak dat deed. */
    maakVensterBevestig: function () {
        var v = this.maakVenster;
        if (!v) return false;
        var fout = function (tekst) { v.fout = tekst; return false; };
        if (v.veld === 'beide') {
            var beide = leesStuks(v.waarde);
            if (!beide) return fout(gettext('Typ een heel aantal stuks.'));
            if (!beide.leeg) {
                // Een eigen aantal: het gewicht volgt uit het deeg (een getypt gewicht vervalt).
                this._maakInProef(v.regel, 'stuks_per_batch', beide.stuks);
            } else {
                var gewicht = leesGram(v.gewicht);
                if (gewicht == null) return fout(gettext('Typ het gewicht in hele grammen.'));
                if (String(gewicht) !== String(this.maakGewichtWaarde(v.regel))) this._maakInProef(v.regel, 'weight_grams', gewicht);
            }
        } else if (v.veld === 'weight_grams') {
            var gram = leesGram(v.waarde);
            if (gram == null) return fout(gettext('Typ het gewicht in hele grammen.'));
            if (String(gram) !== String(this.maakGewichtWaarde(v.regel))) this._maakInProef(v.regel, 'weight_grams', gram);
        } else {
            var gelezen = leesStuks(v.waarde);
            if (!gelezen || (gelezen.leeg && v.veld === 'quantity')) return fout(gettext('Typ een heel aantal stuks.'));
            if (v.veld === 'quantity') {
                if (String(gelezen.stuks) !== String(this.quantity)) this.onProdInput('quantity', String(gelezen.stuks));
            } else {
                var nu = this.maakStuksWaarde(v.regel);
                if ((nu === '' ? null : nu) !== gelezen.stuks) this._maakInProef(v.regel, 'stuks_per_batch', gelezen.stuks);
            }
        }
        this.maakVenster = null;
        return true;
    },
    maakPerStukUitleg: function () {
        return perStukUitleg();
    },
    /** De uitleg van per batch voor het blokje achter het info-teken, of null. */
    maakUitleg: function () {
        if (this.maakSoort() !== 'producten') return null;
        return maakUitleg({ perBatch: !!this.batchInvoer, kg: this.batchKgTekst(), regels: this.maakRegels() });
    },
    /** Stap 1: de keuze. Alleen bij een andere stand dan nu (zelfde pad als de oude knoppen). */
    /** Per batch: het stuksgewicht pas tonen bij meer dan 1 stuk (bij 1 is het de batch). */
    batchStuksTonen: function () {
        return (parseInt(this.quantity, 10) || 0) > 1;
    },
    maakKies: function (perBatch) {
        if (!!this.batchInvoer === perBatch) return;
        this.onProdInput('batchInvoer', perBatch);
    },
};

export {
    KLEIN_STUK, gaatInOpTekst, gewichtenTekst, kanGewicht, leesGram, leesStuks, maakMixin, maakOverzicht, maakRegels, maakStukLijst, maakUitleg, perStukUitleg,
    productenBody, wasTekst,
};
