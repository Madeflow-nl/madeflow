/**
 * Shared fetch infrastructure for recipe/ingredient sheets.
 *
 * Centralises CSRF token retrieval, timeout handling, and JSON API calls
 * so individual sheet modules never build raw fetch() calls.
 *
 * Safari 14+ compatible.
 */

/** Default fetch timeout in milliseconds. */
const DEFAULT_TIMEOUT_MS = 15000;

/**
 * Read the Django CSRF token from the page.
 * Checks the hidden form input first, falls back to the csrftoken cookie.
 *
 * @returns {string} CSRF token or empty string if not found.
 */
function getCsrfToken() {
    var el = document.querySelector('[name=csrfmiddlewaretoken]');
    if (el) return el.value;
    var match = document.cookie.match(/csrftoken=([^;]+)/);
    return match ? match[1] : '';
}

/**
 * Fetch with an AbortController timeout.
 *
 * @param {string} url
 * @param {RequestInit} [options={}]
 * @param {number} [timeoutMs=DEFAULT_TIMEOUT_MS]
 * @returns {Promise<Response>}
 */
function fetchWithTimeout(url, options, timeoutMs) {
    var ms = timeoutMs || DEFAULT_TIMEOUT_MS;
    var controller = new AbortController();
    var timeoutId = setTimeout(function () { controller.abort(); }, ms);
    var merged = Object.assign({}, options || {}, { signal: controller.signal });
    return fetch(url, merged).finally(function () { clearTimeout(timeoutId); });
}

/**
 * GET a JSON endpoint. Returns parsed JSON on success, null on failure.
 *
 * @param {string} url
 * @param {number} [timeoutMs]
 * @returns {Promise<any|null>}
 */
async function apiGet(url, timeoutMs) {
    var resp = await fetchWithTimeout(url, {
        headers: { 'X-CSRFToken': getCsrfToken() },
    }, timeoutMs);
    if (!resp.ok) return null;
    return resp.json();
}

/**
 * POST JSON to an endpoint. Returns { ok, status, data } always.
 *
 * @param {string} url
 * @param {any} body - Will be JSON.stringify'd.
 * @param {number} [timeoutMs]
 * @returns {Promise<{ok: boolean, status: number, data: any}>}
 */
async function apiPost(url, body, timeoutMs) {
    var resp = await fetchWithTimeout(url, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': getCsrfToken(),
        },
        body: JSON.stringify(body),
    }, timeoutMs);
    var data = null;
    try { data = await resp.json(); } catch (_) { /* empty response */ }
    return { ok: resp.ok, status: resp.status, data: data };
}

/**
 * Check whether an error is a fetch timeout (AbortError).
 *
 * @param {Error} err
 * @returns {boolean}
 */
function isTimeoutError(err) {
    return err && err.name === 'AbortError';
}

export { getCsrfToken, fetchWithTimeout, apiGet, apiPost, isTimeoutError, DEFAULT_TIMEOUT_MS };
