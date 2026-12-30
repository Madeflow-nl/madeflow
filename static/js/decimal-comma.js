/**
 * Decimal comma interceptor
 * Converts comma input to dot in all number inputs.
 * Uses event delegation — works on dynamically added inputs too.
 */
(function () {
    'use strict';
    document.addEventListener('keydown', function (e) {
        if (e.key !== ',') return;
        if (!e.target.matches('input[type="number"]')) return;
        e.preventDefault();
        document.execCommand('insertText', false, '.');
    }, true);
})();
