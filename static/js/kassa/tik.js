/*
 * Kassa: een tegel reageert meteen op de vinger (PLAN_KASSA_HANDHELD, COMMIT_7).
 *
 * Chrome op Android zet :active pas als de tik zeker is (na ruim 100 ms) en stuurt de klik pas
 * na het loslaten plus de gebaarherkenning. Deze listeners op het document:
 * - pointerdown: meteen klasse is-ingedrukt op de producttegel (CSS: zonder overgang), ruim voor
 *   :active van Chrome (C16a; was 50 ms stilte, zie instelling.wachtMs);
 * - knoppen (button, link, role=button): ook meteen is-ingedrukt bij pointerdown en 120 ms na het
 *   loslaten weer uit; de klik blijft van de browser (C16a, de productowner 14 dec: "als ik tik op een knop
 *   voelt het net alsof er nog een kleine vertraging op zit");
 * - pointerup (kort, niet bewogen): oplichten (120 ms) en bij een tegel die zeker meteen op de bon
 *   gaat het nieuwe aantal tonen; na dat frame de klik zelf geven, en de klik die de browser daarna
 *   nog stuurt inslikken (handheld 12 dec: eerst zien, dan rekenen). Zo komt elke tik precies één keer op de bon, ook bij snel dubbel tikken.
 * Scrollen breekt af: meer dan 10 px bewegen of pointercancel (de browser neemt het scrollen
 * over); een lange druk (> 400 ms, Chrome maakt er vanaf 500 ms geen klik meer van) laat de
 * klik aan de browser.
 *
 * Safari 14-safe (kassa-iPad): var, function-expressies, geen ?./spread/destructuring.
 */
(function () {
    var KLASSE = 'is-ingedrukt';
    // Producttegels en de keuzes in het keuzeblad (smaken, extra's): zonder de blauwe tik-kleur van
    // Chrome zag je bij een keuze 100-150 ms niets (productowner 12 dec, "ijssmaken voelt weer traag").
    var DOELEN = '.k-ptegel, .k-blad-chip';
    var MAX_BEWEGING = 10;
    var MAX_DRUK_MS = 400;
    var SLIK_MS = 600;
    var ZICHTBAAR_MS = 120;
    // Knoppen die zelf geen tegel zijn: alleen oplichten, de klik doet de browser.
    var KNOPPEN = 'button, a[href], [role="button"]';
    // Wachttijd voor het oplichten van een tegel; window.kassaTik.instelling, zodat de meter kan
    // vergelijken. 0 = in dezelfde taak als pointerdown, dus in het eerstvolgende frame (C16a).
    var instelling = { wachtMs: 0 };
    var knop = null;
    // De tegel waarvan het oplichten al in een frame stond (requestAnimationFrame na het aanzetten).
    var getekend = null;
    var knopUit = null;
    var wachter = null;
    var uitzetter = null;
    var opgelicht = null;
    var tegel = null;
    var startX = 0;
    var startY = 0;
    var startT = 0;
    var teSlikken = 0;
    var slikTot = 0;

    function nu() {
        return Date.now();
    }

    function los() {
        clearTimeout(wachter);
        if (tegel) tegel.classList.remove(KLASSE);
        tegel = null;
    }

    function knopLos() {
        clearTimeout(knopUit);
        if (knop) knop.classList.remove(KLASSE);
        knop = null;
    }

    // Een knop licht op in dezelfde taak als pointerdown: het eerstvolgende frame toont het.
    function knopNeer(e) {
        knopLos();
        var k = e.target && e.target.closest ? e.target.closest(KNOPPEN) : null;
        if (!k || k.disabled || k.getAttribute('aria-disabled') === 'true') return;
        knop = k;
        k.classList.add(KLASSE);
    }

    function knopOp() {
        var k = knop;
        if (!k) return;
        // Wat nog in de rij staat eerst op de bon, vóór de klik van deze knop (Afrekenen, mandje, ...).
        spoel();
        clearTimeout(knopUit);
        knopUit = setTimeout(function () {
            k.classList.remove(KLASSE);
            if (knop === k) knop = null;
        }, ZICHTBAAR_MS);
    }

    function neer(e) {
        if (e.button > 0) return;
        los();
        getekend = null;
        startX = e.clientX;
        startY = e.clientY;
        startT = nu();
        var doel = e.target && e.target.closest ? e.target.closest(DOELEN) : null;
        if (!doel) {
            knopNeer(e);
            return;
        }
        knopLos();
        if (doel.classList.contains('is-unavailable')) return;
        tegel = doel;
        popUit(doel);
        // Meteen oplichten (C16a); wordt het een veeg, dan gaat het bij 10 px bewegen weer uit.
        var deze = tegel;
        if (instelling.wachtMs <= 0) {
            deze.classList.add(KLASSE);
            requestAnimationFrame(function () { if (deze.classList.contains(KLASSE)) getekend = deze; });
            return;
        }
        wachter = setTimeout(function () {
            if (tegel === deze) {
                deze.classList.add(KLASSE);
                requestAnimationFrame(function () { if (deze.classList.contains(KLASSE)) getekend = deze; });
            }
        }, instelling.wachtMs);
    }

    function beweeg(e) {
        if (!tegel && !knop) return;
        if (Math.abs(e.clientX - startX) > MAX_BEWEGING || Math.abs(e.clientY - startY) > MAX_BEWEGING) {
            los();
            knopLos();
        }
    }

    // Gaat een tik op deze tegel zeker meteen op de bon (geen keuzeblad, uitklapvak of tekst)? Volgt
    // tileClick (product-picker.js) en keuzeblad.start; bij twijfel nee, dan komt het cijfer na de klik.
    function direct(p) {
        if (!p || p._unavailable || p.allows_custom_text) return false;
        if (p.variants && p.variants.length) return false;
        var lijsten = p.keuzelijsten || [];
        // Zonder keuzelijsten: opties openen het uitklapvak. Met keuzelijsten beslist het keuzeblad.
        if (!lijsten.length) return !(p.options && p.options.length);
        return lijsten.every(function (l) {
            var keuzes = l.keuzes || [];
            if (keuzes.length <= 1) return true;
            var getal = keuzes.every(function (k) { return k.getal !== null && k.getal !== undefined && k.getal !== ''; });
            return !(l.min >= 1) && !getal;
        });
    }

    // Het cijfer op de tegel vooruit zetten (handheld 12 dec, de productowner "1a"): de afhandeling van een
    // tik kost op de L2s ~170 ms; zo staat het nieuwe aantal al in het eerste frame na het loslaten.
    function cijferVooruit(t) {
        var A = window.Alpine;
        var d = A && A.$data && window.kassaTegelAantal ? A.$data(t) : null;
        if (!d || !d.getQtyInLines || !direct(d.p)) return null;
        window.kassaTegelAantal(t, d.getQtyInLines(d.p.id) + wachtendOp(t) + 1);
        pop(t);
        return d;
    }

    // Het aantal licht op en wordt even groter, bij elke tik opnieuw (C16c; de productowner 14 dec: "ik wil dat het
    // aantal dan ook even oplicht en groter wordt"). Een klasse, geen animatie: element.animate maakte op de
    // L2s bij elke tik een nieuwe laag (Layerize per reeks 99 -> 185 ms) en de volgende tik wachtte twee keer
    // zo lang. is-pop zet het blokje groter en goud (handheld_tik.css, een vaste transform zonder eigen
    // laag); POP_MS later gaat hij eraf. Bij het neerzetten op dezelfde tegel gaat hij eerst uit, zodat elke
    // tik opnieuw popt. De puls van gelukt() slaat dit blokje daarna over.
    var POP = 'is-pop';
    var POP_MS = 180;
    var GEPOPT_MS = 1500;

    function badgeVan(t) {
        return t && t.querySelector ? t.querySelector('.pos-tile-qty-badge') : null;
    }

    function pop(t) {
        if (past('(prefers-reduced-motion: reduce)')) return;
        var b = badgeVan(t);
        if (!b) return;
        b.classList.add(POP);
        clearTimeout(b.kassaPopTimer);
        b.kassaPopTimer = setTimeout(function () { b.classList.remove(POP); }, POP_MS);
        t.kassaGepopt = nu();
    }

    function popUit(t) {
        var b = badgeVan(t);
        if (!b || !b.classList.contains(POP)) return;
        clearTimeout(b.kassaPopTimer);
        b.classList.remove(POP);
    }

    // ── Bundelen bij snel tikken (C16b; de productowner 14 dec: "als je heel snel op verschillende achter elkaar
    // drukt dan voelt ie iets laggy") ────────────────────────────────────────────────────────────────
    // Een regel op de bon kost op de L2s ~85 ms werk (Alpine werkt de bon en de totalen bij); bij tikken om
    // de ~170 ms wachtte de volgende aanraking daarop. De eerste tik gaat meteen op de bon zoals altijd.
    // Volgt binnen BUNDEL_MS een volgende tik op een tegel die zeker meteen op de bon gaat, dan licht die op
    // en zet hij zijn cijfer vooruit, maar de klik wacht in de rij. De rij gaat in één taak op de bon (Alpine
    // werkt dan één keer bij) zodra er RUST_MS niets getikt is, uiterlijk na MAX_BUNDEL_MS, en altijd vóór
    // een andere tik (knop, keuzeblad-tegel) en als de kassa uit beeld gaat. Niet bij een open tafel: daar
    // gaat elke tik apart naar de server.
    var BUNDEL_MS = 300;
    var RUST_MS = 250;
    var MAX_BUNDEL_MS = 900;
    var rij = [];
    var rijSinds = 0;
    var spoelTimer = null;
    var laatsteOp = -Infinity;

    function wachtendOp(t) {
        var n = 0;
        for (var i = 0; i < rij.length; i++) if (rij[i].t === t) n += 1;
        return n;
    }

    function tafelOpen() {
        return !!document.querySelector('.pos-summary.is-tafel');
    }

    function spoel() {
        clearTimeout(spoelTimer);
        spoelTimer = null;
        if (!rij.length) return;
        var lijst = rij;
        rij = [];
        for (var i = 0; i < lijst.length; i++) lijst[i].t.click();
        // Daarna het echte aantal op elke tegel (ging een toevoeging toch anders).
        setTimeout(function () {
            for (var j = 0; j < lijst.length; j++) window.kassaTegelVul(lijst[j].t, lijst[j].d.p, lijst[j].d);
        }, 0);
    }

    function inRij(t, d) {
        if (!rij.length) rijSinds = nu();
        rij.push({ t: t, d: d });
        clearTimeout(spoelTimer);
        var over = Math.max(0, rijSinds + MAX_BUNDEL_MS - nu());
        spoelTimer = setTimeout(spoel, Math.min(RUST_MS, over));
    }

    // Na het eerstvolgende frame (dus na het tekenen).
    function naFrame(f) {
        requestAnimationFrame(function () { setTimeout(f, 0); });
    }

    function op() {
        knopOp();
        var t = tegel;
        tegel = null;
        clearTimeout(wachter);
        if (!t) return;
        // Lichtte hij tijdens het drukken al op en ging er sindsdien een frame voorbij, dan staat dat
        // al in beeld. Bij een heel snelle tik (korter dan een frame) eerst tekenen, dan klikken.
        var alInBeeld = t.classList.contains(KLASSE) && getekend === t;
        t.classList.add(KLASSE);
        if (nu() - startT <= MAX_DRUK_MS) {
            teSlikken += 1;
            slikTot = nu() + SLIK_MS;
            // Eerst tekenen, dan pas de klik met de bon en de rest: als er een cijfer vooruit staat,
            // of als het oplichten nog niet in beeld was (heel snelle tik). Anders meteen klikken: een
            // frame wachten maakte het keuzeblad op de balie ~40 ms trager zonder iets te tonen (C10e).
            var d = cijferVooruit(t);
            var snel = nu() - laatsteOp < BUNDEL_MS;
            laatsteOp = nu();
            if (d && (rij.length || snel) && !tafelOpen()) {
                inRij(t, d);
                d = null;
                alInBeeld = null;
            } else {
                spoel();
            }
            if (alInBeeld === null) {
                // In de rij: de klik komt bij het spoelen.
            } else if (!d && !alInBeeld) {
                naFrame(function () { t.click(); });
            } else if (d) {
                naFrame(function () {
                    t.click();
                    // Ging het toch anders (niet toegevoegd): het echte aantal terug.
                    setTimeout(function () { window.kassaTegelVul(t, d.p, d); }, 0);
                });
            } else {
                t.click();
            }
        }
        // De klasse blijft even staan na het loslaten, zodat ook een snelle tik zichtbaar oplicht.
        // Eén timer: bij snel tikken haalt de timer van de vorige tik het oplichten niet weg.
        // Een andere tegel die nog oplichtte gaat meteen uit.
        clearTimeout(uitzetter);
        if (opgelicht && opgelicht !== t) opgelicht.classList.remove(KLASSE);
        opgelicht = t;
        uitzetter = setTimeout(function () { t.classList.remove(KLASSE); opgelicht = null; }, ZICHTBAAR_MS);
    }

    // De klik van de browser na een tik die hierboven al gegeven is: niet nog een keer.
    function klik(e) {
        if (!e.isTrusted || teSlikken <= 0) return;
        if (nu() > slikTot) {
            teSlikken = 0;
            return;
        }
        teSlikken -= 1;
        e.preventDefault();
        e.stopImmediatePropagation();
    }

    // ── Gelukt: voelen en zien dat een toevoeging binnen is (COMMIT_8) ──────────────────
    // Een trilling van 10 ms (alleen touch) en een korte puls op het aantal-blokje van de tegel
    // en het totaal in de onderbalk. Alleen transform via element.animate: geen layout, en een
    // nieuwe tik vervangt de lopende puls, dus snel tikken stapelt niets op. Geen geluid, niets
    // bij scrollen of bij een mislukte toevoeging (dan wordt gelukt niet aangeroepen).
    var PULS = [{ transform: 'scale(1)' }, { transform: 'scale(1.18)' }, { transform: 'scale(1)' }];
    var lopend = [];

    function past(query) {
        return !!(window.matchMedia && window.matchMedia(query).matches);
    }

    function puls(elementen) {
        for (var i = 0; i < elementen.length; i++) {
            var el = elementen[i];
            // Geen getClientRects meer: dat dwong na elke bonregel een lay-out af (C16b-profiel). Een
            // animatie op een verborgen element kost niets.
            if (!el.animate) continue;
            lopend.push(el.animate(PULS, { duration: 140, easing: 'ease-out' }));
        }
    }

    function gelukt(productId) {
        if (navigator.vibrate && past('(pointer: coarse)')) navigator.vibrate(10);
        if (past('(prefers-reduced-motion: reduce)')) return;
        // Een frame na de bonregel: dan staat het nieuwe aantal (of het eerste blokje) er, en het
        // frame met de regel zelf hoeft de puls niet mee te dragen.
        requestAnimationFrame(function () {
            requestAnimationFrame(function () {
                while (lopend.length) lopend.pop().cancel();
                var lijst = [].slice.call(document.querySelectorAll('.pos-mobile-footer .pos-total-amount'));
                // De tegels van dit product (Verkoop en Bestelling); popte het blokje al bij de tik (C16c),
                // dan niet nog een keer.
                var tegels = productId ? document.querySelectorAll('.k-ptegel[data-pid="' + Number(productId) + '"]') : [];
                for (var i = 0; i < tegels.length; i++) {
                    if (nu() - (tegels[i].kassaGepopt || -Infinity) < GEPOPT_MS) continue;
                    var badge = tegels[i].querySelector('.pos-tile-qty-badge');
                    if (badge) lijst.push(badge);
                }
                puls(lijst);
            });
        });
    }

    function weg() {
        los();
        knopLos();
    }

    document.addEventListener('visibilitychange', function () { if (document.hidden) spoel(); });

    window.kassaTik = { spoel: spoel, neer: neer, beweeg: beweeg, op: op, los: weg, klik: klik, gelukt: gelukt, direct: direct, KLASSE: KLASSE, instelling: instelling };

    document.addEventListener('pointerdown', neer, { passive: true });
    document.addEventListener('pointermove', beweeg, { passive: true });
    document.addEventListener('pointerup', op, { passive: true });
    document.addEventListener('pointercancel', weg, { passive: true });
    document.addEventListener('click', klik, true);
})();
