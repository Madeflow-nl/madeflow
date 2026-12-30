// Bestelling versturen met een herkansing voor de botcontrole (Cloudflare Turnstile).
//
// Waarom: op 5 okt 2026 drukte een klant op bestellen voordat de controle een token
// had (of het token werd afgewezen). De server weigerde met 403, de klant dacht dat
// het gelukt was. Nu wacht de checkout eerst kort op een token, en bij een weigering
// (code "turnstile_failed", zie api/turnstile.py) haalt hij een vers token op en
// probeert het een keer stil opnieuw. Pas als dat ook faalt ziet de klant de melding.
//
// Webshop-baseline is Safari 14: geen optional chaining of andere nieuwe syntax.
// Laden vóór checkout.js; zie templates/webshop/checkout.html.
window.TurnstileRetry = {
    FAILED_CODE: 'turnstile_failed',
    WAIT_MS: 8000,

    _input: function () {
        return document.querySelector('input[name="turnstile_token"]');
    },

    token: function () {
        var input = this._input();
        return input ? input.value || '' : '';
    },

    // Zonder widget (geen site-key, bijv. lokaal) valt er niets te wachten.
    _hasWidget: function () {
        return !!document.querySelector('.cf-turnstile');
    },

    waitForToken: function () {
        var self = this;
        if (!self._hasWidget() || self.token()) return Promise.resolve(self.token());
        return new Promise(function (resolve) {
            var started = Date.now();
            var timer = setInterval(function () {
                if (self.token() || Date.now() - started > self.WAIT_MS) {
                    clearInterval(timer);
                    resolve(self.token());
                }
            }, 200);
        });
    },

    _refresh: function () {
        var input = this._input();
        if (input) input.value = '';
        var widget = document.querySelector('.cf-turnstile');
        if (widget && window.turnstile && typeof window.turnstile.reset === 'function') {
            window.turnstile.reset(widget);
        }
        return this.waitForToken();
    },

    _isFailure: function (response) {
        if (response.status !== 403) return Promise.resolve(false);
        var self = this;
        return response.clone().json().then(function (data) {
            return !!data && data.code === self.FAILED_CODE;
        }, function () { return false; });
    },

    // POST de payload als JSON. Het token zet deze helper zelf, zodat een herkansing
    // het verse token meestuurt. Geeft de laatste Response terug.
    postJson: function (url, payload) {
        var self = this;
        var send = function (token) {
            payload.turnstile_token = token;
            var csrf = document.querySelector('input[name="csrfmiddlewaretoken"]');
            return fetch(url, {
                method: 'POST',
                credentials: 'same-origin',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': csrf ? csrf.value : ''
                },
                body: JSON.stringify(payload)
            });
        };
        return self.waitForToken().then(send).then(function (response) {
            return self._isFailure(response).then(function (failed) {
                if (!failed) return response;
                return self._refresh().then(send);
            });
        });
    }
};
