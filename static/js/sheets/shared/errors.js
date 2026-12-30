/**
 * Shared error handling and user feedback for sheets.
 *
 * Provides a typed error class and thin wrappers around the global
 * showToast / showConfirm helpers that already exist in the page.
 *
 * Safari 14+ compatible.
 */

/**
 * Structured error for sheet operations.
 * Carries a user-facing message and an optional field name for inline feedback.
 *
 * @param {string} message - User-visible message.
 * @param {string} [field] - Optional field name for inline validation.
 */
function SheetError(message, field) {
    this.name = 'SheetError';
    this.message = message;
    this.field = field || null;
}
SheetError.prototype = Object.create(Error.prototype);
SheetError.prototype.constructor = SheetError;

/** @type {number} Toast duration for success/error messages (ms). */
var TOAST_DEFAULT_MS = 3000;

/** @type {number} Toast duration for info messages (ms). */
var TOAST_INFO_MS = 5000;

/**
 * Show a toast notification to the user.
 *
 * Delegates to the global showToast if available, otherwise falls back
 * to console output so sheets never crash on a missing UI helper.
 *
 * @param {'success'|'error'|'info'} type
 * @param {string} message
 * @param {number} [durationMs] - Override auto-dismiss duration.
 */
function toast(type, message, durationMs) {
    if (typeof window.showToast === 'function') {
        window.showToast(type, message, durationMs);
        return;
    }
    // Fallback: log so the message is not silently swallowed.
    var method = type === 'error' ? 'error' : 'info';
    console[method]('[sheet] ' + type + ': ' + message);
}

/**
 * Show a confirmation dialog.
 *
 * Delegates to the global showConfirm if available.
 *
 * @param {Object} opts
 * @param {string} opts.title
 * @param {string} opts.desc
 * @param {string} [opts.confirmText='Bevestigen']
 * @param {boolean} [opts.danger=false]
 * @param {Function} opts.onConfirm
 */
function confirm(opts) {
    if (typeof window.showConfirm === 'function') {
        window.showConfirm(opts);
        return;
    }
    // Fallback: native confirm.
    if (window.confirm(opts.desc || opts.title)) {
        opts.onConfirm();
    }
}

export { SheetError, toast, confirm, TOAST_DEFAULT_MS, TOAST_INFO_MS };
