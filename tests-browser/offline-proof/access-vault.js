// Begrensde C10/C11-koppeling, geen productieauth of volledige C09-domeinopslag.
(() => {
  class RuntimeAccessError extends Error {
    constructor() { super('Lokale inhoud is vergrendeld'); this.name = 'RuntimeAccessError'; }
  }
  const require = value => { if (!value) throw new RuntimeAccessError(); };
  function clock(wall, mono) {
    let lastWall = -1, lastMono = -1, anchorWall, anchorMono, failed = false;
    return () => {
      try {
        require(!failed); const w = wall(), m = mono();
        require(Number.isSafeInteger(w) && w >= 0 && Number.isFinite(m) && m >= 0 && w >= lastWall && m >= lastMono);
        if (anchorWall === undefined || w > anchorWall + Math.floor(m - anchorMono)) { anchorWall = w; anchorMono = m; }
        lastWall = w; lastMono = m; const now = anchorWall + Math.floor(m - anchorMono);
        require(Number.isSafeInteger(now)); return now;
      } catch { failed = true; throw new RuntimeAccessError(); }
    };
  }
  class Runtime {
    #clear; #loans = new Map(); #trust; #state; #store; #lifecycle; #clock; #report; #channel; #timer; #grant; #epoch = 0; #blocked = false; #renewed = false; #closed = false; #resume;
    constructor(trust, options) {
      require(typeof options.clear === 'function' && typeof options.report === 'function');
      this.#trust = structuredClone(trust); this.#clock = clock(options.wall || (() => Date.now()), options.mono || (() => performance.now()));
      this.#clear = options.clear; this.#report = options.report; this.#lifecycle = VaultLifecycle.create(options.clear);
      this.#resume = () => { if (this.#grant) { this.#epoch++; clearTimeout(this.#timer); this.#wipeLoans(); this.#clear(); this.refresh().catch(() => {}); } };
      for (const name of ['pageshow', 'focus']) addEventListener(name, this.#resume);
      document.addEventListener('visibilitychange', this.#resume);
      if (options.broadcast !== false) {
        this.#channel = new BroadcastChannel('offline-access-runtime-proof-v1'); this.#channel.onmessage = () => this.lock();
      }
    }
    #wipeLoans() { for (const bytes of this.#loans.values()) if (bytes.byteLength) bytes.fill(0); this.#loans.clear(); }
    lock() { this.#wipeLoans(); this.#epoch++; clearTimeout(this.#timer); this.#timer = null; this.#grant = null; this.#lifecycle.lock(); }
    #token(epoch, authorizing = false) { require(!this.#closed && this.#epoch === epoch && (authorizing || !this.#blocked)); }
    #same(first, second) { require(first.revision === second.revision && first.epoch === second.epoch); }
    #fresh(grant) { require(this.#clock() < grant.status.expiresAt); }
    #schedule() {
      clearTimeout(this.#timer); const left = this.#grant.status.expiresAt - this.#clock();
      this.#timer = setTimeout(this.#resume, Math.max(1, Math.min(left, 2147483647)));
    }
    async #failed(epoch) {
      if (this.#epoch === epoch) {
        this.lock(); // Niets leesbaars tijdens het alsnog duurzaam waarnemen van de actuele tijd.
        try { await this.#state?.check(false); } catch { /* Afwijzing of opslagfout houdt de runtime gesloten. */ }
      }
      throw new RuntimeAccessError();
    }
    async select(suppliedScope) {
      this.lock(); this.#renewed = false; const epoch = this.#epoch; let state, store;
      try {
        require(!this.#closed); this.#state?.close(); this.#store?.close(); this.#state = null; this.#store = null;
        const scope = structuredClone(suppliedScope), { scope_version, ...selected } = scope; this.#lifecycle.select(selected);
        state = await AccessState.open(this.#trust, scope, this.#clock); this.#token(epoch, true);
        store = await VaultStore.open(selected); this.#token(epoch, true); this.#state = state; this.#store = store;
      } catch { state?.close(); store?.close(); throw new RuntimeAccessError(); }
    }
    async authorization() { try { return await this.#state.authorization(); } catch { throw new RuntimeAccessError(); } }
    async requestAuthorization() {
      this.lock(); this.#renewed = false; const epoch = this.#epoch;
      try { const context = await this.#state.requestAuthorization(); this.#token(epoch, true); this.#renewed = true; return context; }
      catch { throw new RuntimeAccessError(); }
    }
    async authorize(envelope) {
      this.lock(); const epoch = this.#epoch;
      try { require(!this.#blocked || this.#renewed); await this.#state.authorize(envelope); this.#token(epoch, true); this.#blocked = false; this.#renewed = false; }
      catch { throw new RuntimeAccessError(); }
    }
    async unlock(suppliedCredential) {
      this.lock(); const epoch = this.#epoch;
      try {
        this.#token(epoch); const credential = structuredClone(suppliedCredential), before = await this.#state.check(false); this.#token(epoch);
        const stored = await this.#store.readEncrypted(); this.#token(epoch); require(stored);
        await this.#lifecycle.unlock(stored.archive, credential); this.#token(epoch);
        const after = await this.#state.check(true); this.#token(epoch); this.#same(before, after); this.#fresh(after);
        this.#grant = after; this.#schedule(); return after.status;
      } catch { return this.#failed(epoch); }
    }
    async refresh() {
      const epoch = this.#epoch;
      try {
        this.#token(epoch); require(this.#grant); const before = this.#grant, after = await this.#state.check(true);
        this.#token(epoch); this.#same(before, after); this.#fresh(after); this.#grant = after; this.#schedule(); return after.status;
      } catch { return this.#failed(epoch); }
    }
    async read(id, index = 0) {
      const epoch = this.#epoch;
      try {
        await this.refresh(); this.#token(epoch); this.#fresh(this.#grant);
        const source = this.#lifecycle.read(id, index), key = JSON.stringify([id, index]); let loan = this.#loans.get(key);
        if (!loan || !loan.byteLength || loan.length !== source.length || !loan.every((value, i) => value === source[i])) {
          if (loan?.byteLength) loan.fill(0); loan = source.slice(); this.#loans.set(key, loan);
        }
        return loan;
      }
      catch { return this.#failed(epoch); }
    }
    async logout() {
      this.#blocked = true; this.#renewed = false; this.lock(); this.#channel?.postMessage('lock');
      try { await this.#state.logout(); }
      catch { this.#report('Uitloggen kon niet worden opgeslagen. De kluis blijft gesloten.'); throw new RuntimeAccessError(); }
    }
    close() {
      this.#closed = true; this.lock(); this.#channel?.close(); this.#state?.close(); this.#store?.close();
      for (const name of ['pageshow', 'focus']) removeEventListener(name, this.#resume);
      document.removeEventListener('visibilitychange', this.#resume);
    }
  }
  async function open(trust, scope, options) {
    const runtime = new Runtime(trust, options);
    try { await runtime.select(scope); return runtime; } catch { runtime.close(); throw new RuntimeAccessError(); }
  }
  globalThis.AccessVault = Object.freeze({ open, RuntimeAccessError });
})();
