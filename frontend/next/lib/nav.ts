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
   change a tab.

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

/* ---------------- search ---------------- */

export interface NavHit {
  node: NavNode;
  /** Label keys of what the node sits under, outermost first (its own label is not in it). */
  trail: string[];
  score: number;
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

/** Find screens by what they are called or by what is on them.

    `dicts[0]` is the language on screen; the others are searched too, at a lower weight,
    because an operator reading Georgian still types "prices" and a colleague sends the
    English name of a tab. Every word of the query has to match somewhere (the name, the
    feature words, or the names above the node), so "console users" narrows instead of
    widening. A name outranks a feature word, which outranks a parent's name, and a match at
    the start of a word outranks one in the middle of it. Ties keep the sidebar's own order. */
export function searchNav(
  sections: NavSection[], query: string, dicts: ReadonlyArray<Record<string, string>>, limit = 12,
): NavHit[] {
  const terms = fold(query).split(/\s+/).filter(Boolean);
  if (!terms.length) return [];
  const say = (dict: Record<string, string>, key?: string): string => (key && dict[key] ? fold(dict[key]) : '');

  const hits: NavHit[] = [];
  const visit = (node: NavNode, trail: string[]) => {
    let total = 0;
    for (const term of terms) {
      let best = 0;
      dicts.forEach((dict, i) => {
        const own = i === 0 ? 1 : 0.6;                       // the language on screen first
        best = Math.max(best,
          grade(say(dict, node.label), term) * 30 * own,
          grade(say(dict, node.words), term) * 12 * own,
          ...trail.map(key => grade(say(dict, key), term) * 4 * own));
      });
      if (!best) { total = 0; break; }
      total += best;
    }
    if (total) hits.push({ node, trail, score: total });
    for (const kid of node.children || []) visit(kid, [...trail, node.label]);
  };
  for (const s of sections) for (const node of s.nodes) visit(node, [s.label]);

  // Array.prototype.sort is stable, so equal scores stay in the order of the sidebar.
  return hits.sort((a, b) => b.score - a.score).slice(0, limit);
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
