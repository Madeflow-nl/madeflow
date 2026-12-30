/**
 * Kassa pincode-toetsenblok — progressive enhancement.
 *
 * Bedient een verborgen invoerveld (`.k-pin-fallback`, name="pin") via een
 * numeriek toetsenblok + zes cijfervakjes. Zonder JS blijft de kale form werken
 * (het invoerveld is dan zichtbaar; type 6 cijfers + verstuur). Met JS verbergt
 * de `.is-enhanced`-class dat veld en vult het toetsenblok het in; bij 6 cijfers
 * verstuurt het formulier automatisch.
 *
 * Gedeeld door pin_unlock.html (ontgrendelen) en pin_set.html (instellen).
 * Browser-baseline: Safari 14 (ES5-stijl: var/function, geen arrow/optional chaining).
 */
(function () {
    'use strict';

    var MAX_LEN = 6;

    // Letterlijke gettext-aanroep voor de extractie; zonder catalogus blijft het Nederlands.
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };

    function init(form) {
        // Eén of meer verborgen velden in volgorde: ontgrendelen heeft er één
        // (pin), instellen twee (pin + herhaling). Het toetsenblok vult het
        // actieve veld; vol -> volgend veld of versturen.
        var inputs = form.querySelectorAll('.k-pin-fallback');
        var dots = form.querySelectorAll('[data-pin-dots] .k-pin-dot');
        var keys = form.querySelectorAll('[data-key]');
        var erase = form.querySelector('[data-erase]');
        var promptEl = form.querySelector('[data-prompt]');
        if (!inputs.length || !dots.length) {
            return;
        }
        form.classList.add('is-enhanced');
        var active = 0;

        function current() {
            return inputs[active];
        }

        var stepEl = form.querySelector('[data-step]');

        function syncPrompt() {
            var label = current().getAttribute('data-step-prompt');
            if (promptEl && label) {
                promptEl.textContent = label;
            }
            if (stepEl && inputs.length > 1) {
                stepEl.textContent = gettext('Stap %(stap)s van %(totaal)s')
                    .replace('%(stap)s', active + 1)
                    .replace('%(totaal)s', inputs.length);
            }
        }

        function render() {
            var len = current().value.length;
            for (var i = 0; i < dots.length; i++) {
                if (i < len) {
                    dots[i].classList.add('is-filled');
                } else {
                    dots[i].classList.remove('is-filled');
                }
            }
        }

        function append(digit) {
            if (current().value.length >= MAX_LEN) {
                return;
            }
            current().value = current().value + digit;
            render();
            if (current().value.length === MAX_LEN) {
                if (active < inputs.length - 1) {
                    active = active + 1;
                    syncPrompt();
                    render();
                } else {
                    form.submit();
                }
            }
        }

        function backspace() {
            if (current().value.length === 0 && active > 0) {
                // Leeg vakje + niet de eerste stap: terug naar de vorige stap.
                active = active - 1;
                syncPrompt();
                render();
                return;
            }
            current().value = current().value.slice(0, -1);
            render();
        }

        for (var k = 0; k < keys.length; k++) {
            (function (btn) {
                btn.addEventListener('click', function () {
                    append(btn.getAttribute('data-key'));
                });
            })(keys[k]);
        }
        if (erase) {
            erase.addEventListener('click', backspace);
        }

        // Fysiek toetsenbord (tablet met keyboard / desktop / render-check).
        document.addEventListener('keydown', function (e) {
            if (e.key && e.key.length === 1 && e.key >= '0' && e.key <= '9') {
                append(e.key);
            } else if (e.key === 'Backspace') {
                e.preventDefault();
                backspace();
            }
        });

        syncPrompt();
        render();
    }

    function boot() {
        var form = document.querySelector('[data-pinpad]');
        if (form) {
            init(form);
        }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot);
    } else {
        boot();
    }
})();
