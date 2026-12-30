/** Gedeelde taalstatus; integraties leveren hun bestaande invoerstatus en opslagpad. */
const LANGUAGES = ['nl', 'en', 'de', 'fr'];

/** Onbekende of verdwenen formulierstate is nooit toestemming om te navigeren. */
export function createStateGuard(readState) {
    return function () {
        try {
            const state = readState();
            return !state || state.dirty !== false || state.busy !== false;
        } catch (error) {
            return true;
        }
    };
}

/** Voor gewone forms zonder eigen dirty-state. Geen opslag buiten dit tabblad. */
export function createFormGuard(form) {
    const files = new WeakMap();
    let fileId = 0;
    function snapshot() {
        const values = [];
        new FormData(form).forEach(function (value, key) {
            values.push([key, typeof value === 'string' ? value : [value.name, value.size, value.lastModified]]);
        });
        Array.from(form.elements).forEach(function (field) {
            if (field.type !== 'file') return;
            Array.from(field.files).forEach(function (file) {
                if (!files.has(file)) files.set(file, ++fileId);
                values.push([field.name, files.get(file)]);
            });
        });
        return JSON.stringify(values);
    }
    let saved = snapshot();
    return {
        isBlocked: function () { return !form.isConnected || snapshot() !== saved; },
        // Alleen aanroepen ná bevestigd opslagsucces, nooit op submit of blur.
        markSaved: function () { saved = snapshot(); },
    };
}

/** Save bevestigt {language}; HTTP, DOM en schermnavigatie blijven bij de caller. */
export function createLanguagePreference(options) {
    if (!LANGUAGES.includes(options.language) || typeof options.isBlocked !== 'function' || typeof options.save !== 'function') {
        throw new TypeError('invalid_language_adapter');
    }
    let language = options.language;
    let storedLanguage = language;
    let busy = false;
    let disposed = false;
    const emit = function (state) {
        if (!disposed && options.onState) options.onState(state, language);
        return state;
    };
    const blocked = createStateGuard(function () {
        return {dirty: options.isBlocked(), busy: false};
    });
    return {
        get language() { return language; },
        dispose: function () { disposed = true; },
        choose: async function (next) {
            if (disposed) return 'disposed';
            if (busy) return 'saving';
            if (!LANGUAGES.includes(next)) return emit('error');
            if (next === language && storedLanguage === language) return emit('idle');
            if (blocked()) return emit('blocked');
            busy = true;
            try {
                emit('saving');
                storedLanguage = null; // Een verbroken verbinding bewijst geen rollback.
                const result = await options.save(next);
                if (disposed) return 'disposed';
                if (!result || result.language !== next) return emit('error');
                storedLanguage = next;
                // Tijdens een trage request kan iemand alweer zijn gaan typen.
                if (blocked()) return emit('blocked');
                language = next;
                return emit('saved');
            } catch (error) {
                return disposed ? 'disposed' : emit('error');
            } finally {
                busy = false;
            }
        },
    };
}
