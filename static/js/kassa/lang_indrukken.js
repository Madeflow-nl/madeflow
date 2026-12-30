/*
 * Kassa op de handheld: lang indrukken op een producttegel opent een klein menu (PLAN_KASSA_HANDHELD
 * COMMIT_13b, proef de productowner 10 dec): "Extra's of zonder" (het keuzeblad open, ook als niets verplicht is),
 * 2x-5x meteen op de bon (alleen bij een product dat zonder keus op de bon gaat) en Annuleer.
 * Lang = 450 ms stil; meer dan 10 px bewegen (scrollen) of loslaten breekt af. tik.js geeft na 400 ms
 * zelf geen klik meer; de klik die de browser bij dezelfde aanraking nog stuurt, slikt deze module in.
 * Alleen op een smal scherm. Markup: kassa/templates/kassa/_lang_indrukken.html.
 *
 * Safari 14-safe: var, function-expressies, geen ?./spread/destructuring.
 */
(function () {
    var LANG_MS = 450;
    var MAX_BEWEGING = 10;
    var wachter = null;
    var startX = 0;
    var startY = 0;
    // De klik die nog bij het lang indrukken hoort (zelfde aanraking) niet laten tellen.
    var negeerKlik = false;
    var huidig = null;

    function smal() {
        return !!(window.matchMedia && window.matchMedia('(max-width: 640px)').matches);
    }

    function menu() {
        return document.querySelector('[data-k-langmenu]');
    }

    function stop() {
        clearTimeout(wachter);
        wachter = null;
    }

    function sluit() {
        var m = menu();
        if (m) m.hidden = true;
        huidig = null;
    }

    function open(tegel) {
        var d = window.Alpine && window.Alpine.$data ? window.Alpine.$data(tegel) : null;
        var m = menu();
        if (!d || !d.p || !m) return false;
        var p = d.p;
        var keuzes = !!(p.keuzelijsten && p.keuzelijsten.length && window.keuzebladStartOpen &&
            !(p.variants && p.variants.length) && !p.allows_custom_text);
        var aantal = !!(window.kassaTik && window.kassaTik.direct && window.kassaTik.direct(p));
        if (!keuzes && !aantal) return false;
        if (window.kassaTik) window.kassaTik.los();
        m.querySelector('[data-k-langmenu-naam]').textContent = p.name || '';
        m.querySelector('[data-a="keuzes"]').hidden = !keuzes;
        m.querySelector('[data-k-langmenu-aantal]').hidden = !aantal;
        huidig = { p: p, d: d };
        m.hidden = false;
        if (navigator.vibrate) navigator.vibrate(15);
        return true;
    }

    function neer(e) {
        stop();
        negeerKlik = false;
        if (e.button > 0 || !smal()) return;
        var tegel = e.target && e.target.closest ? e.target.closest('.k-ptegel') : null;
        if (!tegel || tegel.classList.contains('is-unavailable')) return;
        startX = e.clientX;
        startY = e.clientY;
        wachter = setTimeout(function () {
            wachter = null;
            if (open(tegel)) negeerKlik = true;
        }, LANG_MS);
    }

    function beweeg(e) {
        if (!wachter) return;
        if (Math.abs(e.clientX - startX) > MAX_BEWEGING || Math.abs(e.clientY - startY) > MAX_BEWEGING) stop();
    }

    // De klik die de browser na het lang indrukken nog op de tegel stuurt: niet op de bon.
    function klik(e) {
        if (!negeerKlik) return;
        negeerKlik = false;
        e.preventDefault();
        e.stopImmediatePropagation();
    }

    function kies(e) {
        var b = e.target && e.target.closest ? e.target.closest('button[data-a]') : null;
        var m = menu();
        if (!m || !huidig) return;
        if (!b) {
            if (e.target === m) sluit();
            return;
        }
        var actie = b.getAttribute('data-a');
        var keuze = huidig;
        sluit();
        if (actie === 'keuzes') {
            window.keuzebladStartOpen(keuze.p, keuze.d);
        } else if (/^[2-5]$/.test(actie)) {
            for (var i = 0; i < Number(actie); i++) keuze.d.tileClick(keuze.p);
        }
    }

    // Het eigen menu van Chrome bij lang indrukken (tekst kiezen, Google zoeken) niet in de kassa.
    function contextmenu(e) {
        if (!smal()) return;
        var el = e.target;
        if (el && el.closest && el.closest('input, textarea')) return;
        e.preventDefault();
    }

    window.kassaLangIndrukken = { neer: neer, beweeg: beweeg, stop: stop, klik: klik, kies: kies, open: open, sluit: sluit, LANG_MS: LANG_MS };

    document.addEventListener('pointerdown', neer, { passive: true });
    document.addEventListener('pointermove', beweeg, { passive: true });
    document.addEventListener('pointerup', stop, { passive: true });
    document.addEventListener('pointercancel', stop, { passive: true });
    document.addEventListener('click', klik, true);
    document.addEventListener('contextmenu', contextmenu, true);
    document.addEventListener('click', kies);
})();
