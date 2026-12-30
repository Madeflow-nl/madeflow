// Uitsluitend synthetische opslagproef, geen productstatus of opslagduurbelofte.
(() => {
  // Extra begroting voor eerste inrichting, voordat usage al een van deze bases bevat.
  function initialBudget(parts, estimate) {
    const names = ['base', 'pending', 'crypto', 'export', 'update'];
    if (!parts || names.some(name => !Number.isSafeInteger(parts[name]) || parts[name] < 0)) {
      throw new Error('Ongeldige opslagbegroting');
    }
    const required = 2 * parts.base + parts.pending + parts.crypto + parts.export + parts.update;
    if (!Number.isSafeInteger(required)) throw new Error('Ongeldige opslagbegroting');
    if (!Number.isFinite(estimate?.quota) || !Number.isFinite(estimate?.usage)
      || estimate.quota < 0 || estimate.usage < 0) throw new Error('Opslagruimte onbekend');
    const available = Math.max(0, estimate.quota - estimate.usage);
    return { required, available, sufficient: available >= required };
  }

  async function inspect() {
    if (!navigator.storage?.estimate || !navigator.storage.persisted || !navigator.storage.persist) {
      throw new Error('Opslagmeting wordt niet ondersteund');
    }
    const estimate = await navigator.storage.estimate();
    const persistedBefore = await navigator.storage.persisted();
    const granted = await navigator.storage.persist();
    const persistedAfter = await navigator.storage.persisted();
    return { estimate, persistedBefore, granted, persistedAfter };
  }

  async function mount(store, { objectId, generation, operationId }) {
    const current = await store.read(objectId);
    if (!current || current.generation !== generation) throw new Error('Geen passende basis');
    let revision = current.localRevision;
    const form = document.createElement('form'), label = document.createElement('label');
    const input = document.createElement('textarea'), button = document.createElement('button');
    const status = document.createElement('p');
    input.id = 'capacity-input';
    input.value = current.value.note;
    label.htmlFor = input.id;
    label.textContent = 'Proefnotitie';
    button.type = 'submit';
    button.textContent = 'Notitie lokaal bewaren';
    status.id = 'capacity-status';
    status.setAttribute('aria-live', 'polite');
    input.addEventListener('input', () => {
      if (!button.disabled && !status.dataset.error) status.textContent = 'Nog niet lokaal bewaard.';
    });
    form.append(label, input, button, status);
    document.querySelector('#workspace').append(form);
    form.addEventListener('submit', async event => {
      event.preventDefault();
      if (button.disabled) return;
      button.disabled = true;
      const note = input.value;
      status.textContent = 'Bezig met lokaal bewaren.';
      delete status.dataset.error;
      try {
        await store.edit(objectId, generation, revision, operationId, { note });
        revision++;
        operationId = crypto.randomUUID();
        status.textContent = input.value === note ? 'Lokaal bewaard.' : 'De vorige invoer is bewaard. Bewaar ook je nieuwe invoer.';
      } catch (error) {
        status.dataset.error = error.name;
        status.textContent = error.name === 'QuotaExceededError'
          ? 'Opslaan lukt niet: opslag vol. Je invoer blijft staan.' : 'Opslaan is mislukt. Je invoer blijft staan.';
      } finally { button.disabled = false; }
    });
  }
  globalThis.CapacityProof = { initialBudget, inspect, mount };
})();
