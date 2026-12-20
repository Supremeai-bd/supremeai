import ts from 'typescript';
import { pathToFileURL } from 'node:url';

const PUBLIC_API = 'https://api.github.com/repos/Supremeai-bd/supremeai-public';

// বাংলা মন্তব্য: remote UI module execute নয়; canonical exported object-এর literal strings-ই data।
export function parseEnglishSource(text) {
  if (Buffer.byteLength(text) > 2000000) throw new Error('Canonical module too large');
  const source = ts.createSourceFile('en.ts', text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
  if (source.parseDiagnostics.length) throw new Error('Invalid canonical source syntax');
  let object;
  for (const statement of source.statements) {
    if (!ts.isVariableStatement(statement) ||
        !statement.modifiers?.some((m) => m.kind === ts.SyntaxKind.ExportKeyword) ||
        !(statement.declarationList.flags & ts.NodeFlags.Const)) continue;
    for (const declaration of statement.declarationList.declarations) {
      if (ts.isIdentifier(declaration.name) && declaration.name.text === 'EN_DICT') {
        if (object || !declaration.initializer || !ts.isObjectLiteralExpression(declaration.initializer)) {
          throw new Error('Ambiguous or nonliteral canonical dictionary');
        }
        object = declaration.initializer;
      }
    }
  }
  if (!object || !object.properties.length || object.properties.length > 10000) {
    throw new Error('Missing or oversized canonical dictionary');
  }
  const entries = [];
  const keys = new Set();
  for (const member of object.properties) {
    if (!ts.isPropertyAssignment(member) ||
        (!ts.isIdentifier(member.name) && !ts.isStringLiteral(member.name)) ||
        (!ts.isStringLiteral(member.initializer) && !ts.isNoSubstitutionTemplateLiteral(member.initializer))) {
      throw new Error('Canonical dictionary must contain literal string properties only');
    }
    const key = member.name.text;
    const value = member.initializer.text;
    if (!key || keys.has(key) || !value.trim() || value.length > 12000) {
      throw new Error('Duplicate, empty or oversized dictionary entry');
    }
    keys.add(key);
    entries.push([key, value]);
  }
  const dictionary = Object.fromEntries(entries);
  if (Buffer.byteLength(JSON.stringify(dictionary)) > 512000) throw new Error('Canonical dictionary too large');
  return dictionary;
}

function sameDictionary(value, expected) {
  return !!value && typeof value === 'object' && !Array.isArray(value) &&
    Object.keys(value).length === Object.keys(expected).length &&
    Object.entries(expected).every(([key, text]) => Object.hasOwn(value, key) && value[key] === text);
}

export async function syncUiSource(env, fetchImpl = fetch, { write = false } = {}) {
  const githubHeaders = { Accept: 'application/vnd.github+json' };
  if (env.GH_TOKEN) githubHeaders.Authorization = `Bearer ${env.GH_TOKEN}`;
  async function github(path, raw = false) {
    const response = await fetchImpl(`${PUBLIC_API}/${path}`, {
      headers: { ...githubHeaders, ...(raw ? { Accept: 'application/vnd.github.raw+json' } : {}) },
      redirect: 'error', signal: AbortSignal.timeout(10000),
    });
    if (!response.ok) throw new Error(`Canonical GitHub source request failed (${response.status})`);
    return raw ? response.text() : response.json();
  }
  async function mainSha() {
    const value = await github('commits/main');
    if (!/^[a-f0-9]{40}$/.test(value?.sha ?? '')) throw new Error('Invalid canonical main revision');
    return value.sha;
  }
  const sha = await mainSha();
  const text = await github(`contents/src/locales/en.ts?ref=${sha}`, true);
  const dictionary = parseEnglishSource(text);
  const count = Object.keys(dictionary).length;
  if (!write) return { sha, count, written: false };

  const base = (env.SUPABASE_URL || '').trim().replace(/\/+$/, '');
  const key = (env.SUPABASE_SERVICE_ROLE_KEY || env.SUPABASE_SERVICE_KEY || '').trim();
  const url = new URL(base || 'https://invalid.invalid');
  if (url.protocol !== 'https:' || url.username || url.password || url.pathname !== '/' || url.search || url.hash || !key || !base) {
    throw new Error('Private source sync requires valid database deployment configuration');
  }
  // বাংলা মন্তব্য: queued old run নতুন main-এর source overwrite করবে না; পুরো job-ও serial।
  if (await mainSha() !== sha) throw new Error('Canonical main changed; retry source sync');
  const headers = { apikey: key, Authorization: `Bearer ${key}`, 'Content-Type': 'application/json' };
  async function rest(path, body) {
    const response = await fetchImpl(`${base}/rest/v1/${path}`, {
      method: 'POST', headers: { ...headers, Prefer: 'resolution=merge-duplicates' },
      body: JSON.stringify(body), redirect: 'error', signal: AbortSignal.timeout(10000),
    });
    if (!response.ok) throw new Error(`Source database request failed (${response.status})`);
    return response;
  }
  // বাংলা মন্তব্য: আগে RPC readiness; migration ছাড়া partial enable/write নয়।
  const previous = await (await rest('rpc/ui_translation_snapshot', { p_lang: 'en' })).json();
  if (previous?.complete === true && typeof previous.sourceVersion === 'string' && previous.sourceVersion &&
      Array.isArray(previous.missingKeys) && !previous.missingKeys.length &&
      sameDictionary(previous.source, dictionary) && sameDictionary(previous.translations, dictionary)) {
    return { sha, count, written: false, sourceVersion: previous.sourceVersion };
  }
  await rest('ui_translations?on_conflict=lang_code', {
    lang_code: 'en', translations: dictionary, updated_at: new Date().toISOString(),
  });
  const snapshot = await (await rest('rpc/ui_translation_snapshot', { p_lang: 'en' })).json();
  if (snapshot?.complete !== true || typeof snapshot.sourceVersion !== 'string' || !snapshot.sourceVersion ||
      !Array.isArray(snapshot.missingKeys) || snapshot.missingKeys.length ||
      !sameDictionary(snapshot.source, dictionary) || !sameDictionary(snapshot.translations, dictionary)) {
    throw new Error('Canonical source database readback mismatch');
  }
  return { sha, count, written: true, sourceVersion: snapshot.sourceVersion };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  syncUiSource(process.env, fetch, { write: process.argv.includes('--write') }).then(
    (result) => console.log(JSON.stringify(result)),
    // বাংলা মন্তব্য: provider/database error body বা credential log নয়; sanitized operational error।
    () => { console.error('Canonical source sync failed; verify private deployment configuration, migration and source revision.'); process.exitCode = 1; },
  );
}
