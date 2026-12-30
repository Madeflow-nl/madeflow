/**
 * De melding bij het eerste vak dat de bakker aanklikt om een gewicht of een percentage te
 * wijzigen (productowner 6 dec 2026: "dan wil ik eerst een melding met uitleg, en idem voor bij
 * procenten, dat is duidelijker dan zo'n zinnetje"). Vervangt de hulpzin "Gewicht typen: ...
 * % typen: ..." boven de ingrediënten.
 *
 * Eén keer per soort (gewicht, procent) zolang het recept open staat: bij elk vak opnieuw zou de
 * bakker bij tien ingrediënten tien keer wegklikken. Alleen na een echte wijziging van een
 * bestaand getal, niet al bij Tab of klikken naar het vak en niet bij een nieuwe regel (proef als
 * Ruben, 6 dec 2026, M2: de melding sprong open bij Tab, ook bij een nieuwe regel). Wat de melding zegt hangt af van de stand van het recept (per batch, per stuk
 * met een product, per stuk zonder product), zelfde onderscheid als de oude hulpzin.
 */
import { gettext, zin } from '../shared/taal.js';
import { voordeegMee } from './gevolg.js';
import { gramTekst } from './schermgram.js';

// Het aangeklikte vak. Bewust buiten de Alpine-state: een DOM-element hoort niet in een proxy.
var _veld = null;

/** 'batch', 'product' (per stuk met een product) of 'los' (per stuk zonder product). */
function typStand(o) {
    if (o.perBatch) return 'batch';
    return o.metProduct ? 'product' : 'los';
}

/**
 * De tekst van de melding (pure functie). *o*: {soort: 'gewicht'|'pct', perBatch, metProduct,
 * kg (batch in kg, tekst), gram (stuksgewicht in gram), gramdeeg (het deeg rekent in gram),
 * metSubrecept (de variant heeft naast het basisdeeg een eigen subrecept), voordeeg (lijst uit
 * voordeegMee: welk voordeeg in gram meeschoof)}.
 */
function typUitleg(o) {
    var stand = typStand(o);
    // Een nieuw recept tot de eerste opslag (leeg vel, recept_leeg_vel.py): het meel blijft, de
    // batch groeit, en elk getypt gewicht blijft staan, ook van een voordeeg of subrecept
    // (bakkersproef hertest 10 dec 2026, oranje 4 en 5: het venster zei "totaal blijft gelijk").
    if (o.leegVel) return leegVelUitleg(o.soort, stand);
    // Het basisdeegveld van een variant (V-variant-basisdeeg, besluit productowner 10 dec 2026, "2a"):
    // de server maakt het basisdeeg dat gewicht, de extra's en subrecepten houden hun gewicht, de
    // batch volgt (hertest H1, 11 dec 2026: de zin zei nog "houden hun percentage").
    if (o.soort === 'basisdeeg') {
        return {
            titel: gettext('Je wijzigt het basisdeeg'),
            // "Elk subrecept houdt zijn gewicht" alleen als er een subrecept is (poort d21ce270d,
            // oranje 10 dec 2026: een variant zonder subrecept las een regel over iets dat er niet is).
            regels: [
                gettext('Het basisdeeg wordt wat je typt. Je extra\'s voor dit brood houden hun gewicht.'),
                o.metSubrecept ? gettext('Elk subrecept houdt zijn gewicht.') : null,
                gettext('De batch wordt daardoor zwaarder of lichter.'),
            ].filter(Boolean),
        };
    }
    if (o.soort === 'pct') {
        // Variant op slot, per stuk (de server, variantgewicht.py): het basisdeeg blijft en de
        // extra komt erbij, dus het stuk wordt zwaarder; de rest schuift niet mee (7 dec 2026).
        if (o.variantGroeit && stand !== 'batch') {
            return {
                titel: gettext('Je wijzigt een percentage'),
                regels: [
                    gettext('Je verandert de verhouding in het recept: dit ingrediënt krijgt het nieuwe percentage van de bloem.'),
                    gettext('Het basisdeeg blijft zoals het is; je extra komt erbij of gaat eraf.'),
                    gettext('Daardoor wordt het stuk zwaarder of lichter.'),
                    gettext('Voorbeeld: noten van 20 naar 25 procent. Er komen meer noten in, het basisdeeg blijft gelijk en het stuk wordt zwaarder.'),
                ],
            };
        }
        var blijft;
        if (stand === 'batch') {
            blijft = o.kg ? zin(gettext('De batch blijft %(kg)s kg.'), { kg: o.kg }) : gettext('De batch blijft even zwaar.');
        } else if (stand === 'product') {
            blijft = gettext('Het totaal deeg blijft gelijk.');
        } else if (o.zonderStuk) {
            blijft = gettext('Het totaal deeg blijft gelijk.');
        } else {
            blijft = o.gram > 0
                ? zin(gettext('Het stuk blijft %(gram)s.'), { gram: gramTekst(o.gram) + ' g' })
                : gettext('Het stuk blijft even zwaar.');
        }
        // Meer uitleg bij procenten (productowner 6 dec 2026: "over wat er gebeurt in het recept"):
        // de rekenregel van de server in gewone woorden. Dit ingrediënt krijgt het
        // nieuwe aandeel, het totaal blijft, de andere eigen regels vangen het op en de
        // eerder getypte gewichten blijven staan; een voordeeg of subrecept schuift in een procentdeeg
        // mee (filmsessie 9 dec, 18a: het venster beloofde dat de desem bleef staan).
        return {
            titel: gettext('Je wijzigt een percentage'),
            regels: [
                gettext('Je verandert de verhouding in het recept: dit ingrediënt krijgt het nieuwe percentage van de bloem.'),
                blijft,
                gettext('Daarom schuiven de andere regels mee: bloem, zout en de rest worden iets lichter of zwaarder. Hun onderlinge verhouding blijft zoals hij was.'),
                // Per deegvorm (besluit manager 10 dec, volgt productowner 9 dec VOOR_PO 5): in een
                // procentdeeg staat een subrecept als percentage van het meel en schuift het mee;
                // alleen in een gramdeeg blijft een subrecept in gram staan.
                o.gramdeeg
                    ? gettext('Een subrecept in gram blijft staan, net als een gewicht dat je in deze proef zelf hebt getypt.')
                    // Geen belofte meer dat zelf getypte gewichten blijven staan: bij een percentage
                    // schuiven ook die mee (bakkersproef 10 dec 2026, oranje 12; besluit 1a).
                    : null,
            ].concat(o.gramdeeg ? [] : (
                // Na het antwoord van de server de echte getallen per voordeeg; tot dan de algemene zin.
                (o.voordeeg || []).length
                    ? voordeegZinnen(o.voordeeg)
                    : [gettext('Een voordeeg of subrecept schuift mee als percentage van het meel.')]
            )).filter(Boolean).concat([
                gettext('Voorbeeld: water van 70 naar 75 procent. Er komt meer water in, en bloem, zout en gist worden een beetje lichter.'),
            ]),
        };
    }
    var gevolg = stand === 'batch'
        ? gettext('De batch wordt daardoor zwaarder of lichter.')
        : (stand === 'product'
            ? gettext('Het deeg wordt daardoor zwaarder of lichter; het gewicht van je producten blijft gelijk.')
            : (o.zonderStuk
                ? gettext('Het deeg wordt daardoor zwaarder of lichter.')
                : gettext('Het stuk wordt daardoor zwaarder of lichter.')));
    return {
        titel: gettext('Je wijzigt een gewicht'),
        regels: [
            // Per deegvorm: in een procentdeeg schuift een voordeeg mee als het meel in gram
            // verandert (bakkersproef 10 dec 2026, 2; besluit 1a); in een gramdeeg blijft alles.
            o.gramdeeg
                ? gettext('Alleen deze regel verandert; de andere gewichten blijven staan.')
                : gettext('Alleen deze regel verandert; de andere regels houden hun gewicht. Een voordeeg of subrecept schuift mee met het meel.'),
            gevolg,
            gettext('De procenten rekent het scherm opnieuw uit.'),
        ],
    };
}

/**
 * Per voordeeg dat meeschoof één zin met de getallen uit Gevolg (pure functie; de productowner 10 dec
 * 2026, "1a": "de desem schuift mee met de bloem: 60 → 59 g"). Leeg zolang de server nog rekent.
 */
function voordeegZinnen(lijst) {
    return (lijst || []).map(function (v) {
        return v.pct
            ? zin(gettext('%(naam)s schuift mee met de bloem: hij blijft %(pct)s procent van het meel, dus %(oud)s → %(nieuw)s.'), v)
            : zin(gettext('%(naam)s schuift mee met de bloem: %(oud)s → %(nieuw)s.'), v);
    });
}

/** De melding in een nieuw recept (leeg vel); *stand* zoals typStand. Pure functie. */
function leegVelUitleg(soort, stand) {
    var gevolg = stand === 'batch'
        ? gettext('De batch wordt daardoor zwaarder of lichter.')
        : gettext('Het deeg wordt daardoor zwaarder of lichter.');
    if (soort === 'pct') {
        return {
            titel: gettext('Je wijzigt een percentage'),
            regels: [
                gettext('Dit ingrediënt krijgt het nieuwe percentage van de bloem.'),
                stand === 'batch'
                    ? gettext('Het meel blijft staan; de batch wordt daardoor zwaarder of lichter.')
                    : gettext('Het meel blijft staan; het deeg wordt daardoor zwaarder of lichter.'),
                gettext('Gewichten die je zelf hebt getypt, ook van een voordeeg of subrecept, blijven staan.'),
                gettext('Voorbeeld: bloem 1000 g en water van 65 naar 70 procent. Het water wordt 700 g, de bloem blijft 1000 g en het deeg wordt 50 g zwaarder.'),
            ],
        };
    }
    return {
        titel: gettext('Je wijzigt een gewicht'),
        regels: [
            gettext('Alleen deze regel verandert; de andere gewichten blijven staan, ook van een voordeeg of subrecept.'),
            gevolg,
            gettext('De procenten rekent het scherm opnieuw uit.'),
        ],
    };
}

/** Een getal uit het vak of de state ("1.619", "1619,5", 1619) als getal; NaN als het er geen is. */
function alsGetal(waarde) {
    if (waarde == null || waarde === '') return NaN;
    if (typeof waarde === 'number') return waarde;
    var tekst = String(waarde).trim().replace(/\s/g, '');
    if (tekst.indexOf(',') >= 0) tekst = tekst.replace(/\./g, '').replace(',', '.');
    return parseFloat(tekst);
}

/**
 * Is dit een echte wijziging van een bestaand getal? (pure functie) Een regel met een naam en een
 * getal groter dan nul, waarvan het nieuwe getal anders is. Een nieuwe regel (nog geen getal) of
 * hetzelfde getal opnieuw is het niet.
 */
function echteWijziging(voor, na, naam) {
    var oud = alsGetal(voor);
    var nieuw = alsGetal(na);
    if (!naam || !(oud > 0) || isNaN(nieuw)) return false;
    return Math.abs(nieuw - oud) > 1e-9;
}

var typuitlegMixin = {
    /**
     * Na het wijzigen van een gewicht- of procentvak: de eerste echte wijziging van een bestaand
     * getal opent de melding. Het getal is dan al verwerkt; Begrepen sluit alleen.
     */
    typUitlegNaWijziging: function (soort, voor, na, naam) {
        if (this.typGezien[soort]) return false;
        if (!echteWijziging(voor, na, naam)) return false;
        this.typGezien[soort] = true;
        _veld = null;
        this.typVenster = { soort: soort };
        return true;
    },
    typUitleg: function () {
        if (!this.typVenster) return null;
        return typUitleg({
            soort: this.typVenster.soort,
            perBatch: !!this.batchInvoer,
            metProduct: this.maakSoort ? this.maakSoort() === 'producten' : false,
            kg: this.batchKgTekst ? this.batchKgTekst() : '',
            gram: parseFloat(this.finalWeight),
            // Nieuw recept of recept zonder product en aantal: er is geen stuk, alleen deeg.
            zonderStuk: !!((this.maakNieuw && this.maakNieuw()) || (this.alleenDeeg && this.alleenDeeg())),
            variantGroeit: this.variantGroeitBijPct(),
            // Nog niet opgeslagen: de regel leeg vel van de server (recept_leeg_vel.py).
            leegVel: !!(this.maakNieuw && this.maakNieuw()),
            // De rekenwijze van het laatste rekenblad van de server (rekenblad.js).
            gramdeeg: this.rekenbladRekenwijze === 'gram',
            // Heeft de variant naast het basisdeeg een eigen subrecept (bv. rozijnenweek)?
            metSubrecept: this.heeftSubrecept(),
            // Welk voordeeg in gram meeschoof, zoals Gevolg het noemt (na het antwoord van de server).
            voordeeg: this.typVenster.soort === 'pct' && this._gevolgBegin && this._meetStand
                ? voordeegMee(this._gevolgBegin, this._meetStand(), this.weergaveGetoond ? this.weergaveGetoond() : 1)
                : [],
        });
    },
    /** Staat er naast het hoofddeeg een subrecept (een kaart met een gekoppeld recept)? */
    heeftSubrecept: function () {
        var hoofddeeg = this._hoofddeegCard ? this._hoofddeegCard() : null;
        return (this.cards || []).some(function (kaart) {
            return kaart !== hoofddeeg && !!kaart.linked_recipe_id;
        });
    },
    /**
     * Groeit bij een percentage het stuk (variant op slot, per stuk, met een stuksgewicht)? Zo
     * rekent de server het (variantgewicht.py); een nieuw recept rekent anders.
     */
    variantGroeitBijPct: function () {
        if (!this.recipeId || this.batchInvoer || !(parseFloat(this.finalWeight) > 0)) return false;
        var hoofddeeg = this._hoofddeegCard ? this._hoofddeegCard() : null;
        return !!(hoofddeeg && hoofddeeg.source && this.batchOpSlot && this.batchOpSlot());
    },
    /** De soort melding bij het gewichtveld van een kaart: het basisdeeg van een variant of een gewicht. */
    typSoortKoppel: function (card) {
        var hoofddeeg = this._hoofddeegCard ? this._hoofddeegCard() : null;
        return card && card === hoofddeeg && hoofddeeg.source ? 'basisdeeg' : 'gewicht';
    },
    typBegrepenTekst: function () {
        return gettext('Begrepen');
    },
    /** Sluiten; met *verder* terug in het vak dat de bakker aanklikte. */
    typVensterSluit: function (verder) {
        var veld = _veld;
        _veld = null;
        this.typVenster = null;
        if (verder && veld && this.$nextTick) {
            this.$nextTick(function () {
                veld.focus();
                if (veld.select) veld.select();
            });
        }
    },
};

function typuitlegState(state) {
    state.typVenster = null;
    // Per soort: is de melding al getoond sinds het recept open staat?
    state.typGezien = { gewicht: false, pct: false, basisdeeg: false };
}

export { echteWijziging, typStand, typUitleg, typuitlegMixin, typuitlegState, voordeegZinnen };
