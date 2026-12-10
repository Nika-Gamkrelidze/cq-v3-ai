import test from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import {
  FULL_NAV, ancestorsOf, buildNav, hrefOf, isUnder, navKeys, pageOf, restOf, searchNav, trailOf,
  withoutNodes, type NavNode, type NavSection,
} from '../nav.ts';

/* The map of the app (lib/nav.ts): what the sidebar lists, for whom, and what the search finds.

   Two kinds of test here. The first pins decisions that read like arbitrary choices and are
   not: a workspace's own users never see the AI providers row, a search needs EVERY word to
   match, the language on screen outranks the other two. The second is bookkeeping a person
   cannot be trusted with: each page still keeps its own list of tabs (it decides which panels
   exist), the sidebar keeps a copy, and nothing but this file notices when one of them gains
   a tab the other does not have. */

const HERE = dirname(fileURLToPath(import.meta.url));
const APP = join(HERE, '..', '..', 'app');

/** The dictionaries as the app assembles them, without importing `i18n/index.ts` (its imports
    have no extensions, which Node's resolver refuses). Every module under lib/i18n, merged. */
async function dictionaries(): Promise<Record<'en' | 'ka' | 'ru', Record<string, string>>> {
  const root = join(HERE, '..', 'i18n');
  const files = [
    ...readdirSync(root).map(f => join(root, f)),
    ...readdirSync(join(root, 'features')).map(f => join(root, 'features', f)),
    ...readdirSync(join(root, 'pages')).map(f => join(root, 'pages', f)),
  ].filter(f => f.endsWith('.ts') && !f.endsWith('index.ts'));
  const out = { en: {}, ka: {}, ru: {} } as Record<'en' | 'ka' | 'ru', Record<string, string>>;
  for (const f of files) {
    const mod = await import(pathToFileURL(f).href) as Partial<Record<'en' | 'ka' | 'ru', Record<string, string>>>;
    for (const lang of ['en', 'ka', 'ru'] as const) Object.assign(out[lang], mod[lang] || {});
  }
  return out;
}
const DICT = await dictionaries();

const ids = (sections: NavSection[]): string[] => {
  const out: string[] = [];
  const visit = (n: NavNode) => { out.push(n.id); (n.children || []).forEach(visit); };
  sections.forEach(s => s.nodes.forEach(visit));
  return out;
};
const find = (sections: NavSection[], id: string): NavNode | undefined => {
  let hit: NavNode | undefined;
  const visit = (n: NavNode) => { if (n.id === id) hit = n; (n.children || []).forEach(visit); };
  sections.forEach(s => s.nodes.forEach(visit));
  return hit;
};
const OPERATOR = { admin: true, tenant: false, user: false };
const TENANT = { admin: false, tenant: true, user: false };
const USER = { admin: false, tenant: false, user: true };
const NOBODY = { admin: false, tenant: false, user: false };

/* ---------------- addresses ---------------- */

test('hrefOf: a page is its path, a tab or a section is the path plus a fragment', () => {
  assert.equal(hrefOf('console'), '/console');
  assert.equal(hrefOf('console/users'), '/console#users');
  assert.equal(hrefOf('workspace/kb/import'), '/workspace#kb/import');
  assert.equal(hrefOf('aicfg'), '/ai-config');
  assert.equal(hrefOf('home'), '/');
  assert.equal(hrefOf('home/stt'), '/#stt');
});

test('pageOf / restOf / isUnder', () => {
  assert.equal(pageOf('workspace/kb/import'), 'workspace');
  assert.equal(restOf('workspace/kb/import'), 'kb/import');
  assert.equal(restOf('console'), '');
  assert.ok(isUnder('workspace/kb/import', 'workspace/kb'));
  assert.ok(isUnder('workspace/kb', 'workspace/kb'));
  // A prefix of the NAME is not a parent: `workspace/kbx` is not inside `workspace/kb`.
  assert.ok(!isUnder('workspace/kbx', 'workspace/kb'));
});

test('every node id is unique and sits under the page its address opens', () => {
  const all = ids(FULL_NAV);
  assert.equal(new Set(all).size, all.length);
  for (const id of all) assert.ok(hrefOf(id).startsWith('/'), id);
});

/* ---------------- who sees what ---------------- */

test('buildNav: a visitor has the tools and nothing else', () => {
  const nav = buildNav(NOBODY);
  assert.deepEqual(nav.map(s => s.id), ['tools']);
});

test('buildNav: a workspace user has the workspace, without the AI providers row', () => {
  const nav = buildNav(TENANT);
  assert.deepEqual(nav.map(s => s.id), ['workspace', 'tools']);
  assert.equal(nav[0].label, 'nav.workspace');
  // Which provider key a workspace runs on is the operator's alone (2026-11-10).
  assert.ok(!ids(nav).includes('workspace/ai'));
  assert.ok(!ids(nav).some(id => isUnder(id, 'console') || isUnder(id, 'usage') || isUnder(id, 'noc')));
});

test('buildNav: the operator has every workspace tab and the platform pages', () => {
  const nav = buildNav(OPERATOR);
  assert.deepEqual(nav.map(s => s.id), ['workspace', 'platform', 'tools']);
  assert.equal(nav[0].label, 'nav.kb');
  for (const id of ['workspace/ai', 'console/bot', 'usage/prices', 'aicfg', 'noc/history']) {
    assert.ok(ids(nav).includes(id), id);
  }
});

test('buildNav: a superadmin signed into a workspace is that workspace\'s user there', () => {
  const nav = buildNav({ admin: true, tenant: true, user: false });
  assert.equal(nav[0].label, 'nav.workspace');
  assert.ok(!ids(nav).includes('workspace/ai'));       // exactly as the page itself decides it
  assert.ok(ids(nav).includes('console/tenants'));     // the admin token still opens the console
});

test('buildNav: a registered account has its own section', () => {
  const nav = buildNav(USER);
  assert.deepEqual(nav.map(s => s.id), ['account', 'tools']);
  assert.ok(ids(nav).includes('account/profile'));
});

test('withoutNodes: a hidden node goes with everything under it, and an emptied section goes too', () => {
  const nav = withoutNodes(buildNav(OPERATOR), ['workspace/kb/ask', 'noc']);
  assert.ok(!ids(nav).includes('workspace/kb/ask'));
  assert.ok(ids(nav).includes('workspace/kb/import'));
  assert.ok(!ids(nav).some(id => isUnder(id, 'noc')));
  const none = withoutNodes(buildNav(NOBODY), ['home', 'editor']);
  assert.deepEqual(none, []);
  // Nothing to hide: the same array comes back, so a memo downstream does not recompute.
  const same = buildNav(USER);
  assert.equal(withoutNodes(same, []), same);
});

/* ---------------- where you are ---------------- */

test('trailOf: the section, then every node down to the screen', () => {
  const nav = buildNav(OPERATOR);
  assert.deepEqual(trailOf(nav, 'workspace/kb/import').map(c => c.label),
    ['nav.kb', 'tab.kb', 'kba.tab.import']);
  assert.deepEqual(trailOf(nav, 'console/users').map(c => c.label),
    ['nav.sec.platform', 'nav.console', 'pb.users']);
  assert.deepEqual(trailOf(nav, 'nowhere'), []);
  // A screen the session does not have is nowhere, not a broken trail.
  assert.deepEqual(trailOf(buildNav(TENANT), 'console/users'), []);
});

test('ancestorsOf: the groups that must be open for the screen to be on show', () => {
  const nav = buildNav(OPERATOR);
  assert.deepEqual(ancestorsOf(nav, 'workspace/kb/import'), ['workspace/kb']);
  assert.deepEqual(ancestorsOf(nav, 'console/users'), ['console']);
  assert.deepEqual(ancestorsOf(nav, 'workspace/rubric'), []);
  assert.deepEqual(ancestorsOf(nav, 'nowhere'), []);
});

/* ---------------- search ---------------- */

const search = (who: typeof OPERATOR, q: string, lang: 'en' | 'ka' | 'ru' = 'en') => {
  const others = (['en', 'ka', 'ru'] as const).filter(l => l !== lang).map(l => DICT[l]);
  return searchNav(buildNav(who), q, [DICT[lang], ...others]).map(h => h.node.id);
};

test('searchNav: a screen is found by its name', () => {
  assert.equal(search(OPERATOR, 'rubric')[0], 'workspace/rubric');
  assert.equal(search(OPERATOR, 'Import')[0], 'workspace/kb/import');
  assert.equal(search(OPERATOR, 'prices')[0], 'usage/prices');
});

test('searchNav: a screen is found by a feature that is on it', () => {
  assert.equal(search(OPERATOR, 'kill switch')[0], 'console/bot');
  assert.ok(search(OPERATOR, 'ip address').includes('console/anon'));
  assert.ok(search(OPERATOR, 'ip address').includes('usage/calls'));
  assert.equal(search(OPERATOR, 'pdf')[0], 'workspace/kb/import');
  assert.equal(search(OPERATOR, 'markup')[0], 'usage/prices');
  assert.equal(search(OPERATOR, 'briano')[0], 'workspace/bot');
});

test('searchNav: one or two letters have to start a word', () => {
  const hits = search(OPERATOR, 'ip');
  assert.ok(hits.includes('console/anon'));
  assert.ok(hits.includes('usage/calls'));
  // "transcr-ip-tion" and "transcr-ip-t" are not what somebody typing "ip" is after.
  assert.ok(!hits.includes('workspace/transcription'));
  assert.ok(!hits.includes('workspace/analyze'));
  // Three letters and up may sit inside a word: "script" still finds the transcript screens.
  assert.ok(search(OPERATOR, 'script').includes('workspace/analyze'));
});

test('searchNav: a name outranks a feature word', () => {
  // "History" is a workspace tab and a NOC view by name; other screens only mention it.
  const hits = search(OPERATOR, 'history');
  assert.deepEqual(new Set(hits.slice(0, 2)), new Set(['workspace/history', 'noc/history']));
});

test('searchNav: every word has to match, so a second word narrows', () => {
  const one = search(OPERATOR, 'history');
  const two = search(OPERATOR, 'noc history');
  assert.equal(two[0], 'noc/history');
  // Never wider: whatever two words find, the first word alone found too.
  assert.ok(two.every(id => one.includes(id)));
  assert.ok(two.length < one.length);
  assert.equal(search(OPERATOR, 'console users')[0], 'console/users');
  assert.deepEqual(search(OPERATOR, 'console zzzz'), []);
});

test('searchNav: nothing typed, nothing found', () => {
  assert.deepEqual(search(OPERATOR, ''), []);
  assert.deepEqual(search(OPERATOR, '   '), []);
  assert.deepEqual(search(OPERATOR, 'qwertyuiop'), []);
});

test('searchNav: only the screens this session has', () => {
  assert.deepEqual(search(TENANT, 'kill switch'), []);
  assert.deepEqual(search(TENANT, 'prices'), []);
  assert.ok(!search(TENANT, 'provider key').includes('workspace/ai'));
  assert.equal(search(TENANT, 'rubric')[0], 'workspace/rubric');
});

test('searchNav: Georgian and Russian find the same screens', () => {
  assert.equal(search(OPERATOR, 'ფასნამატი', 'ka')[0], 'usage/prices');
  assert.equal(search(OPERATOR, 'ვიზიტორები', 'ka')[0], 'console/anon');
  assert.equal(search(OPERATOR, 'наценка', 'ru')[0], 'usage/prices');
  assert.equal(search(OPERATOR, 'посетители', 'ru')[0], 'console/anon');
});

test('searchNav: the other languages are searched too, whatever is on screen', () => {
  // An operator reading Georgian still types the English name a colleague sent.
  assert.equal(search(OPERATOR, 'prices', 'ka')[0], 'usage/prices');
  assert.equal(search(OPERATOR, 'kill switch', 'ru')[0], 'console/bot');
  // And the language on screen wins a tie: Georgian "ისტორია" is the History tab's own name.
  assert.ok(['workspace/history', 'noc/history'].includes(search(OPERATOR, 'ისტორია', 'ka')[0]));
});

test('searchNav: a result says what it sits under', () => {
  const [hit] = searchNav(buildNav(OPERATOR), 'duplicates', [DICT.en]);
  assert.equal(hit.node.id, 'workspace/kb/duplicates');
  assert.deepEqual(hit.trail, ['nav.kb', 'tab.kb']);
});

test('searchNav: the list is capped', () => {
  assert.ok(searchNav(buildNav(OPERATOR), 'a', [DICT.en], 5).length <= 5);
});

/* ---------------- the dictionaries ---------------- */

test('every name and every line of search words exists in all three languages', () => {
  const { labels, words } = navKeys();
  for (const lang of ['en', 'ka', 'ru'] as const) {
    for (const key of [...labels, ...words]) {
      assert.ok(DICT[lang][key], `${lang}: ${key} is missing`);
    }
  }
});

test('no line of search words is left behind for a screen that no longer exists', () => {
  const { words } = navKeys();
  const orphans = Object.keys(DICT.en).filter(k => k.startsWith('navk.') && !words.includes(k));
  assert.deepEqual(orphans, []);
});

test('the search words carry no long dash', () => {
  for (const lang of ['en', 'ka', 'ru'] as const) {
    for (const [key, value] of Object.entries(DICT[lang])) {
      if (key.startsWith('navk.') || key.startsWith('nav.')) assert.ok(!/[—–]/.test(value), `${lang}: ${key}`);
    }
  }
});

/* ---------------- the pages' own lists ---------------- */

/** `{ key: 'x', label: 'y' }` / `{ name: 'x', icon: 'i', key: 'y' }` entries of a source file,
    in order. Each page keeps its tab list in one of these two shapes, one entry per line. */
function entries(file: string): { key: string; icon: string; label: string }[] {
  const src = readFileSync(join(APP, file), 'utf8');
  const re = /\{\s*(?:key|name):\s*'([\w-]+)'(?:\s+as const)?,(?:\s*icon:\s*'([^']+)',)?\s*(?:label|key):\s*'([\w.]+)'/g;
  return [...src.matchAll(re)].map(m => ({ key: m[1], icon: m[2] || '', label: m[3] }));
}
const kids = (id: string) => (find(FULL_NAV, id)?.children || []).map(n => ({ key: n.id.slice(id.length + 1), label: n.label }));
const plain = (list: { key: string; label: string }[]) => list.map(x => ({ key: x.key, label: x.label }));

test('the console page and the sidebar list the same tabs, in the same order', () => {
  const page = entries('console/page.tsx');
  assert.ok(page.length >= 10, 'could not read the console page\'s TABS');
  assert.deepEqual(plain(page), kids('console'));
});

test('the usage page and the sidebar list the same views', () => {
  const page = entries('usage/page.tsx');
  assert.ok(page.length >= 4, 'could not read the usage page\'s TABS');
  assert.deepEqual(plain(page), kids('usage'));
});

test('the workspace page and the sidebar list the same tabs, with the same icons', () => {
  const page = entries('workspace/page.tsx');
  assert.ok(page.length >= 10, 'could not read the workspace page\'s TABS');
  const section = FULL_NAV.find(s => s.id === 'workspace')!;
  assert.deepEqual(page, section.nodes.map(n => ({ key: n.id.slice('workspace/'.length), icon: n.icon || '', label: n.label })));
});

test('the knowledge base and the sidebar list the same sections', () => {
  const page = entries('workspace/KbTab.tsx');
  assert.ok(page.length >= 8, 'could not read KbTab\'s KB_SECTIONS');
  assert.deepEqual(plain(page), kids('workspace/kb'));
});

test('the account page and the sidebar list the same screens, with the same icons', () => {
  const page = entries('account/page.tsx');
  assert.ok(page.length >= 5, 'could not read the account page\'s TABS');
  const section = FULL_NAV.find(s => s.id === 'account')!;
  assert.deepEqual(page, section.nodes.map(n => ({ key: n.id.slice('account/'.length), icon: n.icon || '', label: n.label })));
});

test('the public page and the sidebar list the same tabs', () => {
  const page = entries('page.tsx');
  assert.ok(page.length >= 4, 'could not read the public page\'s tabs');
  assert.deepEqual(plain(page), kids('home'));
});
