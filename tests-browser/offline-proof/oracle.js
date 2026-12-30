// Settingsvrije Pythonreferentie, uitsluitend expliciete bronbytes in een eigen lokale container.
const { readFileSync, realpathSync, statSync } = require('node:fs');
const { resolve, sep } = require('node:path');
const { createHash, randomUUID } = require('node:crypto');
const { execFileSync } = require('node:child_process');
const ROOT = realpathSync(resolve(__dirname, '../..'));
const PYTHON = 'python:3.12-slim@sha256:aa943ce411423c7582288f18707ff66eddcbaeb510502d747a72aeb34f30d159';
const DISCOUNT_SOURCE = Object.freeze({ name: 'proof_pricing_discount', path: 'pricing/services.py',
  sha256: 'a72c2223870ecc9263f3b9b4ad57277361b5b6c89a9affc75f8e3d93f12a9866', selection: 'account-discount-v1' });
const manifestItem = ({ name, path, sha256, selection }) => ({ name, path, sha256, ...(selection ? { selection } : {}) });
const LOADER = String.raw`
import ast
import base64
import hashlib
import json
import platform
import sys
import types
from decimal import ROUND_HALF_EVEN, localcontext

payload = json.load(sys.stdin)
if platform.python_version() != "3.12.16":
    raise RuntimeError("Onverwachte Pythonversie")
for item in payload["sources"]:
    content = base64.b64decode(item["body"], validate=True)
    if hashlib.sha256(content).hexdigest() != item["sha256"]:
        raise RuntimeError("Bronhash wijkt af: " + item["path"])
    item["content"] = content

def package(name):
    if name in sys.modules:
        if not hasattr(sys.modules[name], "__path__"):
            raise RuntimeError("Packageconflict: " + name)
        return
    parent, _, leaf = name.rpartition(".")
    if parent:
        package(parent)
    module = types.ModuleType(name)
    module.__package__ = name
    module.__path__ = []
    sys.modules[name] = module
    if parent:
        setattr(sys.modules[parent], leaf, module)

def selected_code(item, filename):
    if "selection" not in item:
        return compile(item["content"], filename, "exec")
    profile = ("proof_pricing_discount", "pricing/services.py",
               "a72c2223870ecc9263f3b9b4ad57277361b5b6c89a9affc75f8e3d93f12a9866",
               "account-discount-v1")
    if tuple(item[key] for key in ("name", "path", "sha256", "selection")) != profile:
        raise RuntimeError("Onbekende oraclebronselectie")
    tree = ast.parse(item["content"], filename=filename)
    nodes = [node for node in tree.body if
             isinstance(node, ast.ImportFrom) and node.module in ("__future__", "decimal") or
             isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "TWO_PLACES" for target in node.targets) or
             isinstance(node, ast.FunctionDef) and node.name == "apply_account_discount"]
    expected = ["from __future__ import annotations", "from decimal import Decimal",
                'TWO_PLACES = Decimal("0.01")']
    if len(nodes) != 4 or any(ast.dump(node) != ast.dump(ast.parse(line).body[0])
                             for node, line in zip(nodes[:3], expected)):
        raise RuntimeError("Originele selectienodes wijken af")
    if not isinstance(nodes[3], ast.FunctionDef) or nodes[3].decorator_list:
        raise RuntimeError("Onverwachte geselecteerde functie")
    # Originele nodes, body, annotations en bronregels blijven ongewijzigd.
    return compile(ast.Module(body=nodes, type_ignores=[]), filename, "exec")

def load(item):
    name = item["name"]
    if name in sys.modules:
        raise RuntimeError("Moduleconflict: " + name)
    parent, _, leaf = name.rpartition(".")
    if parent:
        package(parent)
    module = types.ModuleType(name)
    module.__package__ = parent
    module.__file__ = "/proof/" + item["path"]
    sys.modules[name] = module  # Dataclasses lezen dit tijdens classdefinitie.
    if parent:
        setattr(sys.modules[parent], leaf, module)
    exec(selected_code(item, module.__file__), module.__dict__)
    return module

with localcontext() as context:
    context.prec = 28
    context.rounding = ROUND_HALF_EVEN
    for item in payload["sources"][:-1]:
        load(item)
    result = load(payload["sources"][-1]).examples()
    evidence = {
        "python": platform.python_version(), "precision": context.prec,
        "rounding": context.rounding,
        "sources": [{key: item[key] for key in ("name", "path", "sha256", "selection") if key in item}
                    for item in payload["sources"]],
    }
print(json.dumps({"schema": "offline-oracle-v1", "evidence": evidence, "result": result},
                 separators=(",", ":"), allow_nan=False))
`;
function source(path, name, expected) {
  const absolute = realpathSync(resolve(ROOT, path));
  if (!absolute.startsWith(ROOT + sep)) throw new Error('Oraclebron buiten repository');
  const bytes = readFileSync(absolute), sha256 = createHash('sha256').update(bytes).digest('hex');
  if (expected !== undefined && sha256 !== expected) throw new Error(`Oraclebron gewijzigd: ${path}`);
  return { name, path, sha256, body: bytes.toString('base64') };
}
function runOracle({ entry, schema, modules = [] }) {
  const names = new Set(['__oracle__']);
  const sources = modules.map(item => {
    if (!/^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*$/.test(item.name)
      || names.has(item.name) || !/^[a-f0-9]{64}$/.test(item.sha256)) throw new Error('Ongeldige of dubbele oraclemodule');
    if (item.selection !== undefined || item.name === DISCOUNT_SOURCE.name) {
      if (!Object.entries(DISCOUNT_SOURCE).every(([key, value]) => item[key] === value)) throw new Error('Onbekende oraclebronselectie');
    }
    names.add(item.name);
    return { ...source(item.path, item.name, item.sha256), ...(item.selection ? { selection: item.selection } : {}) };
  });
  sources.push(source(entry, '__oracle__'));
  const input = JSON.stringify({ sources });
  if (Buffer.byteLength(input) > 2 * 1024 * 1024) throw new Error('Oraclepakket te groot');
  if (['DOCKER_HOST', 'DOCKER_CONTEXT', 'BUILDX_BUILDER'].some(key => process.env[key])) throw new Error('Verwijder Docker-bestemmingsoverrides');
  const env = Object.fromEntries(['PATH', 'HOME'].filter(key => process.env[key]).map(key => [key, process.env[key]]));
  const options = { encoding: 'utf8', env, timeout: 15000, maxBuffer: 16 * 1024 * 1024 };
  const endpoint = execFileSync('docker', ['context', 'inspect', '--format', '{{.Endpoints.docker.Host}}'], options).trim();
  if (!endpoint.startsWith('unix://') || !statSync(endpoint.slice(7)).isSocket()) throw new Error('Lokale Docker-socket vereist');
  const host = ['--host', endpoint], name = `offline-oracle-${randomUUID()}`;
  let output, failure;
  try {
    output = execFileSync('docker', [...host, 'run', '--name', name, '--rm', '--pull=never', '--network=none',
      '--read-only', '--cap-drop=ALL', '--security-opt=no-new-privileges', '--memory=256m', '--pids-limit=32',
      '-i', PYTHON, 'python', '-I', '-B', '-c', LOADER], { ...options, timeout: 30000, input });
  } catch (error) { failure = error; }
  finally {
    try {
      const remaining = execFileSync('docker', [...host, 'ps', '-aq', '--filter', `name=^/${name}$`], options).trim();
      if (remaining) execFileSync('docker', [...host, 'rm', '-f', name], options);
    } catch (cleanupError) {
      if (failure) throw new AggregateError([failure, cleanupError], 'Oraclerun en opruimen mislukt');
      throw cleanupError;
    }
  }
  if (failure) throw failure;
  const oracle = JSON.parse(output), manifest = sources.map(manifestItem);
  if (oracle.schema !== 'offline-oracle-v1' || oracle.evidence.python !== '3.12.16'
    || oracle.evidence.precision !== 28 || oracle.evidence.rounding !== 'ROUND_HALF_EVEN'
    || JSON.stringify(oracle.evidence.sources) !== JSON.stringify(manifest)
    || oracle.result.schema !== schema || !Array.isArray(oracle.result.cases)
    || !oracle.result.cases.length) throw new Error('Ongeldig oraclebewijs');
  console.info('PYTHON ORACLE', JSON.stringify({ image: PYTHON, ...oracle.evidence, cases: oracle.result.cases.length }));
  return oracle.result;
}
function discountOracle() {
  return runOracle({ entry: 'tests/offline_proof/discount_examples.py', schema: 'account-discount-proof-v1', modules: [DISCOUNT_SOURCE] });
}
module.exports = { runOracle, discountOracle, DISCOUNT_SOURCE };
