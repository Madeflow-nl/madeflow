/*
 * Kassa: het label op een producttegel (PLAN_KASSA_ZOALS_DE_DEMO, COMMIT_05).
 *
 * Zoals de demo: een product met een verplichte keuze laat zien wat er gevraagd wordt.
 * - een verplichte lijst met meer dan één keuze: de naam van de lijst ("Smaken");
 * - een verplichte lijst met precies één keuze: "Kies" (productowner 29 nov: niet "Kies 1");
 * - alleen een getal-lijst (Personen, ook als hij niet verplicht is): de naam, ingekort ("Pers.");
 * - alleen vrije lijsten, lijsten met één keuze of geen lijsten: geen label.
 * Aan de balie tellen lijsten met "niet aan de balie" niet mee (zelfde regel als het keuzeblad).
 *
 * Safari 14-safe (kassa-iPad): var, function-expressies, geen ?./spread/destructuring.
 */
(function () {
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };

    function isGetalLijst(lijst) {
        var keuzes = lijst.keuzes || [];
        return keuzes.length > 0 && keuzes.every(function (k) {
            return k.getal !== null && k.getal !== undefined && k.getal !== '';
        });
    }

    function kort(naam) {
        naam = String(naam || '').trim();
        return naam.length > 7 ? naam.slice(0, 4) + '.' : naam;
    }

    function isBalie() {
        return !!(document.body && document.body.getAttribute('data-balie') === '1');
    }

    window.kassaTegelLabel = function (product, balie) {
        if (balie === undefined) balie = isBalie();
        var lijsten = ((product && product.keuzelijsten) || []).filter(function (l) {
            var telt = (l.min || 0) > 0 || isGetalLijst(l);
            // Een lijst met één keuze kiest vanzelf (coupe: "1 persoon"), dus daar is niets te vragen.
            return telt && !(balie && l.niet_aan_balie) && l.keuzes && l.keuzes.length > 1;
        });
        var keuze = null;
        var getal = null;
        lijsten.forEach(function (l) {
            if (isGetalLijst(l)) {
                if (!getal) getal = l;
            } else if (!keuze) {
                keuze = l;
            }
        });
        if (keuze) return (keuze.max || 0) > 1 ? kort(keuze.naam) : gettext('Kies');
        if (getal) return kort(getal.naam);
        return '';
    };

    // ── De tegel vullen: één effect per tegel (PLAN_KASSA_HANDHELD, openen) ─────────────────
    // Eerder had elke tegel ~23 bindingen (x-show, x-text, :class ...): op de Sunmi L2s ~15 ms per
    // tegel om te bouwen. Nu één x-effect dat de vaste opbouw uit templates/kassa/_tegel.html vult en
    // alleen schrijft wat verandert. Het effect volgt wat het leest: het product, het aantal in het
    // mandje (alleen dit product, cart.js) en de prijscategorie.
    function tekst(el, t) { if (el.textContent !== t) el.textContent = t; }
    function toon(el, aan) { var w = aan ? '' : 'none'; if (el.style.display !== w) el.style.display = w; }
    function klasse(el, naam, aan) { if (el.classList.contains(naam) !== !!aan) el.classList.toggle(naam, !!aan); }

    function delen(el) {
        return el._kTegel || (el._kTegel = {
            wrap: el.querySelector('.pos-tile-img-wrap'),
            img: el.querySelector('.pos-tile-img'),
            body: el.querySelector('.pos-tile-body'),
            naam: el.querySelector('.pos-tile-name'),
            rij: el.querySelector('.k-ptegel-prijsrij'),
            prijs: el.querySelector('.pos-tile-price')
        });
    }

    // Een onderdeel dat meestal leeg is, pas maken als het iets te tonen heeft; daarna blijft het
    // staan en gaat het alleen aan of uit.
    function deel(d, naam, tag, klassen, plaats) {
        if (!d[naam]) {
            var x = document.createElement(tag);
            x.className = klassen;
            plaats(x);
            d[naam] = x;
        }
        return d[naam];
    }

    function zet(d, naam, waarde, tag, klassen, plaats) {
        if (!waarde && !d[naam]) return;
        var x = deel(d, naam, tag, klassen, plaats);
        toon(x, !!waarde);
        tekst(x, waarde || '');
    }

    // Alleen het aantal-blokje zetten (tik.js: het cijfer vóór de afhandeling, handheld 12 dec).
    // Via dezelfde delen als kassaTegelVul, zodat er nooit een tweede blokje ontstaat.
    window.kassaTegelAantal = function (el, aantal) {
        var d = delen(el);
        zet(d, 'badge', aantal > 0 ? aantal + '×' : '', 'span', 'pos-tile-qty-badge',
            function (x) { el.insertBefore(x, el.firstChild); });
        klasse(el, 'is-in-cart', aantal > 0);
    };

    window.kassaTegelVul = function (el, p, kiezer) {
        var d = delen(el);
        var aantal = kiezer.getQtyInLines(p.id);
        var pid = String(p.id);
        if (el.getAttribute('data-pid') !== pid) el.setAttribute('data-pid', pid);
        klasse(el, 'is-unavailable', p._unavailable);
        klasse(el, 'is-in-cart', aantal > 0);
        klasse(el, 'k-ptegel--tekst', !p.image_url);
        zet(d, 'badge', aantal > 0 ? aantal + '×' : '', 'span', 'pos-tile-qty-badge',
            function (x) { el.insertBefore(x, el.firstChild); });
        if (d.wrap) {
            toon(d.wrap, !!p.image_url);
            if (p.image_url && d.img.getAttribute('src') !== p.image_url) d.img.setAttribute('src', p.image_url);
            if (d.img.alt !== (p.name || '')) d.img.alt = p.name || '';
        }
        tekst(d.naam, p.name || '');
        var prijs = p.prices && p.prices[kiezer.activePriceCategory];
        tekst(d.prijs, prijs ? kiezer.formatPrice(parseFloat(prijs.incl)) : '');
        zet(d, 'label', window.kassaTegelLabel(p), 'em', 'k-ptegel-label',
            function (x) { d.rij.appendChild(x); });
        var soort = kiezer.voorraadChipClass(p);
        zet(d, 'voorraad', kiezer.voorraadChipText(p), 'span', 'pos-voorraad-chip',
            function (x) { d.body.insertBefore(x, d.vast || null); });
        if (d.voorraad) {
            var klassen = 'pos-voorraad-chip' + (soort ? ' ' + soort : '');
            if (d.voorraad.className !== klassen) d.voorraad.className = klassen;
        }
        var vast = p.vast_online;
        zet(d, 'vast', vast
            ? (el.getAttribute('data-t-vast') || '').split('%(aantal)s').join(vast.aantal).split('%(minuten)s').join(vast.minuten)
            : '', 'span', 'pos-voorraad-chip is-low', function (x) { d.body.appendChild(x); });
    };
})();
