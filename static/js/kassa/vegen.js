/*
 * Kassa: vegen over de tegels wisselt van categorie, alleen op de handheld (PLAN_KASSA_HANDHELD C16).
 *
 * Naar links vegen opent de volgende categorie, naar rechts de vorige, in de volgorde van het
 * categoriemenu; aan het eind gebeurt niets. Telt alleen als de beweging duidelijk zijwaarts en snel is
 * (minstens MIN_PX opzij, twee keer zoveel opzij als omhoog of omlaag, binnen MAX_MS), zodat scrollen
 * door de lijst nooit van categorie wisselt. De tegel zelf doet niets: tik.js breekt een tik af zodra de
 * vinger meer dan 10 px beweegt. Alleen touch-events, passief: het scrollen wacht nergens op.
 *
 * Niet op de balie of tablet (breder dan 640 px), niet in "Alles" of bij zoeken (geen categorie open).
 *
 * Safari 14-safe (kassa-iPad): var, function-expressies, geen ?./spread/destructuring.
 */
(function () {
    'use strict';

    var MIN_PX = 60;
    var MAX_MS = 700;
    var HANDHELD = '(max-width: 640px)';
    var GRID = '[data-panel="verkoop"] .pos-product-grid';

    var start = null;

    function handheld() {
        return !!(window.matchMedia && window.matchMedia(HANDHELD).matches);
    }

    /** De volgende (richting 1) of vorige (-1) categorie, of null aan het eind of zonder open categorie. */
    function buur(kiezer, richting) {
        var cats = kiezer.categories || [];
        for (var i = 0; i < cats.length; i++) {
            if (cats[i].slug !== kiezer.activeCategory) continue;
            var doel = cats[i + richting];
            return doel ? doel.slug : null;
        }
        return null;
    }

    function veeg(grid, richting) {
        if (!window.Alpine || !window.Alpine.$data) return;
        var kiezer = window.Alpine.$data(grid);
        if (!kiezer || typeof kiezer.selectCategory !== 'function') return;
        var slug = buur(kiezer, richting);
        if (slug) kiezer.selectCategory(slug);
    }

    document.addEventListener('touchstart', function (e) {
        start = null;
        if (e.touches.length !== 1 || !handheld()) return;
        var grid = e.target && e.target.closest ? e.target.closest(GRID) : null;
        if (!grid) return;
        var t = e.touches[0];
        start = { grid: grid, x: t.clientX, y: t.clientY, t: Date.now() };
    }, { capture: true, passive: true });

    document.addEventListener('touchend', function (e) {
        var s = start;
        start = null;
        if (!s || !e.changedTouches.length || Date.now() - s.t > MAX_MS) return;
        var t = e.changedTouches[0];
        var dx = t.clientX - s.x;
        var dy = t.clientY - s.y;
        if (Math.abs(dx) < MIN_PX || Math.abs(dx) < 2 * Math.abs(dy)) return;
        veeg(s.grid, dx < 0 ? 1 : -1);
    }, { capture: true, passive: true });

    document.addEventListener('touchcancel', function () { start = null; }, { capture: true, passive: true });

    window.kassaVegen = { MIN_PX: MIN_PX, MAX_MS: MAX_MS, buur: buur };
})();
