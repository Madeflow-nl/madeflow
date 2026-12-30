// Alleen de grote synthetische proef; alle documentbytes komen uit afzonderlijke Node-fixtures.
(() => {
  const selection = base => ({ ...base, collection: '00000000-0000-4000-8000-000000000961' });
  async function build(base, header, credential) {
    const selected = selection(base), store = await PagesFixture.open(selected), start = performance.now(); let lastInput;
    try {
      const documents = await globalThis.documentPlan(selected.scope.tenant, selected.generation);
      const plan = await DocumentFrames.plan(selected, documents);
      const read = async (d, i) => {
        lastInput?.fill(0);
        const encoded = await globalThis.documentPart(selected.scope.tenant, selected.generation, d.id, i);
        lastInput = Uint8Array.from(atob(encoded), c => c.charCodeAt(0)); return lastInput;
      };
      const summary = await VaultPagesWriter.write({ source: store.source, append: store.append }, selected, header, credential, plan.inventory, DocumentFrames.records(plan, read));
      const result = { selected, summary, manifest: plan.manifest, inventory: await store.source.count(), usage: await navigator.storage.estimate(), elapsedMs: performance.now() - start };
      console.info('ENCRYPTED M DOCUMENT BUILD ' + JSON.stringify(result)); return result;
    } finally { lastInput?.fill(0); store.close(); }
  }
  async function restore(base, credential) {
    const selected = selection(base), store = await PagesFixture.open(selected), start = performance.now(); let session, lastPlain;
    try {
      const summary = await VaultPages.verify(store.source, selected, credential), root = await store.source.get('root', 0, summary.revision);
      session = await VaultCrypto.unwrap(root.header, selected.scope, credential);
      let serializedBytes = new TextEncoder().encode(JSON.stringify(root)).length, count = 0, bytes = 0;
      for (let i = 0; i < Math.ceil(summary.recordCount / 256); i++) serializedBytes += new TextEncoder().encode(JSON.stringify(await store.source.get('leaf', i, summary.revision))).length;
      const manifest = await DocumentFrames.inspect(selected, { recordCount: summary.recordCount, byteCount: summary.byteCount }, async i => {
        const row = await store.source.get('record', i, summary.revision);
        serializedBytes += new TextEncoder().encode(JSON.stringify(row)).length;
        lastPlain?.fill(0); lastPlain = await session.decrypt(row.envelope, { kind: 'blob', id: 'pages-' + selected.collection + '-record-' + i,
          revision: selected.generation, index: 0, total: 1, binding: null }); return lastPlain;
      }, async (d, plain) => {
        const blob = new Blob([plain], { type: d.mime });
        // Eerste en laatste bestand ook echt decoderen; alle bestanden onafhankelijk bytevergelijken.
        if (count === 0 || count === 1023) {
          const bitmap = await createImageBitmap(blob);
          if (bitmap.width !== 1 || bitmap.height !== 1) throw new Error('Onjuist documentbeeld'); bitmap.close();
        }
        const encoded = await new Promise((resolve, reject) => { const reader = new FileReader(); reader.onload = () => resolve(reader.result.split(',')[1]); reader.onerror = reject; reader.readAsDataURL(blob); });
        await globalThis.compareDocument(selected.scope.tenant, selected.generation, count, d, encoded);
        count++; bytes += plain.length;
      });
      const inventory = await store.source.count();
      if (inventory.revision !== summary.revision || inventory.count !== summary.recordCount + Math.ceil(summary.recordCount / 256) + 1) throw new Error('Documentcollectie gewijzigd');
      const result = { selected, summary, manifest, inventory, count, bytes, serializedBytes, elapsedMs: performance.now() - start };
      console.info('ENCRYPTED M DOCUMENT COLD ' + JSON.stringify(result)); return result;
    } finally { lastPlain?.fill(0); session?.lock(); store.close(); }
  }
  globalThis.EncryptedDocuments = Object.freeze({ build, restore });
})();
