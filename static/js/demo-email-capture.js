/**
 * Demo Email Capture – modal component for backoffice status-change triggers.
 *
 * Opens via CustomEvent `demo-email-capture` with detail: { template, contextText }.
 * POSTs to /api/demo/send-email/ and shows success state with auto-close.
 */
(function injectDemoCaptureStyles() {
  if (document.getElementById('demo-capture-styles')) return;
  const style = document.createElement('style');
  style.id = 'demo-capture-styles';
  style.textContent = `
    .demo-capture-overlay {
      position: fixed; inset: 0;
      background: rgba(0, 0, 0, 0.4); z-index: 10000;
      display: flex; align-items: center; justify-content: center;
      padding: 20px; animation: demo-fade-in 0.2s ease;
    }
    @keyframes demo-fade-in { from { opacity: 0; } to { opacity: 1; } }
    @keyframes demo-slide-up {
      from { opacity: 0; transform: translateY(12px); }
      to   { opacity: 1; transform: translateY(0); }
    }
    .demo-capture-card {
      background: var(--color-background-light);
      border-radius: var(--radius-lg, 12px); padding: 32px;
      max-width: 420px; width: 100%; position: relative;
      animation: demo-slide-up 0.25s ease;
      box-shadow: 0 20px 60px rgba(0, 0, 0, 0.15);
    }
    .demo-capture-close {
      position: absolute; top: 16px; right: 16px;
      background: none; border: none; font-size: 1.3rem; cursor: pointer;
      color: var(--color-text-light); width: 32px; height: 32px;
      display: flex; align-items: center; justify-content: center;
      border-radius: 6px; transition: background 0.15s;
    }
    .demo-capture-close:hover {
      background: var(--color-border-light); color: var(--color-text);
    }
    .demo-capture-badge {
      display: inline-flex; align-items: center; gap: 5px;
      font-size: 0.7rem; font-weight: 700; text-transform: uppercase;
      letter-spacing: 0.06em; color: var(--color-accent);
      background: var(--color-accent-light, rgba(180, 83, 9, 0.08));
      padding: 4px 10px; border-radius: 100px; margin-bottom: 16px;
    }
    .demo-capture-title {
      font-family: var(--font-heading, serif);
      font-size: 1.25rem; margin-bottom: 8px;
    }
    .demo-capture-text {
      font-size: 0.9rem; color: var(--color-text-light);
      line-height: 1.6; margin-bottom: 24px;
    }
    .demo-capture-form {
      display: flex; flex-direction: column; gap: 12px;
    }
    .demo-capture-field label {
      display: block; font-size: 0.8rem; font-weight: 600;
      color: var(--color-text-light); margin-bottom: 4px;
      letter-spacing: 0.02em;
    }
    .demo-capture-field input {
      width: 100%; padding: 10px 14px;
      border: 1.5px solid var(--color-border);
      border-radius: var(--radius, 8px);
      font-family: var(--font-body, sans-serif); font-size: 0.95rem;
      color: var(--color-text); background: var(--color-background-light);
      transition: border-color 0.15s; outline: none;
    }
    .demo-capture-field input:focus {
      border-color: var(--color-accent);
    }
    .demo-capture-field input::placeholder { color: #C4B5A4; }
    .demo-capture-submit {
      width: 100%; padding: 12px;
      background: var(--color-accent); color: var(--color-text-button, #fff);
      border: none; border-radius: var(--radius, 8px);
      font-family: var(--font-ui, sans-serif);
      font-size: 0.95rem; font-weight: 600;
      cursor: pointer; transition: background 0.15s; margin-top: 4px;
    }
    .demo-capture-submit:hover:not(:disabled) {
      background: var(--color-accent-hover, var(--color-accent));
    }
    .demo-capture-submit:disabled { opacity: 0.6; cursor: wait; }
    .demo-capture-hint {
      font-size: 0.78rem; color: var(--color-text-light);
      text-align: center; margin-top: 4px;
    }
    .demo-capture-error {
      font-size: 0.85rem; color: #B91C1C; background: #FEE2E2;
      padding: 8px 12px; border-radius: 6px;
    }
    .demo-capture-success { text-align: center; padding: 16px 0 8px; }
    .demo-capture-success-icon {
      width: 48px; height: 48px;
      background: var(--color-success-bg, #DCFCE7);
      color: var(--color-success, #15803D);
      border-radius: 50%; display: flex; align-items: center;
      justify-content: center; font-size: 1.4rem;
      margin: 0 auto 12px; animation: demo-slide-up 0.3s ease;
    }
    .demo-capture-success h3 {
      font-family: var(--font-heading, serif);
      font-size: 1.15rem; margin-bottom: 6px;
    }
    .demo-capture-success p {
      font-size: 0.9rem; color: var(--color-text-light);
    }
    @media (max-width: 480px) {
      .demo-capture-card { padding: 24px; margin: 0 8px; }
    }
  `;
  document.head.appendChild(style);
})();

document.addEventListener('alpine:init', () => {
  Alpine.data('demoEmailCapture', () => ({
    open: false,
    email: '',
    sending: false,
    sent: false,
    error: '',
    template: '',
    contextText: '',

    init() {
      window.addEventListener('demo-email-capture', (e) => {
        this.template = e.detail.template || '';
        this.contextText = e.detail.contextText || '';
        this.sent = false;
        this.error = '';
        this.open = true;
        this.$nextTick(() => {
          if (!this.email && this.$refs.emailInput) {
            this.$refs.emailInput.focus();
          }
        });
      });
      window.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && this.open) this.close();
      });
    },

    async submit() {
      if (!this.email) return;
      this.sending = true;
      this.error = '';
      try {
        const csrfToken = document.querySelector('[name=csrfmiddlewaretoken]')?.value
          || document.cookie.match(/csrftoken=([^;]+)/)?.[1] || '';
        const res = await fetch('/api/demo/send-email/', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': csrfToken,
          },
          body: JSON.stringify({ email: this.email, template: this.template }),
        });
        if (!res.ok) {
          const data = await res.json().catch(() => ({}));
          throw new Error(data.error || 'Er ging iets mis.');
        }
        this.sent = true;
        setTimeout(() => this.close(), 3000);
      } catch (e) {
        this.error = e.message || 'Er ging iets mis.';
      } finally {
        this.sending = false;
      }
    },

    close() { this.open = false; },
  }));
});
