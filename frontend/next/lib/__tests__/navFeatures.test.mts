import test from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { FULL_NAV, type NavNode } from '../nav.ts';
import { NAV_FEATURES, type NavFeature } from '../navFeatures.ts';

/* The named features inside the screens (lib/navFeatures.ts), which the sidebar's search offers
   beside the screens themselves.

   A row is two strings somebody typed: a screen's id and an i18n key. Nothing else in the build
   reads either, so a renamed tab, a deleted key or a heading that was reworded into a sentence
   would leave a search hit that opens the wrong place or shows nothing. Everything here is that
   bookkeeping: the row points at a real screen, its name exists in the three languages and is a
   NAME (short, no `{holes}`), it is not the screen under a second key, and some component still
   renders it, because the frame scrolls to the feature by finding that text on the page. */

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, '..', '..');
const LANGS = ['en', 'ka', 'ru'] as const;
type Lang = typeof LANGS[number];

/** The dictionaries as the app assembles them, without importing `i18n/index.ts` (its imports
    have no extensions, which Node's resolver refuses). Every module under lib/i18n, merged. */
async function dictionaries(): Promise<Record<Lang, Record<string, string>>> {
  const root = join(HERE, '..', 'i18n');
  const files = [
    ...readdirSync(root).map(f => join(root, f)),
    ...readdirSync(join(root, 'features')).map(f => join(root, 'features', f)),
    ...readdirSync(join(root, 'pages')).map(f => join(root, 'pages', f)),
  ].filter(f => f.endsWith('.ts') && !f.endsWith('index.ts'));
  const out = { en: {}, ka: {}, ru: {} } as Record<Lang, Record<string, string>>;
  for (const f of files) {
    const mod = await import(pathToFileURL(f).href) as Partial<Record<Lang, Record<string, string>>>;
    for (const lang of LANGS) Object.assign(out[lang], mod[lang] || {});
  }
  return out;
}
const DICT = await dictionaries();

/** Every screen of the map: its id, and the key of its own name. */
const SCREENS = new Map<string, string>();
{
  const visit = (n: NavNode) => { SCREENS.set(n.id, n.label); (n.children || []).forEach(visit); };
  FULL_NAV.forEach(s => s.nodes.forEach(visit));
}

/** All the source a screen can be rendered from, as one text. */
function source(): string {
  const parts: string[] = [];
  const walk = (dir: string) => {
    for (const e of readdirSync(dir, { withFileTypes: true })) {
      const at = join(dir, e.name);
      if (e.isDirectory()) walk(at);
      else if (/\.tsx?$/.test(e.name)) parts.push(readFileSync(at, 'utf8'));
    }
  };
  walk(join(ROOT, 'app'));
  walk(join(ROOT, 'components'));
  return parts.join('\n');
}
const SOURCE = source();

/** Is the key written in a component? As a literal, or as the template that builds it: the
    workbench draws its check tabs with one `wb.tab.${k}` for all of them. */
function rendered(key: string): boolean {
  if (SOURCE.includes(`'${key}'`) || SOURCE.includes(`"${key}"`)) return true;
  const cut = key.lastIndexOf('.');
  return cut > 0 && SOURCE.includes('`' + key.slice(0, cut + 1) + '${');
}

const show = (f: NavFeature): string => `${f.node} > ${f.label}`;
const same = (a: string, b: string): boolean => a.trim().toLowerCase() === b.trim().toLowerCase();

/* ---------------- the rows against the map ---------------- */

test('there is a list, and every row is on a screen of the map', () => {
  assert.ok(NAV_FEATURES.length > 0, 'NAV_FEATURES is empty');
  const lost = NAV_FEATURES.filter(f => !SCREENS.has(f.node)).map(show);
  assert.deepEqual(lost, [], 'rows whose node is not a node id of lib/nav.ts');
});

test('a feature is listed once on a screen', () => {
  const seen = new Set<string>();
  const twice: string[] = [];
  for (const f of NAV_FEATURES) {
    const k = `${f.node}\n${f.label}`;
    if (seen.has(k)) twice.push(show(f));
    seen.add(k);
  }
  assert.deepEqual(twice, [], 'the same (node, label) twice');
});

test('`operator` is `true` or absent', () => {
  const odd = NAV_FEATURES.filter(f => 'operator' in f && f.operator !== true).map(show);
  assert.deepEqual(odd, [], 'leave `operator` out instead of setting it false');
});

/* ---------------- the names ---------------- */

test('every label is a key in English, Georgian and Russian', () => {
  const missing: string[] = [];
  for (const f of NAV_FEATURES) {
    for (const lang of LANGS) {
      if (!(DICT[lang][f.label] || '').trim()) missing.push(`${show(f)} [${lang}]`);
    }
  }
  assert.deepEqual([...new Set(missing)], [], 'labels with no text (never add a key for this list: use the heading the screen already has)');
});

test('a label is a name: no {holes}, at most 60 characters', () => {
  const holes: string[] = [];
  const long: string[] = [];
  for (const f of NAV_FEATURES) {
    for (const lang of LANGS) {
      const text = DICT[lang][f.label] || '';
      if (text.includes('{')) holes.push(`${show(f)} [${lang}]`);
      // Counted in letters as a reader sees them, not UTF-16 units.
      if ([...text].length > 60) long.push(`${show(f)} [${lang}] ${[...text].length}`);
    }
  }
  assert.deepEqual([...new Set(holes)], [], 'labels with a {variable}: the search would show the braces');
  assert.deepEqual([...new Set(long)], [], 'labels longer than 60 characters: a sentence, not a name');
});

test('a feature is not its own screen under another name', () => {
  const ownKey: string[] = [];
  const ownName: string[] = [];
  for (const f of NAV_FEATURES) {
    const screen = SCREENS.get(f.node);
    if (!screen) continue;                       // reported by the first test
    if (f.label === screen) ownKey.push(show(f));
    for (const lang of LANGS) {
      const text = DICT[lang][f.label];
      const name = DICT[lang][screen];
      if (text && name && same(text, name)) ownName.push(`${show(f)} [${lang}] "${text}"`);
    }
  }
  assert.deepEqual(ownKey, [], 'rows whose label is the key of the screen itself');
  assert.deepEqual(ownName, [], 'rows called exactly what their screen is called: the screen is already in the search');
});

test('two features of one screen are never called the same', () => {
  const clash: string[] = [];
  for (const lang of LANGS) {
    const seen = new Map<string, string>();
    for (const f of NAV_FEATURES) {
      const text = (DICT[lang][f.label] || '').trim().toLowerCase();
      if (!text) continue;
      const k = `${f.node}\n${text}`;
      const before = seen.get(k);
      if (before && before !== f.label) clash.push(`${f.node} [${lang}] ${before} = ${f.label}`);
      seen.set(k, f.label);
    }
  }
  assert.deepEqual(clash, [], 'two keys with one text on one screen: the search would list the same line twice');
});

/* ---------------- the page ---------------- */

test('every label is a key some component renders', () => {
  const gone = [...new Set(NAV_FEATURES.map(f => f.label))].filter(k => !rendered(k));
  assert.deepEqual(gone, [], 'keys no file under app/ or components/ names any more: the heading was renamed or removed');
});

test('the source check can fail', () => {
  // A check that passes for everything is not a check.
  assert.equal(rendered('nav.feature.that.was.never.written'), false);
  assert.equal(rendered('wb.tab.all'), true);
});
