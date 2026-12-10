/* The map of the app: every page, every tab of a page, every section of a tab.
   =========================================================================
   ONE list, read by the sidebar (`components/Shell.tsx`), by its search box and by the
   breadcrumb. Before this file the same facts lived in four places that could not see each
   other: the top bar's page list, each page's own tab strip, the knowledge base's strip of
   sections under that, and nowhere at all for "which screen is the kill switch on".

   A node's `id` is its address inside the app and nothing else needs to be stored:

       console            the page            → /console
       console/users      a tab of it         → /console#users
       workspace/kb/import  a section of a tab → /workspace#kb/import

   The part after the page is what travels in the URL fragment (`hrefOf`), what a page hands
   back as "where I am" (`<Shell active>`), and what the sidebar hands a page when somebody
   picks a row on the page they are already on (`<Shell onNavigate>`), so no page reloads to
   change a tab. The address bar follows the screen (`urlSteps`): a reload, a bookmark or a
   copied link opens the screen that was showing, and Back returns to the one before it.

   NOT IN THE TREE, on purpose:
     * `/copilot` is a reference harness for the chat-site team. It works only with a chat
       integration key (`cqi_...`) pasted into the page and held in React state; no superadmin,
       workspace or account session can use it as it is, and nothing in the product links to
       it. A row in the sidebar would send every operator to a form asking for a secret they
       should not be carrying in a browser.
     * `/embed/report` is an iframe for tenants' own sites, opened with a one-time ticket.

   Pure on purpose (no React, no storage, no window): `lib/__tests__/nav.test.mts` runs it. */

/** Which sessions this browser tab holds. More than one can be true: an operator who also
    signed in as a registered user keeps both tokens, and both parts of the app. */
export interface Who {
  admin: boolean;
  tenant: boolean;
  user: boolean;
}

export interface NavNode {
  id: string;
  /** i18n key of the name shown in the sidebar: always the name the screen already has. */
  label: string;
  icon?: string;
  /** i18n key of a comma-separated list of features on this screen. Never shown; the search
      matches it, so "kill switch" finds Bot control and "IP" finds Anonymous limits. */
  words?: string;
  children?: NavNode[];
}

export interface NavSection {
  id: string;
  label: string;
  nodes: NavNode[];
}

/* ---------------- addresses ---------------- */

const PATHS: Record<string, string> = {
  home: '/',
  editor: '/editor',
  workspace: '/workspace',
  account: '/account',
  console: '/console',
  usage: '/usage',
  aicfg: '/ai-config',
  noc: '/noc',
};

/** The page a node belongs to: the first part of its id. */
export const pageOf = (id: string): string => id.split('/')[0];

/** What follows the page: `kb/import` for `workspace/kb/import`, '' for a page itself. */
export function restOf(id: string): string {
  const cut = id.indexOf('/');
  return cut < 0 ? '' : id.slice(cut + 1);
}

/** Where a node lives. A tab or section is the page's address plus a fragment, so a link
    opened in a new browser tab lands on the same screen. */
export function hrefOf(id: string): string {
  const path = PATHS[pageOf(id)] || '/';
  const rest = restOf(id);
  return rest ? `${path}#${rest}` : path;
}

/** Is `id` the node `root` or something inside it? */
export const isUnder = (id: string, root: string): boolean => id === root || id.startsWith(root + '/');

/* ---------------- the address bar follows the screen ---------------- */

/** The three parts of `window.location` the arithmetic needs (a plain object in the tests). */
export interface Place { pathname: string; search: string; hash: string }

/** One change to the address bar: a new history entry, or the current one rewritten. */
export interface UrlStep { how: 'push' | 'replace'; url: string }

/** Query parameters a page reads ONCE, when it opens, to choose a screen (`/console?tab=users`,
    `/usage?tab=calls`). Once the fragment says where the page is they would contradict it on
    the next reload, so they are dropped whenever the fragment is written. Everything else in
    the query (`tenant` on the workspace page) is kept exactly as it was typed. */
const SCREEN_PARAMS = ['tab'];

function keptQuery(search: string): string {
  const kept = search.replace(/^\?/, '').split('&').filter(pair => {
    if (!pair) return false;
    let name = pair.split('=')[0];
    try { name = decodeURIComponent(name); } catch { /* a mangled name is not one of ours */ }
    return !SCREEN_PARAMS.includes(name);
  });
  return kept.length ? `?${kept.join('&')}` : '';
}

function fragmentOf(hash: string): string {
  const raw = hash.replace(/^#/, '');
  try { return decodeURIComponent(raw); } catch { return raw; }
}

/** What to do to the address bar when a page's screen changed from `from` to `to` (node ids).

    `move` says a person asked for it (a row of the sidebar, a tab, a link): that is a new
    history entry, so Back returns to the screen they left. Anything the page did by itself
    (the tab it remembered from last time, a switched-off tab falling back to another) only
    rewrites the current entry.

    - A node with nothing after the page (`aicfg`, `editor`) has no screens: nothing is
      written, and a fragment that means something else there (`/ai-config#<client id>`) is
      never touched.
    - The address already says `to`: nothing. That is Back, Forward or a followed link, where
      the browser moved first and the page followed; pushing again would trap Back.
    - Before a new entry is pushed, the one being left is made to say which screen it was
      (`/console` becomes `/console#tenants`). Without that, Back would land on an address
      with no fragment, which tells the page nothing, and the screen would not change. */
export function urlSteps(at: Place, from: string, to: string, move: boolean): UrlStep[] {
  const rest = restOf(to);
  if (!rest) return [];
  const query = keptQuery(at.search);
  const sameQuery = query === (at.search === '?' ? '' : at.search);
  const url = (screen: string) => `${at.pathname}${query}#${screen}`;
  const here = fragmentOf(at.hash);
  if (here === rest) return sameQuery ? [] : [{ how: 'replace', url: url(rest) }];
  if (!move) return [{ how: 'replace', url: url(rest) }];
  const steps: UrlStep[] = [];
  const left = pageOf(from) === pageOf(to) ? restOf(from) : '';
  if (left && (here !== left || !sameQuery)) steps.push({ how: 'replace', url: url(left) });
  steps.push({ how: 'push', url: url(rest) });
  return steps;
}

/* ---------------- the tree ---------------- */

const n = (id: string, label: string, icon?: string, children?: NavNode[]): NavNode => ({
  id, label, words: `navk.${id.replace(/\//g, '.')}`, ...(icon ? { icon } : {}), ...(children ? { children } : {}),
});

const KB_SECTIONS: NavNode[] = [
  n('workspace/kb/overview', 'kba.tab.overview'),
  n('workspace/kb/documents', 'kba.tab.documents'),
  n('workspace/kb/import', 'kba.tab.import'),
  n('workspace/kb/chunks', 'kba.chunks'),
  n('workspace/kb/retrieval', 'pg.tab.retrieval'),
  n('workspace/kb/duplicates', 'kba.tab.duplicates'),
  n('workspace/kb/activity', 'kba.tab.activity'),
  n('workspace/kb/ask', 'kb.ask.section'),
  n('workspace/kb/maint', 'tkb.tab.maint'),
];

/** The workspace's tabs, in the order the page has always shown them. `ai` (which provider
    key a workspace runs on) is the operator's alone; see `app/workspace/page.tsx`. */
function workspaceNodes(operator: boolean): NavNode[] {
  return [
    n('workspace/kb', 'tab.kb', '📚', KB_SECTIONS),
    n('workspace/analyze', 'tab.analyze', '🎧'),
    n('workspace/bulk', 'bk.tab', '📦'),
    n('workspace/rubric', 'tab.scoring', '🎯'),
    n('workspace/crm', 'crm.forms.tab', '📋'),
    n('workspace/sentiment', 'snt.tab', '💬'),
    n('workspace/transcription', 'tr.heading', '🎙'),
    ...(operator ? [n('workspace/ai', 'ai.tab', '🔑')] : []),
    n('workspace/health', 'cur.tab', '🩺'),
    n('workspace/bot', 'tab.bot', '🤖'),
    n('workspace/history', 'tab.history', '🗂'),
  ];
}

const ACCOUNT_NODES: NavNode[] = [
  n('account/analyse', 'tab.analyze', '🎧'),
  n('account/tts', 'tab.tts', '🗣'),
  n('account/convert', 'tab.convert', '🎚'),
  n('account/history', 'tab.history', '🗂'),
  n('account/rubric', 'tab.scoring', '🎯'),
  n('account/profile', 'ac.tab.profile', '👤'),
];

const PLATFORM_NODES: NavNode[] = [
  n('console', 'nav.console', '🛠', [
    n('console/tenants', 'adm.tenants'),
    n('console/health', 'adm.health'),
    n('console/users', 'pb.users'),
    n('console/embeddings', 'adm.embeddings'),
    n('console/anon', 'adm.anon'),
    n('console/storage', 'pb.storage'),
    n('console/defrubric', 'pb.defrubric'),
    n('console/defcrm', 'crm.def.tab'),
    n('console/defbot', 'pb.defbot'),
    n('console/ai', 'ai.tab'),
    n('console/integrations', 'adm.integrations'),
    n('console/voices', 'adm.voices'),
    n('console/bot', 'adm.bot'),
  ]),
  n('usage', 'nav.usage', '📊', [
    n('usage/overview', 'usage.tab.overview'),
    n('usage/recordings', 'usage.tab.recordings'),
    n('usage/bot', 'usage.tab.bot'),
    n('usage/calls', 'usage.tab.calls'),
    n('usage/prices', 'um.tab.prices'),
  ]),
  n('aicfg', 'nav.aicfg', '🧩'),
  n('noc', 'nav.noc', '📡', [
    n('noc/live', 'noc.mode.live'),
    n('noc/history', 'noc.mode.history'),
  ]),
];

const TOOL_NODES: NavNode[] = [
  n('home', 'nav.public', '🌐', [
    n('home/tts', 'tab.tts'),
    n('home/stt', 'tab.stt'),
    n('home/sentiment', 'tab.sentiment'),
    n('home/convert', 'tab.convert'),
  ]),
  n('editor', 'nav.editor', '✂️'),
];

/** The sidebar for one browser tab's sessions, top to bottom in the order of how often each
    part is reached for: the workspace (or the account), then the operator's platform pages,
    then the tools everybody has.

    A workspace token wins over an admin token for the workspace section, exactly as the page
    itself decides it: a superadmin who deliberately signed into a workspace is that
    workspace's user there, so the operator-only tab is not offered. */
export function buildNav(who: Who): NavSection[] {
  const out: NavSection[] = [];
  if (who.tenant) out.push({ id: 'workspace', label: 'nav.workspace', nodes: workspaceNodes(false) });
  else if (who.admin) out.push({ id: 'workspace', label: 'nav.kb', nodes: workspaceNodes(true) });
  if (who.user) out.push({ id: 'account', label: 'nav.account', nodes: ACCOUNT_NODES });
  if (who.admin) out.push({ id: 'platform', label: 'nav.sec.platform', nodes: PLATFORM_NODES });
  out.push({ id: 'tools', label: 'nav.sec.tools', nodes: TOOL_NODES });
  return out;
}

/** Every session at once: the whole map. For tests and for checking the dictionaries. */
export const FULL_NAV: NavSection[] = [
  { id: 'workspace', label: 'nav.kb', nodes: workspaceNodes(true) },
  { id: 'account', label: 'nav.account', nodes: ACCOUNT_NODES },
  { id: 'platform', label: 'nav.sec.platform', nodes: PLATFORM_NODES },
  { id: 'tools', label: 'nav.sec.tools', nodes: TOOL_NODES },
];

/** Drop the nodes a page says are not there right now (a feature the operator switched off,
    a section only an owner has), with everything under them. */
export function withoutNodes(sections: NavSection[], hide: readonly string[]): NavSection[] {
  if (!hide.length) return sections;
  const gone = (id: string) => hide.some(h => isUnder(id, h));
  const prune = (nodes: NavNode[]): NavNode[] => nodes
    .filter(x => !gone(x.id))
    .map(x => (x.children ? { ...x, children: prune(x.children) } : x));
  return sections
    .map(s => ({ ...s, nodes: prune(s.nodes) }))
    .filter(s => s.nodes.length > 0);
}

/* ---------------- what the pages have learned about this session ---------------- */

/* Some rows depend on a fact only one page learns: the workspace page learns that this member
   may not configure the workspace (no "Ask the KB"), the account page which screens the
   operator switched off, the public page that the server has no converter. Each tells the
   frame (`<Shell hide>`), and the frame used to apply it on that page only: on every other
   page the rows were back. So the frame now keeps what each page said, for the length of the
   session, and leaves all of it out everywhere. */

/** What is kept (sessionStorage): the lists by page, and whose session they are about. */
export interface HiddenStore { sig: string; by: Record<string, string[]> }

/** A short fingerprint of a session, to tell "the same session" from "another one" without
    writing its tokens anywhere new. Not a secret, and nothing can be recovered from it. */
export function sessionSig(tokens: ReadonlyArray<string>): string {
  let h = 0x811c9dc5;
  for (const ch of tokens.join('\n')) {
    h ^= ch.codePointAt(0) || 0;
    h = Math.imul(h, 0x01000193);
  }
  return (h >>> 0).toString(36);
}

/** Read what was kept. `stored` is whatever came out of storage: anything, or nothing. What
    was learned about ANOTHER session is dropped whole (the next person to sign in on this tab
    is not the last one), and a page can only have hidden rows of its own. */
export function hiddenStore(stored: unknown, sig: string): HiddenStore {
  const by: Record<string, string[]> = {};
  const was = stored && typeof stored === 'object' ? stored as Partial<HiddenStore> : null;
  if (was && was.sig === sig && was.by && typeof was.by === 'object') {
    for (const [page, list] of Object.entries(was.by)) {
      if (!Array.isArray(list)) continue;
      const own = list.filter((id): id is string => typeof id === 'string' && pageOf(id) === page && id !== page);
      if (own.length) by[page] = own;
    }
  }
  return { sig, by };
}

/** Every row to leave out while `page` is open. `own` is what this page says NOW; undefined
    means it does not know yet (its facts arrive after it mounts), and then what it said the
    last time stands, so the rows do not flash back for a moment on every load. */
export function hiddenOn(store: HiddenStore, page: string | undefined, own: ReadonlyArray<string> | undefined): string[] {
  const all = new Set<string>(own || []);
  for (const [p, list] of Object.entries(store.by)) {
    if (p !== page || own === undefined) list.forEach(id => all.add(id));
  }
  return [...all].sort();
}

/** The store after `page` said `own`. The same object when nothing changed. */
export function hiddenAfter(store: HiddenStore, page: string, own: ReadonlyArray<string>): HiddenStore {
  const next = [...new Set(own)].filter(id => pageOf(id) === page && id !== page).sort();
  const was = store.by[page] || [];
  if (was.length === next.length && was.every((id, i) => id === next[i])) return store;
  const by = { ...store.by };
  if (next.length) by[page] = next; else delete by[page];
  return { sig: store.sig, by };
}

export interface Crumb { id: string; label: string }

/** The way to a node, outermost first: its section, then every node down to it. Empty when
    the id is not in this tree (a page the sidebar does not list, or a hidden node). */
export function trailOf(sections: NavSection[], id: string): Crumb[] {
  const walk = (nodes: NavNode[], path: Crumb[]): Crumb[] | null => {
    for (const x of nodes) {
      const here = [...path, { id: x.id, label: x.label }];
      if (x.id === id) return here;
      if (x.children && isUnder(id, x.id)) {
        const deeper = walk(x.children, here);
        if (deeper) return deeper;
      }
    }
    return null;
  };
  for (const s of sections) {
    const found = walk(s.nodes, [{ id: s.id, label: s.label }]);
    if (found) return found;
  }
  return [];
}

/** The ids that must be open for `id` to be on screen: every node above it. */
export function ancestorsOf(sections: NavSection[], id: string): string[] {
  return trailOf(sections, id).slice(1, -1).map(c => c.id);
}

/** The address, after the page has had its say about a fragment (when it opened, or when the
    fragment changed under it) and is showing `active`. `urlSteps` covers every time the
    screen CHANGES; this is for when it did not:

    - The fragment names another screen of this page: the page refused it (a tab that is
      switched off, one that needs a session, `#kb` with no section). The address is made to
      name the screen that is showing, so it cannot be bookmarked as something it is not.
    - No fragment, and it was not a page load: Back onto an entry from before the page had
      any (`/console`). The screen stays, so the entry is given its name. On a page LOAD an
      address without a fragment is left as it was typed: `/` stays `/`.
    - A fragment that is nobody's screen (`/usage#<workspace id>`, a typo) is left alone.

    Always a rewrite of the current entry, never a new one. */
export function settleSteps(at: Place, active: string, onLoad: boolean): UrlStep[] {
  const rest = restOf(active);
  if (!rest) return [];
  const here = fragmentOf(at.hash);
  if (!here && onLoad) return [];
  if (here && here !== rest && !trailOf(FULL_NAV, `${pageOf(active)}/${here}`).length) return [];
  return urlSteps(at, active, active, false);
}

/* ---------------- search ---------------- */

/** A named feature inside a screen. `lib/navFeatures.ts` keeps the list; it is described here
    by its shape so that this file imports nothing. */
export interface FeatureRow {
  /** The screen it is on: a node id. */
  node: string;
  /** An existing i18n key: the feature's visible heading or label on that screen. */
  label: string;
  /** Only the operator is shown it. */
  operator?: boolean;
}

export interface NavHit {
  /** The screen to open: the hit itself, or the screen a feature is on. */
  node: NavNode;
  /** Label keys of what the hit sits under, outermost first. For a screen its own label is
      not in it; for a feature the last one is the screen it is on. */
  trail: string[];
  score: number;
  /** Set when the hit is a feature ON `node`, not the screen. Its `label` is the hit's name. */
  feature?: FeatureRow;
}

const fold = (s: string): string => s.normalize('NFKC').toLowerCase().trim();

/** How well one search word matches one text: its start (3), the start of a word in it (2),
    or the middle of a word (1). 0 = not at all. Every occurrence is looked at and the best
    one counts. A word of one or two letters has to START a word: "ip" means IP address, not
    the middle of "transcription". */
function grade(text: string, term: string): number {
  if (!text) return 0;
  let best = 0;
  for (let at = text.indexOf(term); at >= 0 && best < 3; at = text.indexOf(term, at + 1)) {
    const here = at === 0 ? 3 : /[\s,/&(-]/.test(text[at - 1]) ? 2 : 1;
    if (here > best) best = here;
  }
  return best === 1 && term.length < 3 ? 0 : best;
}

/** The features this session can be offered: those on a screen it has (after `buildNav` and
    the page's own `hide`), and the operator's own only for the operator, who is a superadmin
    NOT signed into a workspace (the same test the workspace page uses). */
export function featuresFor<T extends FeatureRow>(
  sections: NavSection[], who: Who, all: ReadonlyArray<T>,
): T[] {
  const have = new Set<string>();
  const visit = (node: NavNode) => { have.add(node.id); (node.children || []).forEach(visit); };
  sections.forEach(s => s.nodes.forEach(visit));
  const operator = who.admin && !who.tenant;
  return all.filter(f => have.has(f.node) && (!f.operator || operator));
}

/** Find screens by what they are called or by what is on them, and named features inside them.

    `dicts[0]` is the language on screen; the others are searched too, at a lower weight,
    because an operator reading Georgian still types "prices" and a colleague sends the
    English name of a tab. Every word of the query has to match somewhere (the name, the
    feature words, or the names above), so "console users" narrows instead of widening.

    Three ranks, in this order, because a name is what a person types when they know where
    they are going:
      1. screens whose own NAME matches a word of the query;
      2. features whose own name matches one (a feature is never listed for its screen's name
         alone, or "console" would list everything on the console);
      3. screens found only by their feature words or by the names above them.
    Inside a rank a match at the start of a word outranks one in the middle of it, and ties
    keep the order of the sidebar (of `features`, for features).

    `features` must already be the ones this session has (`featuresFor`). A feature on a
    screen that is not in `sections`, one with no name in the language on screen, and one
    called exactly what its screen is called are left out. */
export function searchNav(
  sections: NavSection[], query: string, dicts: ReadonlyArray<Record<string, string>>, limit = 12,
  features: ReadonlyArray<FeatureRow> = [],
): NavHit[] {
  const terms = fold(query).split(/\s+/).filter(Boolean);
  if (!terms.length) return [];
  const say = (dict: Record<string, string>, key?: string): string => (key && dict[key] ? fold(dict[key]) : '');

  /** Every word must match one of the candidate's texts. `named`: one matched its own name. */
  const weigh = (name: string, words: string | undefined, trail: string[]): { total: number; named: boolean } => {
    let total = 0, named = false;
    for (const term of terms) {
      let best = 0, byName = 0;
      dicts.forEach((dict, i) => {
        const own = i === 0 ? 1 : 0.6;                         // the language on screen first
        byName = Math.max(byName, grade(say(dict, name), term) * 30 * own);
        best = Math.max(best, byName,
          grade(say(dict, words), term) * 12 * own,
          ...trail.map(key => grade(say(dict, key), term) * 4 * own));
      });
      if (!best) return { total: 0, named: false };
      if (byName) named = true;
      total += best;
    }
    return { total, named };
  };

  const hits: (NavHit & { rank: number })[] = [];
  const where = new Map<string, { node: NavNode; trail: string[] }>();
  const visit = (node: NavNode, trail: string[]) => {
    where.set(node.id, { node, trail });
    const { total, named } = weigh(node.label, node.words, trail);
    if (total) hits.push({ node, trail, score: total, rank: named ? 1 : 3 });
    for (const kid of node.children || []) visit(kid, [...trail, node.label]);
  };
  for (const s of sections) for (const node of s.nodes) visit(node, [s.label]);

  const seen = new Set<string>();
  for (const feature of features) {
    const at = where.get(feature.node);
    const name = dicts[0]?.[feature.label];
    if (!at || !name || fold(name) === say(dicts[0], at.node.label)) continue;
    const key = `${feature.node}\n${fold(name)}`;
    if (seen.has(key)) continue;
    seen.add(key);
    const trail = [...at.trail, at.node.label];
    const { total, named } = weigh(feature.label, undefined, trail);
    if (total && named) hits.push({ node: at.node, trail, score: total, feature, rank: 2 });
  }

  // Array.prototype.sort is stable, so equal hits stay in the order they were found.
  return hits
    .sort((a, b) => a.rank - b.rank || b.score - a.score)
    .slice(0, limit)
    .map(({ rank: _rank, ...hit }) => hit);
}

/** Every i18n key the tree needs (names and feature words), for the dictionary test. */
export function navKeys(sections: NavSection[] = FULL_NAV): { labels: string[]; words: string[] } {
  const labels = new Set<string>(), words = new Set<string>();
  const visit = (node: NavNode) => {
    labels.add(node.label);
    if (node.words) words.add(node.words);
    (node.children || []).forEach(visit);
  };
  for (const s of sections) { labels.add(s.label); s.nodes.forEach(visit); }
  return { labels: [...labels], words: [...words] };
}
