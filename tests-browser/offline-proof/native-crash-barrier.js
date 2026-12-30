// Alleen native kalibratie in de eigen proefdatabase; dit stopt geen browserproces.
(() => {
  function arm(request, nonce) {
    if (!(request instanceof IDBRequest) || request.readyState !== 'pending' || !(request.source instanceof IDBObjectStore)
      || !request.transaction || request.transaction.mode !== 'readwrite' || request.transaction.db.name !== 'offline-crash-calibration-v1'
      || !['first', 'second'].includes(request.source.name) || typeof nonce !== 'string' || nonce.length > 80
      || /^[a-z0-9-]+$/.exec(nonce)?.[0] !== nonce) throw new Error('Ongeldige native kalibratiebarrière');
    const tx = request.transaction;
    return new Promise(resolve => {
      let writeSuccess = false, activeRequest = false, probeError = null, abortError = null, completes = 0, aborts = 0, heldMs = null, returnedAt = null;
      const finish = outcome => resolve({ outcome, writeSuccess, activeRequest, probeError, abortError, completes, aborts, heldMs, returnedAt });
      tx.addEventListener('complete', () => { completes++; finish('complete'); }, { once: true });
      tx.addEventListener('abort', () => { aborts++; finish('abort'); }, { once: true });
      request.addEventListener('success', () => {
        writeSuccess = true;
        try {
          const started = performance.now();
          alert(nonce); // Node ontvangt de publieke dialoog en beslist wanneer de callback verder mag.
          heldMs = performance.now() - started; returnedAt = Date.now();
          request.source.get('barrier-probe'); // Geen await: actief verzoek binnen dezelfde echte successcallback.
          activeRequest = true;
        } catch (error) { probeError = error.name; }
        try { tx.abort(); } catch (error) { abortError = error.name; }
      }, { once: true });
    });
  }
  globalThis.NativeCrashBarrier = Object.freeze({ arm });
})();
