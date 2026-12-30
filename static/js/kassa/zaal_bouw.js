/*
 * Kassa "zaal": de rekenkant van de plattegrond (bouwlaag).
 *
 * Alles wat met het meetlint te maken heeft woont hier: omrekenen van een vinger
 * op het scherm naar vloer-eenheden, vastklikken op een halve meter, en de
 * vormen die de tekenlaag nodig heeft (een muur als rechthoek, een deur als gat
 * plus draaiboog). De besturing zelf zit in zaal.js.
 *
 * Het meetlint is hetzelfde als op de server (kassa/models.py): de vloer is
 * 1000 bij 900 eenheden en 125 eenheden is een meter.
 *
 * Safari 14-safe (kassa-iPad): var, function-expressies, geen ?./spread/destructuring.
 */
window.kassaZaalBouw = (function () {
    // De zaal is per bakkerij in te stellen; deze twee veranderen dus mee.
    var VLOER_B = 1000;
    var VLOER_H = 900;
    var VLOER_MIN = 375;
    var VLOER_MAX = 3000;
    var PER_METER = 125;
    var SNAP = 62;          // een halve meter, afgerond op hele eenheden
    var MUUR_DIKTE = 14;
    var DEUR_BREEDTE = 112; // 90 cm
    var RAAM_BREEDTE = 150;
    var TAFEL_MAAT = 110;   // standaard tafelmaat, gelijk aan TABLE_SIZE_DEFAULT

    /** Zet de afmeting van de zaal (in eenheden); alles rekent hierop verder. */
    function zetVloer(breedte, diepte) {
        VLOER_B = Math.max(VLOER_MIN, Math.min(VLOER_MAX, Math.round(breedte || VLOER_B)));
        VLOER_H = Math.max(VLOER_MIN, Math.min(VLOER_MAX, Math.round(diepte || VLOER_H)));
    }

    /** De huidige zaalmaat, voor de tekenlaag en het scherm. */
    function vloer() {
        return { w: VLOER_B, h: VLOER_H };
    }

    /** Rond af op het vastklik-raster van een halve meter. */
    function snap(waarde) {
        return Math.round(waarde / SNAP) * SNAP;
    }

    /** Knip een waarde binnen de vloer. */
    function binnen(waarde, maximum) {
        return Math.max(0, Math.min(maximum, Math.round(waarde)));
    }

    /** Reken een muis- of vingerpositie om naar vloer-eenheden. */
    function puntUitEvent(event, vlak) {
        var rect = vlak.getBoundingClientRect();
        if (!rect.width || !rect.height) return { x: 0, y: 0 };
        return {
            x: binnen(((event.clientX - rect.left) / rect.width) * VLOER_B, VLOER_B),
            y: binnen(((event.clientY - rect.top) / rect.height) * VLOER_H, VLOER_H)
        };
    }

    /** Klik een los punt vast op het raster. */
    function snapPunt(punt) {
        return { x: binnen(snap(punt.x), VLOER_B), y: binnen(snap(punt.y), VLOER_H) };
    }

    /** Hetzelfde punt, maar vastgeklikt op het raster. */
    function gesnaptPunt(event, vlak) {
        var p = puntUitEvent(event, vlak);
        return { x: binnen(snap(p.x), VLOER_B), y: binnen(snap(p.y), VLOER_H) };
    }

    /** Houd een muur recht: kies de as waarin de meeste beweging zit. */
    function rechtHouden(begin, eind) {
        var dx = Math.abs(eind.x - begin.x);
        var dy = Math.abs(eind.y - begin.y);
        if (dx >= dy) return { x: eind.x, y: begin.y };
        return { x: begin.x, y: eind.y };
    }

    /** De lengte van een segment in meters, met een komma zoals we het schrijven. */
    function lengteTekst(el) {
        var dx = el.x2 - el.x1;
        var dy = el.y2 - el.y1;
        var meters = Math.sqrt(dx * dx + dy * dy) / PER_METER;
        return meters.toFixed(2).replace('.', ',') + ' m';
    }

    /** Een segment als rechthoek met dikte, voor muren en de gaten erin. */
    function balk(el, dikte) {
        var d = dikte || MUUR_DIKTE;
        var x = Math.min(el.x1, el.x2) - d / 2;
        var y = Math.min(el.y1, el.y2) - d / 2;
        return {
            x: x,
            y: y,
            width: Math.abs(el.x2 - el.x1) + d,
            height: Math.abs(el.y2 - el.y1) + d
        };
    }

    /** Een blok (toonbank, vitrine) als rechthoek. */
    function blok(el) {
        return {
            x: Math.min(el.x1, el.x2),
            y: Math.min(el.y1, el.y2),
            width: Math.abs(el.x2 - el.x1),
            height: Math.abs(el.y2 - el.y1)
        };
    }

    /** Het middelpunt van een element (voor planten en labels). */
    function midden(el) {
        return { x: (el.x1 + el.x2) / 2, y: (el.y1 + el.y2) / 2 };
    }

    /** De kwartcirkel die laat zien welke kant een deur opendraait.
     *  ``flip`` draait hem naar de andere kant van de muur. */
    function draaiboog(el) {
        var r = Math.max(Math.abs(el.x2 - el.x1), Math.abs(el.y2 - el.y1));
        if (!r) return '';
        var horizontaal = Math.abs(el.x2 - el.x1) >= Math.abs(el.y2 - el.y1);
        var kant = el.flip ? -1 : 1;
        if (horizontaal) {
            return 'M ' + el.x2 + ' ' + el.y2 + ' A ' + r + ' ' + r + ' 0 0 ' +
                (el.flip ? 0 : 1) + ' ' + el.x1 + ' ' + (el.y1 + r * kant);
        }
        return 'M ' + el.x2 + ' ' + el.y2 + ' A ' + r + ' ' + r + ' 0 0 ' +
            (el.flip ? 1 : 0) + ' ' + (el.x1 + r * kant) + ' ' + el.y1;
    }

    /** De twee dunne lijnen van een raam, als een pad. */
    function raamlijnen(el) {
        var horizontaal = Math.abs(el.x2 - el.x1) >= Math.abs(el.y2 - el.y1);
        if (horizontaal) {
            var y = el.y1;
            return 'M ' + el.x1 + ' ' + (y - 3) + ' H ' + el.x2 +
                ' M ' + el.x1 + ' ' + (y + 3) + ' H ' + el.x2;
        }
        var x = el.x1;
        return 'M ' + (x - 3) + ' ' + el.y1 + ' V ' + el.y2 +
            ' M ' + (x + 3) + ' ' + el.y1 + ' V ' + el.y2;
    }

    /**
     * Zoek de muur die het dichtst bij een punt ligt en geef een deur- of
     * raam-segment op die muur terug. Zonder muur in de buurt: null, want een
     * deur hoort in een muur en nooit los op de vloer.
     */
    function opDichtsteMuur(punt, elementen, breedte) {
        var beste = null;
        var besteAfstand = 90; // verder dan dit telt niet meer als "op de muur"
        for (var i = 0; i < elementen.length; i++) {
            var el = elementen[i];
            if (el.kind !== 'muur') continue;
            var horizontaal = Math.abs(el.x2 - el.x1) >= Math.abs(el.y2 - el.y1);
            var afstand = horizontaal ? Math.abs(punt.y - el.y1) : Math.abs(punt.x - el.x1);
            var binnenSegment = horizontaal
                ? punt.x >= Math.min(el.x1, el.x2) && punt.x <= Math.max(el.x1, el.x2)
                : punt.y >= Math.min(el.y1, el.y2) && punt.y <= Math.max(el.y1, el.y2);
            if (!binnenSegment || afstand > besteAfstand) continue;
            besteAfstand = afstand;
            beste = { el: el, horizontaal: horizontaal };
        }
        if (!beste) return null;

        var half = (breedte || DEUR_BREEDTE) / 2;
        if (beste.horizontaal) {
            var minX = Math.min(beste.el.x1, beste.el.x2);
            var maxX = Math.max(beste.el.x1, beste.el.x2);
            var cx = Math.max(minX + half, Math.min(maxX - half, punt.x));
            return { x1: Math.round(cx - half), y1: beste.el.y1, x2: Math.round(cx + half), y2: beste.el.y1 };
        }
        var minY = Math.min(beste.el.y1, beste.el.y2);
        var maxY = Math.max(beste.el.y1, beste.el.y2);
        var cy = Math.max(minY + half, Math.min(maxY - half, punt.y));
        return { x1: beste.el.x1, y1: Math.round(cy - half), x2: beste.el.x1, y2: Math.round(cy + half) };
    }

    /** De maat van een tafel: breedte en diepte los, dus ook ovaal of langwerpig. */
    function tafelMaat(tafel) {
        return { w: tafel.size_x || TAFEL_MAAT, h: tafel.size_y || TAFEL_MAAT };
    }

    /** Houd een maat binnen wat de server accepteert. */
    function maatBinnen(waarde) {
        return Math.max(70, Math.min(260, Math.round(waarde)));
    }

    /** Vastklikken op tien eenheden (8 cm), zodat maten niet scheef eindigen. */
    function maatVastklikken(waarde) {
        return maatBinnen(Math.round(waarde / 10) * 10);
    }

    /** Vloer-eenheden als hele centimeters. */
    function naarCm(eenheden) {
        return Math.round(eenheden / PER_METER * 100);
    }

    /** Standaardmaten voor een blok dat je op de vloer zet, in vloer-eenheden. */
    function blokMaat(kind) {
        if (kind === 'toonbank') return { w: 64, h: 150 };
        if (kind === 'vitrine') return { w: 58, h: 170 };
        if (kind === 'plant') return { w: 26, h: 26 };
        return { w: 40, h: 40 };
    }

    /**
     * De vorm en maat van wat een gereedschap zou neerzetten, als percentages van
     * de vloer. Zo is het voorbeeld onder de vinger precies het ding dat komt, en
     * niet een algemeen vlak dat later kleiner wordt.
     */
    function voorbeeldMaat(tool, tafelMaat) {
        if (tool === 'tafel-rond' || tool === 'tafel-vierkant') {
            var maat = tafelMaat || TAFEL_MAAT;
            return { w: maat, h: maat, rond: tool === 'tafel-rond' };
        }
        var blokje = blokMaat(tool);
        return { w: blokje.w, h: blokje.h, rond: tool === 'plant' };
    }

    /** Een maat in eenheden als css-stijl (breedte en hoogte in procenten). */
    function maatStijl(punt, maat) {
        return 'left:' + (punt.x / VLOER_B * 100) + '%; top:' + (punt.y / VLOER_H * 100) +
            '%; width:' + (maat.w / VLOER_B * 100) + '%; height:' + (maat.h / VLOER_H * 100) + '%';
    }

    return {
        // Let op: lees de zaalmaat via vloer(), niet via een gekopieerde waarde.
        vloer: vloer,
        zetVloer: zetVloer,
        VLOER_MIN: VLOER_MIN,
        VLOER_MAX: VLOER_MAX,
        MUUR_DIKTE: MUUR_DIKTE,
        DEUR_BREEDTE: DEUR_BREEDTE,
        RAAM_BREEDTE: RAAM_BREEDTE,
        binnen: binnen,
        puntUitEvent: puntUitEvent,
        gesnaptPunt: gesnaptPunt,
        snapPunt: snapPunt,
        rechtHouden: rechtHouden,
        lengteTekst: lengteTekst,
        balk: balk,
        blok: blok,
        midden: midden,
        draaiboog: draaiboog,
        raamlijnen: raamlijnen,
        opDichtsteMuur: opDichtsteMuur,
        blokMaat: blokMaat,
        voorbeeldMaat: voorbeeldMaat,
        tafelMaat: tafelMaat,
        maatBinnen: maatBinnen,
        maatVastklikken: maatVastklikken,
        naarCm: naarCm,
        maatStijl: maatStijl,
        TAFEL_MAAT: TAFEL_MAAT
    };
})();

/*
 * De bouwlaag als svg-tekst.
 *
 * Alpine kan geen x-for binnen een <svg> doen (de gekloonde knopen belanden in
 * de html-namespace en tekenen niet), dus bouwen we de inhoud hier als string en
 * zetten die met x-html in de svg. Elk element krijgt data-idx mee, zodat een tik
 * op de vloer weet welk onderdeel geraakt is.
 */
window.kassaZaalTekening = (function () {
    var B = window.kassaZaalBouw;

    /* Het palet staat ook in kassa/models.py (FLOOR_COLORS); daar wordt het
       afgedwongen, hier alleen getekend. */
    var PALET = ['', '#452b17', '#B45309', '#d8c5b6', '#f3efed', '#6b8e5a', '#c17a6b'];

    /** De vulkleur van een onderdeel: eigen kleur, anders de standaard van dat soort. */
    function kleurVan(el, standaard) {
        return el.color ? el.color : standaard;
    }

    /** Maak tekst veilig voor in een svg (labels komen van de gebruiker). */
    function veilig(tekst) {
        return String(tekst || '')
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    function rect(vak, extra) {
        return '<rect x="' + vak.x + '" y="' + vak.y + '" width="' + vak.width +
            '" height="' + vak.height + '" ' + extra + '/>';
    }

    function muur(el, idx) {
        var kleur = el.color ? ' fill="' + el.color + '"' : ' fill="currentColor" fill-opacity="0.72"';
        return '<g data-idx="' + idx + '">' + rect(B.balk(el, null), kleur.trim()) +
            raakvlak(el) + '</g>';
    }

    /** Onzichtbare, ruimere zone zodat een dunne muur of deur te raken is. */
    function raakvlak(el) {
        return rect(B.balk(el, 40), 'fill="transparent"');
    }

    function deur(el, idx) {
        var gat = rect(B.balk(el, 16), 'fill="var(--color-background-light)"');
        var lijn = el.color
            ? 'stroke="' + el.color + '" stroke-opacity="0.8"'
            : 'stroke="currentColor" stroke-opacity="0.34"';
        var boog = '<path d="' + B.draaiboog(el) + '" fill="none" ' + lijn + ' stroke-width="1.6"/>';
        return '<g data-idx="' + idx + '">' + gat + boog + raakvlak(el) + '</g>';
    }

    function raam(el, idx) {
        var gat = rect(B.balk(el, 16), 'fill="var(--color-background-light)"');
        var kleur = el.color ? el.color : 'currentColor';
        var lijnen = '<path d="' + B.raamlijnen(el) + '" fill="none" stroke="' + kleur + '" ' +
            'stroke-opacity="0.6" stroke-width="1.6"/>';
        return '<g data-idx="' + idx + '">' + gat + lijnen + raakvlak(el) + '</g>';
    }

    function toonbank(el, idx) {
        return rect(B.blok(el), 'data-idx="' + idx + '" rx="2" fill="' +
            kleurVan(el, 'var(--color-background-dark)') +
            '" stroke="currentColor" stroke-opacity="0.28" stroke-width="1.4"');
    }

    function vitrine(el, idx) {
        return rect(B.blok(el), 'data-idx="' + idx + '" rx="16" fill="' +
            kleurVan(el, 'var(--color-background)') +
            '" stroke="currentColor" stroke-opacity="0.28" stroke-width="1.4"');
    }

    function plant(el, idx) {
        var m = B.midden(el);
        return '<circle data-idx="' + idx + '" cx="' + m.x + '" cy="' + m.y + '" r="13" ' +
            'fill="' + kleurVan(el, 'var(--color-background)') +
            '" stroke="currentColor" stroke-opacity="0.26" stroke-width="1.2"/>';
    }

    function zonelabel(el, idx) {
        var m = B.midden(el);
        return '<text data-idx="' + idx + '" x="' + m.x + '" y="' + m.y + '" ' +
            'fill="' + kleurVan(el, 'currentColor') + '" fill-opacity="0.75" font-size="20" font-weight="700" ' +
            'letter-spacing="2">' + veilig(el.label) + '</text>';
    }

    var TEKENAARS = {
        muur: muur, zonegrens: muur, deur: deur, raam: raam,
        toonbank: toonbank, vitrine: vitrine, plant: plant, zonelabel: zonelabel
    };
    // Muren eerst, dan de gaten erin, dan wat er los op de vloer staat.
    var VOLGORDE = ['muur', 'zonegrens', 'deur', 'raam', 'toonbank', 'vitrine', 'plant', 'zonelabel'];

    /** De hele bouwlaag als svg-tekst, in tekenvolgorde. */
    function bouwlaag(elementen) {
        var uit = [];
        for (var v = 0; v < VOLGORDE.length; v++) {
            for (var i = 0; i < elementen.length; i++) {
                var el = elementen[i];
                if (el.kind !== VOLGORDE[v]) continue;
                var tekenaar = TEKENAARS[el.kind];
                if (tekenaar) uit.push(tekenaar(el, i));
            }
        }
        return uit.join('');
    }

    /** De muur die nu getrokken wordt, in accentkleur. */
    function voorbeeldMuur(muurEl) {
        if (!muurEl) return '';
        return rect(B.balk(muurEl, null), 'fill="var(--color-accent)" fill-opacity="0.65"');
    }

    return { bouwlaag: bouwlaag, voorbeeldMuur: voorbeeldMuur, PALET: PALET };
})();
