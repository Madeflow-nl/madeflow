/**
 * Houdbaarheid van het webshop-mandje: 48 uur na de laatste wijziging.
 *
 * Het mandje leeft in localStorage en overleefde tot nu toe onbeperkt. Een klant
 * die vorige week een zondagsbrood in het mandje legde en niet afrekende, vond dat
 * brood weken later terug, met een afhaaldatum die allang voorbij was. Dat leidde
 * tot verwarring bij echte klanten.
 *
 * Werking: bij elke wijziging schrijft dit script een tijdstempel weg (het luistert
 * op `cart-updated`, dat elke schrijfplek al dispatcht, dus de schrijvers zelf
 * hoeven niets te weten). Bij het laden van een pagina wordt een mandje ouder dan
 * 48 uur opgeruimd. De klok loopt opnieuw bij elke wijziging: wie na 47 uur nog
 * een brood toevoegt, heeft weer 48 uur.
 *
 * Keuzes, bewust:
 * - Een mandje zonder tijdstempel geldt als oud en gaat weg. Dat is precies wat we
 *   willen bij de eerste keer laden na deploy: de bestaande, onbekend oude mandjes
 *   zijn de mandjes die de verwarring veroorzaken.
 * - Een tijdstempel in de toekomst (klant heeft zijn klok verzet) bewaart het
 *   mandje. Een verzette klok is geen bewijs van ouderdom, en stilletjes het mandje
 *   van een actieve klant wissen is erger dan het te lang bewaren.
 * - Staat er een open order uit Mollie (`open_order`, checkout-open-order.js), dan
 *   verloopt het mandje niet (hooguit 30 dagen na het bestellen): het hoort bij die order, en "Iets aanpassen" moet het
 *   mandje teruggeven. Alleen de server weet of de order nog open is; is hij betaald
 *   of vervallen, dan gaat `open_order` weg en loopt de gewone klok weer
 *   (docs/features/checkout-post.md, punt 5).
 * - Opruimen gebeurt bij page-load en bij terugkeer uit de bfcache (`pageshow`),
 *   niet op een timer of bij tab-focus. Zo valt een mandje nooit weg onder de
 *   handen van een klant die op dat moment aan het afrekenen is.
 *
 * Safari 14 / iOS 14 baseline: var, function, geen moderne API's. localStorage kan
 * gooien (private mode, quota), dus elke toegang zit in een try/catch.
 */
(function () {
    'use strict';

    var CART_KEY = 'cart';
    var STAMP_KEY = 'cart_saved_at';
    var OPEN_ORDER_KEY = 'open_order';
    var OPEN_ORDER_MAX_MS = 30 * 24 * 60 * 60 * 1000;
    var MAX_AGE_MS = 48 * 60 * 60 * 1000;

    function readRaw(key) {
        try {
            return window.localStorage.getItem(key);
        } catch (e) {
            return null;
        }
    }

    function writeRaw(key, value) {
        try {
            window.localStorage.setItem(key, value);
        } catch (e) {
            /* private mode of quota: houdbaarheid is dan niet te bewaken, doorwerken */
        }
    }

    function removeRaw(key) {
        try {
            window.localStorage.removeItem(key);
        } catch (e) {
            /* zie writeRaw */
        }
    }

    /** Bevat de opgeslagen waarde een mandje met regels? Onleesbaar telt als leeg. */
    function hasItems(raw) {
        if (!raw) {
            return false;
        }
        try {
            var items = JSON.parse(raw);
            return Object.prototype.toString.call(items) === '[object Array]' && items.length > 0;
        } catch (e) {
            return false;
        }
    }

    /**
     * Is een mandje met deze tijdstempel over de datum? Pure functie, zonder storage.
     *
     * Waarheids-contract: geen of onleesbare stempel = te oud (true). Een stempel in
     * de toekomst = niet te oud (false), zie de keuzes hierboven.
     */
    function isStale(stampRaw, now) {
        var stamp = parseInt(stampRaw, 10);
        if (!stampRaw || isNaN(stamp)) {
            return true;
        }
        var age = now - stamp;
        if (age < 0) {
            return false;
        }
        return age > MAX_AGE_MS;
    }

    /**
     * Houdt een open order het mandje nog vast? Hooguit OPEN_ORDER_MAX_MS na het
     * bestellen (de langste verlooptermijn die een bakker kan instellen); daarna,
     * of zonder leesbare tijd, telt de gewone klok weer. Een betaling buiten deze
     * browser laat `open_order` anders eeuwig staan.
     */
    function houdtVast(openRaw, now) {
        if (!openRaw) {
            return false;
        }
        try {
            var tijd = Number(JSON.parse(openRaw).tijd);
            return !isNaN(tijd) && tijd > 0 && now - tijd < OPEN_ORDER_MAX_MS;
        } catch (e) {
            return false;
        }
    }

    /** Zet de klok op nu, of ruim de stempel op als er geen mandje (meer) is. */
    function touch(now) {
        if (hasItems(readRaw(CART_KEY))) {
            writeRaw(STAMP_KEY, String(now));
        } else {
            removeRaw(STAMP_KEY);
        }
    }

    function clear() {
        removeRaw(CART_KEY);
        removeRaw(STAMP_KEY);
    }

    /**
     * Ruim een verlopen mandje op. Geeft true terug als er daadwerkelijk gewist is,
     * zodat de aanroeper de UI kan laten bijwerken.
     */
    function sweep(now) {
        var raw = readRaw(CART_KEY);
        if (!hasItems(raw)) {
            /* leeg of onleesbaar mandje: opruimen zodat er geen wees-stempel blijft staan */
            if (raw !== null) {
                removeRaw(CART_KEY);
            }
            removeRaw(STAMP_KEY);
            return false;
        }
        if (houdtVast(readRaw(OPEN_ORDER_KEY), now)) {
            return false;  /* mandje hoort bij een open order: blijft */
        }
        if (isStale(readRaw(STAMP_KEY), now)) {
            clear();
            return true;
        }
        return false;
    }

    function sweepAndNotify() {
        if (sweep(Date.now())) {
            window.dispatchEvent(new CustomEvent('cart-updated'));
        }
    }

    function regelSleutel(regel) {
        return regel && (regel.cart_key || String(regel.product_id));
    }

    /**
     * Mandje min wat al betaald is: per regel (cart_key, anders product_id) gaat het
     * betaalde aantal eraf, wat erbij kwam blijft. Geeft de nieuwe ruwe waarde, of
     * null als er niets overblijft. Onleesbaar: het huidige mandje ongewijzigd.
     * Gebruikt door checkout-open-order.js en open-order-pagina.js bij "betaald".
     */
    function zonderBetaald(huidigRaw, betaaldRaw) {
        var huidig;
        var betaald;
        try {
            huidig = JSON.parse(huidigRaw || '[]');
            betaald = JSON.parse(betaaldRaw || '[]');
        } catch (e) {
            return huidigRaw;
        }
        if (Object.prototype.toString.call(huidig) !== '[object Array]' ||
            Object.prototype.toString.call(betaald) !== '[object Array]') {
            return huidigRaw;
        }
        var open = {};
        betaald.forEach(function (regel) {
            var sleutel = regelSleutel(regel);
            open[sleutel] = (open[sleutel] || 0) + (Number(regel.quantity) || 0);
        });
        var rest = [];
        huidig.forEach(function (regel) {
            var sleutel = regelSleutel(regel);
            var af = Math.min(open[sleutel] || 0, Number(regel.quantity) || 0);
            open[sleutel] = (open[sleutel] || 0) - af;
            var over = (Number(regel.quantity) || 0) - af;
            if (over > 0) {
                var kopie = JSON.parse(JSON.stringify(regel));
                kopie.quantity = over;
                rest.push(kopie);
            }
        });
        return rest.length ? JSON.stringify(rest) : null;
    }

    window.CartExpiry = {
        zonderBetaald: zonderBetaald,
        CART_KEY: CART_KEY,
        STAMP_KEY: STAMP_KEY,
        MAX_AGE_MS: MAX_AGE_MS,
        isStale: isStale,
        touch: touch,
        sweep: sweep
    };

    window.addEventListener('cart-updated', function () {
        touch(Date.now());
    });

    /* Terugkeer uit de bfcache: de tab kan dagen opengestaan hebben. */
    window.addEventListener('pageshow', function () {
        sweepAndNotify();
    });

    /* Nu meteen, vóór Alpine de mandje-componenten initialiseert. */
    sweep(Date.now());
})();
