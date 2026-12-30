/**
 * Reusable empty-state weetje helper.
 *
 * Fetches /static/data/weetjes.json once, caches the result, and exposes
 * a sequential rotation via localStorage key `last_weetje_index`.
 *
 * Usage (inside an Alpine component's init):
 *   var self = this;
 *   loadWeetje().then(function (w) { self.weetje = w; });
 *
 * Returns a weetje object ({ emoji, text, source_url, source_label }) or null.
 */
(function () {
    var cache = null;

    function fetchFacts() {
        if (cache) return cache;
        cache = fetch('/static/data/weetjes.json')
            .then(function (r) { return r.json(); })
            .catch(function () { return null; });
        return cache;
    }

    /**
     * Load the next weetje in rotation.
     * @returns {Promise<Object|null>} weetje object or null on failure / empty list.
     */
    window.loadWeetje = function loadWeetje() {
        return fetchFacts().then(function (facts) {
            if (!facts || !facts.length) return null;
            var key = 'last_weetje_index';
            var last = parseInt(localStorage.getItem(key) || '-1', 10);
            var next = (last + 1) % facts.length;
            localStorage.setItem(key, String(next));
            return facts[next];
        });
    };
})();
