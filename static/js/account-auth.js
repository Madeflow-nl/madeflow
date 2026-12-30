/**
 * Alpine.js components for account auth pages.
 */
document.addEventListener('alpine:init', () => {
    Alpine.data('accountLogin', () => ({
        loading: false,

        submitLogin(event) {
            this.loading = true;
            // Allow the native form submit to proceed
            event.target.submit();
        }
    }));

    Alpine.data('accountPasswordReset', () => ({
        loading: false
    }));

    Alpine.data('accountPasswordSet', () => ({
        loading: false,
        password1: '',
        password2: ''
    }));
});
