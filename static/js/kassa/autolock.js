/**
 * Kassa auto-vergrendelen — stuurt de kassa naar het pin-ontgrendelscherm.
 *
 * Twee triggers, beide gestuurd door KassaSettings (via body-data-attributen):
 *   (a) inactiviteit: een client-side timer (reset op aanraking/klik/toets),
 *       bij timeout -> /pin/unlock/. Uit als de tijd 0 is.
 *   (b) na elke verkoop: een MutationObserver op de gedeelde .k-paid-vinkjes
 *       (verkoop/bestelling/afhaal); zodra er een zichtbaar wordt is er net iets
 *       afgerond -> na een korte pauze naar /pin/unlock/.
 *
 * "Vergrendelen" = de UI naar het pin-scherm sturen; de sessie blijft (geen
 * volledige uitlog). De afreken-logica wordt NIET aangeraakt - we lezen alleen
 * het bestaande succes-vinkje. Browser-baseline: Safari 14 (ES5: var/function,
 * geen arrow/optional chaining).
 */
(function () {
    'use strict';

    var LOCK_URL = '/pin/unlock/';
    var SALE_LOCK_DELAY_MS = 1500;
    var body = document.body;
    var minutes = parseInt(body.getAttribute('data-autolock-minutes'), 10) || 0;
    var lockAfterSale = body.getAttribute('data-lock-after-sale') === '1';
    var armed = false;

    function lock() {
        if (armed) {
            return;
        }
        // Offline afrekenen (wachtrij.js): zonder verbinding laadt het pin-scherm
        // niet en zou de kassa onbruikbaar worden. Dan niet vergrendelen.
        if (navigator.onLine === false ||
                (window.kassaWachtrij && window.kassaWachtrij.isVerbindingWeg())) {
            return;
        }
        armed = true;
        window.location.href = LOCK_URL;
    }

    function isVisible(el) {
        return el.offsetParent !== null && window.getComputedStyle(el).display !== 'none';
    }

    // (a) Inactiviteit.
    if (minutes > 0) {
        var idleMs = minutes * 60 * 1000;
        var timer = null;
        var resetTimer = function () {
            if (timer) {
                window.clearTimeout(timer);
            }
            timer = window.setTimeout(lock, idleMs);
        };
        var events = ['click', 'keydown', 'touchstart', 'mousemove'];
        for (var e = 0; e < events.length; e++) {
            document.addEventListener(events[e], resetTimer, { passive: true });
        }
        resetTimer();
    }

    // Staat het venster met de code van een verkochte cadeaubon open, dan wacht het
    // vergrendelen tot de medewerker het sluit: de code is het geld en moet over op de bon.
    // Zijn de codes nog onderweg (cadeaubon.js zet data-bon-ophalen), dan wacht het ook,
    // hooguit BON_OPHALEN_MAX_MS: een hangende verbinding mag de kassa niet open laten.
    var BON_OPHALEN_MAX_MS = 15000;
    function lockNaCadeaubon(gewacht) {
        gewacht = gewacht || 0;
        var ophalen = body.hasAttribute('data-bon-ophalen') && gewacht < BON_OPHALEN_MAX_MS;
        if (ophalen || document.getElementById('k-cadeaubon-verkocht-titel')) {
            window.setTimeout(function () { lockNaCadeaubon(gewacht + 1000); }, 1000);
            return;
        }
        lock();
    }

    // (b) Na elke verkoop: observeer de gedeelde succes-vinkjes.
    if (lockAfterSale) {
        var paidEls = document.querySelectorAll('.k-paid');
        for (var i = 0; i < paidEls.length; i++) {
            (function (el) {
                var wasVisible = isVisible(el);
                var observer = new MutationObserver(function () {
                    var visible = isVisible(el);
                    if (visible && !wasVisible) {
                        // Verkoop net afgerond: gun de medewerker het vinkje, vergrendel dan.
                        window.setTimeout(function () { lockNaCadeaubon(0); }, SALE_LOCK_DELAY_MS);
                    }
                    wasVisible = visible;
                });
                observer.observe(el, {
                    attributes: true,
                    attributeFilter: ['style', 'class', 'hidden']
                });
            })(paidEls[i]);
        }
    }
})();
