import test from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import {
  FULL_NAV, ancestorsOf, buildNav, featuresFor, hiddenAfter, hiddenOn, hiddenStore, hrefOf, isUnder,
  navKeys, pageOf, restOf, searchNav, sessionSig, settleSteps, trailOf, urlSteps, withoutNodes,
  type FeatureRow, type NavNode, type NavSection,
} from '../nav.ts';
import { takeUserMove, userMove } from '../useHashNav.ts';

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

/* ---------------- features inside a screen ---------------- */

/* The real list is `lib/navFeatures.ts` and it grows; these tests bring their own rows and
   their own names for them, so they say what the SEARCH does whatever that list holds. */
const FX: FeatureRow[] = [
  { node: 'console/bot', label: 'fx.kill' },
  { node: 'usage/overview', label: 'fx.byip' },
  { node: 'usage/overview', label: 'fx.pricesday' },
  { node: 'workspace/transcription', label: 'fx.trlang' },
  { node: 'workspace/bot', label: 'fx.engine', operator: true },
  { node: 'workspace/bot', label: 'fx.greeting' },
];
const FX_EN = {
  ...DICT.en,
  'fx.kill': 'Kill switch', 'fx.byip': 'By IP address', 'fx.pricesday': 'Prices by day',
  'fx.trlang': 'Transcription language', 'fx.engine': 'Answer engine', 'fx.greeting': 'Greeting',
};
const FX_KA = { ...DICT.ka, 'fx.kill': 'გადაუდებელი გაჩერება', 'fx.greeting': 'მისალმება' };
const found = (who: typeof OPERATOR, q: string, rows: FeatureRow[] = FX, dicts = [FX_EN, FX_KA]) => {
  const nav = buildNav(who);
  return searchNav(nav, q, dicts, 12, featuresFor(nav, who, rows))
    .map(h => (h.feature ? `${h.node.id} > ${h.feature.label}` : h.node.id));
};

test('featuresFor: only on a screen this session has, and the operator\'s own only for the operator', () => {
  const labels = (who: typeof OPERATOR, hide: string[] = []) =>
    featuresFor(withoutNodes(buildNav(who), hide), who, FX).map(f => f.label);
  assert.deepEqual(labels(OPERATOR), FX.map(f => f.label));
  // A workspace user has the bot tab, not the engine card on it, and none of the platform.
  assert.deepEqual(labels(TENANT), ['fx.trlang', 'fx.greeting']);
  // A superadmin signed into a workspace is that workspace's user on the workspace page...
  assert.deepEqual(labels({ admin: true, tenant: true, user: false }),
    ['fx.kill', 'fx.byip', 'fx.pricesday', 'fx.trlang', 'fx.greeting']);
  assert.deepEqual(labels(USER), []);
  // ...and a screen the page hid takes its features with it.
  assert.ok(!labels(OPERATOR, ['workspace/bot']).includes('fx.greeting'));
});

test('searchNav: a feature is found by its own name, with the screen it is on', () => {
  const nav = buildNav(OPERATOR);
  const [hit] = searchNav(nav, 'kill switch', [FX_EN], 12, FX);
  assert.equal(hit.feature?.label, 'fx.kill');
  assert.equal(hit.node.id, 'console/bot');                       // the screen to open
  assert.deepEqual(hit.trail, ['nav.sec.platform', 'nav.console', 'adm.bot']);
  // The screen itself, found by its feature words, is still in the list, after the feature.
  assert.deepEqual(found(OPERATOR, 'kill switch').slice(0, 2), ['console/bot > fx.kill', 'console/bot']);
});

test('searchNav: screens by name, then features by name, then screens by what is on them', () => {
  const hits = found(OPERATOR, 'prices');
  const screen = hits.indexOf('usage/prices');
  const feature = hits.indexOf('usage/overview > fx.pricesday');
  assert.equal(screen, 0);
  assert.ok(feature > screen);
  // Every screen that only MENTIONS prices comes after the feature that is called it.
  const named = (id: string) => /price/i.test(DICT.en[find(FULL_NAV, id)!.label]);
  for (const id of hits.slice(feature + 1)) assert.ok(!id.includes(' > ') && !named(id), id);
  for (const id of hits.slice(0, feature)) assert.ok(!id.includes(' > '), id);
});

test('searchNav: a feature is not listed for the name of its screen alone', () => {
  assert.ok(found(OPERATOR, 'console').every(id => !id.includes(' > ')));
  assert.ok(found(OPERATOR, 'bot control').every(id => !id.includes(' > ')));
  // But the screen's name narrows a search for the feature.
  assert.equal(found(OPERATOR, 'console kill')[0], 'console/bot > fx.kill');
  assert.deepEqual(found(OPERATOR, 'usage kill'), []);
});

test('searchNav: features follow the same rules for short words and for the other languages', () => {
  const ip = found(OPERATOR, 'ip');
  assert.ok(ip.includes('usage/overview > fx.byip'));
  assert.ok(!ip.includes('workspace/transcription > fx.trlang'));      // "transcr-ip-tion"
  // English on screen, the query in Georgian.
  assert.equal(found(OPERATOR, 'გაჩერება')[0], 'console/bot > fx.kill');
  // Georgian on screen: the hit is still the same row (the frame translates its label).
  assert.equal(found(OPERATOR, 'მისალმება', FX, [FX_KA, FX_EN])[0], 'workspace/bot > fx.greeting');
});

test('searchNav: only the features this session has', () => {
  assert.ok(found(OPERATOR, 'answer engine').includes('workspace/bot > fx.engine'));
  assert.ok(!found(TENANT, 'answer engine').some(id => id.includes(' > ')));
  assert.equal(found(TENANT, 'greeting')[0], 'workspace/bot > fx.greeting');
  assert.deepEqual(found(TENANT, 'kill switch'), []);
  assert.deepEqual(found(USER, 'greeting'), []);
});

test('searchNav: rows that cannot be shown are left out, and a row is listed once', () => {
  const rows: FeatureRow[] = [
    { node: 'console/bot', label: 'fx.nowhere' },                // no name in the language on screen
    { node: 'console/bot', label: 'fx.same' },                   // called what its screen is called
    { node: 'console/ghost', label: 'fx.kill' },                 // a screen that does not exist
    { node: 'console/bot', label: 'fx.kill' },
    { node: 'console/bot', label: 'fx.kill2' },                  // the same name twice on one screen
  ];
  const dict = { ...FX_EN, 'fx.same': DICT.en['adm.bot'], 'fx.kill2': 'Kill switch' };
  const nav = buildNav(OPERATOR);
  const hits = searchNav(nav, 'kill switch', [dict], 12, rows).filter(h => h.feature);
  assert.deepEqual(hits.map(h => h.feature!.label), ['fx.kill']);
  assert.deepEqual(searchNav(nav, 'bot control', [dict], 12, rows).filter(h => h.feature), []);
});

test('searchNav: with no features given it finds what it found before', () => {
  const nav = buildNav(OPERATOR);
  assert.deepEqual(
    searchNav(nav, 'kill switch', [DICT.en]).map(h => h.node.id),
    searchNav(nav, 'kill switch', [DICT.en], 12, []).map(h => h.node.id));
  assert.ok(searchNav(nav, 'a', [FX_EN], 5, FX).length <= 5);
});

/* ---------------- the address bar follows the screen ---------------- */

const at = (url: string) => {
  const u = new URL(url, 'https://x.test');
  return { pathname: u.pathname, search: u.search, hash: u.hash };
};

test('urlSteps: a person\'s move is a new entry, and the entry left behind says what it was', () => {
  assert.deepEqual(urlSteps(at('/console'), 'console/tenants', 'console/users', true), [
    { how: 'replace', url: '/console#tenants' },
    { how: 'push', url: '/console#users' },
  ]);
  // Already truthful: one push.
  assert.deepEqual(urlSteps(at('/console#users'), 'console/users', 'console/anon', true),
    [{ how: 'push', url: '/console#anon' }]);
  // Three levels.
  assert.deepEqual(urlSteps(at('/workspace#kb/overview'), 'workspace/kb/overview', 'workspace/kb/import', true),
    [{ how: 'push', url: '/workspace#kb/import' }]);
});

test('urlSteps: what the page did by itself rewrites the current entry', () => {
  assert.deepEqual(urlSteps(at('/usage'), 'usage/overview', 'usage/calls', false),
    [{ how: 'replace', url: '/usage#calls' }]);
  // A switched-off tab falling back: the address stops naming the tab that is gone.
  assert.deepEqual(urlSteps(at('/account#rubric'), 'account/rubric', 'account/analyse', false),
    [{ how: 'replace', url: '/account#analyse' }]);
});

test('urlSteps: the address already says so (Back, Forward, a followed link): nothing', () => {
  assert.deepEqual(urlSteps(at('/console#users'), 'console/anon', 'console/users', false), []);
  assert.deepEqual(urlSteps(at('/console#users'), 'console/anon', 'console/users', true), []);
  // However the browser spelled the slash.
  assert.deepEqual(urlSteps(at('/workspace#kb%2Fimport'), 'workspace/rubric', 'workspace/kb/import', true), []);
});

test('urlSteps: `?tab=` is dropped once the fragment says it; the rest of the query is kept', () => {
  assert.deepEqual(urlSteps(at('/console?tab=users'), 'console/users', 'console/anon', true), [
    { how: 'replace', url: '/console#users' },
    { how: 'push', url: '/console#anon' },
  ]);
  // The page opened on `?tab=users`: the frame moves it to the fragment, in place.
  assert.deepEqual(urlSteps(at('/console?tab=users'), 'console/tenants', 'console/users', false),
    [{ how: 'replace', url: '/console#users' }]);
  assert.deepEqual(urlSteps(at('/console?tab=health#users'), 'console/tenants', 'console/users', false),
    [{ how: 'replace', url: '/console#users' }]);
  // The operator's workspace stays in the address, spelled as it was.
  assert.deepEqual(
    urlSteps(at('/workspace?tenant=ab%20c&tab=x#kb/overview'), 'workspace/kb/overview', 'workspace/rubric', true),
    [
      { how: 'replace', url: '/workspace?tenant=ab%20c#kb/overview' },
      { how: 'push', url: '/workspace?tenant=ab%20c#rubric' },
    ]);
  assert.deepEqual(urlSteps(at('/workspace?tenant=abc'), 'workspace/kb/overview', 'workspace/bot', true), [
    { how: 'replace', url: '/workspace?tenant=abc#kb/overview' },
    { how: 'push', url: '/workspace?tenant=abc#bot' },
  ]);
});

test('urlSteps: a page with no screens never has its fragment touched', () => {
  const uuid = '3f2b8c1e-0000-4000-8000-000000000000';
  assert.deepEqual(urlSteps(at(`/ai-config#${uuid}`), '', 'aicfg', true), []);
  assert.deepEqual(urlSteps(at('/editor'), 'editor', 'editor', false), []);
});

test('urlSteps: coming from nowhere, or from another page, leaves nothing behind to correct', () => {
  assert.deepEqual(urlSteps(at('/account'), '', 'account/analyse', true),
    [{ how: 'push', url: '/account#analyse' }]);
  assert.deepEqual(urlSteps(at('/account'), 'console/users', 'account/analyse', true),
    [{ how: 'push', url: '/account#analyse' }]);
});

test('urlSteps: the path is kept as the browser has it', () => {
  assert.deepEqual(urlSteps(at('/'), 'home/tts', 'home/convert', true), [
    { how: 'replace', url: '/#tts' },
    { how: 'push', url: '/#convert' },
  ]);
  assert.deepEqual(urlSteps(at('/console/'), 'console/tenants', 'console/users', false),
    [{ how: 'replace', url: '/console/#users' }]);
});

test('settleSteps: a screen the page refused is taken out of the address', () => {
  // A switched-off tab, asked for while another one is showing: nothing changed on screen.
  assert.deepEqual(settleSteps(at('/account#rubric'), 'account/analyse', false),
    [{ how: 'replace', url: '/account#analyse' }]);
  // The same when the page opens on it.
  assert.deepEqual(settleSteps(at('/#stt'), 'home/tts', true), [{ how: 'replace', url: '/#tts' }]);
  // `#kb` names the tab, not the section that is showing.
  assert.deepEqual(settleSteps(at('/workspace?tenant=abc#kb'), 'workspace/kb/import', false),
    [{ how: 'replace', url: '/workspace?tenant=abc#kb/import' }]);
});

test('settleSteps: Back onto an entry with no fragment names it; a page load is left as typed', () => {
  assert.deepEqual(settleSteps(at('/console'), 'console/users', false),
    [{ how: 'replace', url: '/console#users' }]);
  assert.deepEqual(settleSteps(at('/console'), 'console/tenants', true), []);
  assert.deepEqual(settleSteps(at('/'), 'home/tts', true), []);
  assert.deepEqual(settleSteps(at('/workspace?tenant=abc'), 'workspace/kb/overview', true), []);
});

test('settleSteps: the address is right, or the fragment is nobody\'s screen: nothing', () => {
  assert.deepEqual(settleSteps(at('/console#users'), 'console/users', false), []);
  assert.deepEqual(settleSteps(at('/console#users'), 'console/users', true), []);
  const uuid = '3f2b8c1e-0000-4000-8000-000000000000';
  assert.deepEqual(settleSteps(at(`/usage#${uuid}`), 'usage/overview', true), []);
  assert.deepEqual(settleSteps(at('/console#nonsense'), 'console/users', false), []);
  // A screen of ANOTHER page is not this page's fragment either.
  assert.deepEqual(settleSteps(at('/console#prices'), 'console/users', false), []);
  // A page without screens.
  assert.deepEqual(settleSteps(at(`/ai-config#${uuid}`), 'aicfg', true), []);
  assert.deepEqual(settleSteps(at('/ai-config'), 'aicfg', false), []);
});

test('settleSteps: every screen of the tree is somebody\'s fragment', () => {
  // Or a refused link to it would be left in the address as "nobody's".
  for (const id of ids(FULL_NAV)) {
    if (!restOf(id)) continue;
    const page = pageOf(id);
    const other = ids(FULL_NAV).find(x => pageOf(x) === page && restOf(x) && x !== id);
    if (!other) continue;
    const steps = settleSteps({ pathname: '/p', search: '', hash: `#${restOf(id)}` }, other, false);
    assert.deepEqual(steps, [{ how: 'replace', url: `/p#${restOf(other)}` }], id);
  }
});

test('userMove: a person\'s click is asked about once, and only once', () => {
  assert.equal(takeUserMove(), false);
  userMove();
  assert.equal(takeUserMove(), true);
  assert.equal(takeUserMove(), false);
});

/* ---------------- what the pages have learned about this session ---------------- */

test('hidden rows: what one page learned is left out on every page', () => {
  const sig = sessionSig(['', 'tenant-token', '']);
  let store = hiddenStore(null, sig);
  assert.deepEqual(hiddenOn(store, 'home', undefined), []);
  // The workspace page learns that this member may not configure the workspace.
  store = hiddenAfter(store, 'workspace', ['workspace/kb/ask']);
  assert.deepEqual(hiddenOn(store, 'home', undefined), ['workspace/kb/ask']);
  assert.deepEqual(hiddenOn(store, 'editor', undefined), ['workspace/kb/ask']);
  // And it is what takes the row out of the tree there.
  const tree = withoutNodes(buildNav(TENANT), hiddenOn(store, 'home', undefined));
  assert.ok(!ids(tree).includes('workspace/kb/ask'));
  assert.ok(ids(tree).includes('workspace/kb/overview'));
});

test('hidden rows: a page that does not know yet keeps what it said last; what it says now wins', () => {
  const sig = sessionSig(['', '', 'user-token']);
  let store = hiddenAfter(hiddenStore(null, sig), 'account', ['account/tts', 'account/convert']);
  store = hiddenAfter(store, 'home', ['home/convert']);
  // The account page has just loaded and has not asked the server yet.
  assert.deepEqual(hiddenOn(store, 'account', undefined), ['account/convert', 'account/tts', 'home/convert']);
  // It has asked: text to speech was switched back on.
  assert.deepEqual(hiddenOn(store, 'account', ['account/convert']), ['account/convert', 'home/convert']);
  store = hiddenAfter(store, 'account', ['account/convert']);
  assert.deepEqual(store.by.account, ['account/convert']);
  // Everything back on: the page's entry goes.
  store = hiddenAfter(store, 'account', []);
  assert.deepEqual(Object.keys(store.by), ['home']);
});

test('hidden rows: saying the same thing again changes nothing (no write, no re-render)', () => {
  const store = hiddenAfter(hiddenStore(null, 's'), 'workspace', ['workspace/kb/ask']);
  assert.equal(hiddenAfter(store, 'workspace', ['workspace/kb/ask']), store);
  assert.equal(hiddenAfter(store, 'account', []), store);
});

test('hidden rows: another session starts with nothing', () => {
  const mine = sessionSig(['', 'tenant-a', '']);
  const kept = JSON.parse(JSON.stringify(hiddenAfter(hiddenStore(null, mine), 'workspace', ['workspace/kb/ask'])));
  assert.deepEqual(hiddenStore(kept, mine).by, { workspace: ['workspace/kb/ask'] });
  assert.deepEqual(hiddenStore(kept, sessionSig(['', 'tenant-b', ''])).by, {});
  assert.deepEqual(hiddenStore(kept, sessionSig(['admin', 'tenant-a', ''])).by, {});
  assert.notEqual(sessionSig(['a', '', '']), sessionSig(['', 'a', '']));
  assert.ok(!sessionSig(['', 'tenant-a', '']).includes('tenant'));
});

test('hidden rows: storage is not trusted, and a page hides only rows of its own', () => {
  for (const junk of [undefined, 'x', 7, [], { sig: 's' }, { sig: 's', by: 'no' }, { sig: 's', by: { workspace: 'no' } }]) {
    assert.deepEqual(hiddenStore(junk, 's').by, {});
  }
  const odd = { sig: 's', by: { workspace: ['workspace/kb/ask', 'console/users', 7, 'workspace'], home: [] } };
  assert.deepEqual(hiddenStore(odd, 's').by, { workspace: ['workspace/kb/ask'] });
  // The same on the way in: a page cannot take another page's rows, or itself, out.
  const store = hiddenAfter(hiddenStore(null, 's'), 'home', ['home/convert', 'console', 'home', 'home/convert']);
  assert.deepEqual(store.by, { home: ['home/convert'] });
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
