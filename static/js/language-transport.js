/** Eén expliciet bevestigde voorkeurwrite; geen automatische retry of navigatie. */
export async function saveLanguagePreference(language, next, csrfToken) {
    if (!csrfToken) throw new Error('missing_csrf');
    const body = new URLSearchParams({language: language, next: next});
    const response = await fetch('/taal/', {
        method: 'POST', credentials: 'same-origin', redirect: 'error',
        headers: {'Accept': 'application/json', 'X-CSRFToken': csrfToken},
        body: body,
    });
    if (response.status !== 200 || (response.headers.get('Content-Type') || '').split(';')[0].trim().toLowerCase() !== 'application/json') {
        throw new Error('language_save_failed');
    }
    const result = await response.json();
    if (!result || result.language !== language || typeof result.next !== 'string' ||
        new URL(result.next, window.location.href).origin !== window.location.origin) {
        throw new Error('invalid_language_confirmation');
    }
    return result;
}
