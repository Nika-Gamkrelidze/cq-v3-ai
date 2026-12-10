'use client';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import Header from '@/components/Header';
import { DICT, LANGS, type Lang } from '@/lib/i18n';
import {
  CONTEXTS, ancestorsOf, buildNav, contextFor, featuresFor, hiddenAfter, hiddenOn, hiddenStore, hrefOf,
  isUnder, pageOf, searchNav, sessionSig, settleSteps, trailOf, urlSteps, withoutNodes,
  type FeatureRow, type HiddenStore, type NavNode, type Who,
} from '@/lib/nav';
import { NAV_FEATURES } from '@/lib/navFeatures';
import { SESSION_EVENT, readSession, signOut } from '@/lib/session';
import { takeUserMove, userMove } from '@/lib/useHashNav';
import { useI18n } from '@/lib/useI18n';
import { useTheme } from '@/lib/useTheme';
import s from './Shell.module.css';

/* The frame every page sits in: navigation on the left, the page on the right.
   =========================================================================
   The top bar ran out of room (nine pages for an operator, wrapping to two rows on a tablet)
   and under it each page grew its own strip of tabs, and under the knowledge base's tab a
   third strip of sections. Three rows of pills answered "where am I" three different ways.
   Now there is one list on the left, and a search box over it.

   WHAT THE LIST IS. Groups of screens, and nothing deeper: a group's name is a heading, each
   row under it is a screen. A session with two sides to it (the operator: the platform, and
   the workspace being worked in) sees one side at a time and a switch between them, so the
   list is about twenty rows where it used to be forty-five. The switch follows the screen;
   flipping it by hand only changes what is listed, until the next move.

   WHO GETS WHICH FRAME. A visitor with no session keeps the top bar (`Header`): three links
   do not need a sidebar, and the public page should stay a page, not an application. Anyone
   signed in gets the sidebar. Both are in the markup and `html[data-nav]` decides which is
   painted. That attribute is stamped by the inline script in `app/layout.tsx` BEFORE first
   paint, from the same three session keys `readSession()` reads, so a signed-in page never
   draws the top bar first and then jumps a column to the right.

   THE FRAME FOLLOWS THE SESSION, by itself. It reads the session again after every render of
   its page and whenever a token is stored or dropped (`SESSION_EVENT`, lib/session.ts), and
   stamps `data-nav` before the next paint. So a sign-in at a gate brings the sidebar, and a
   session the server refused takes it away, with no page load and without the page having to
   remount this component (the pages used to, with a `key`, and the two places that forgot
   showed a sign-in form beside a full sidebar).

   SAME PAGE, NO RELOAD. Every row is a real link (`hrefOf`), so middle-click and "open in a
   new tab" work and a row on another page is an ordinary navigation. A row on the page that
   is already open is handed to that page instead (`onNavigate`): its panels stay mounted, a
   half-typed form and a recording loaded in the workbench survive, as they did when the tab
   strip was on the page. The window goes back to the top, as it would on a new page.

   THE ADDRESS FOLLOWS THE SCREEN. A page tells this frame where it is (`active`) and the frame
   writes that into the fragment whenever it changes, whoever changed it: a row here, a tab or
   a link inside the page, or the page itself. So a reload, a bookmark and a copied link open
   the screen that was showing. A person's move is a new history entry (Back returns to the
   screen they left; the browser's `hashchange` takes the page there, nothing is loaded); the
   page's own choice rewrites the current entry. Which of the two it was is said by whoever
   handled the click (`userMove` in lib/useHashNav.ts); the arithmetic is `urlSteps` in
   lib/nav.ts. Pages never write the fragment themselves.

   FEATURES IN THE SEARCH. The box also finds named things INSIDE a screen
   (`lib/navFeatures.ts`): picking one opens its screen and scrolls to the heading with that
   name. The heading is found by its text, in any of the three languages, so no page carries an
   anchor for this and a feature that is not on screen for this person is simply not scrolled
   to. On another page the name travels in `sessionStorage` and is used once.

   ROWS A PAGE TOOK OUT stay out on every page (`hide`, and "what the pages have learned" in
   lib/nav.ts): kept in `sessionStorage` for this session only.

   THE DRAWER. On a narrow screen, or when folded by choice, the sidebar is drawn OVER the page.
   While it is open the page behind cannot be reached or scrolled, focus starts inside it and
   goes back to the button that opened it, and `html[data-drawer]` tells a page with keyboard
   shortcuts of its own (the audio editor) that the keys are not for it. None of that applies
   to the sidebar standing beside the page.

   The tree itself (what exists, in what order, for whom) is `lib/nav.ts`. Nothing about
   which screens exist is decided in this file. */

interface ShellProps {
  /** The small label beside the logo ("Console", "Tenant", "Voice AI"). */
  tag?: string;
  /** This page's root in the nav tree (`workspace`, `console`, …). Rows under it are handed
      to `onNavigate` instead of being followed. */
  page?: string;
  /** Where the page is now, as a node id (`workspace/kb/import`). '' = nowhere in the tree. */
  active?: string;
  /** A row on this page was picked. Receives the node id. */
  onNavigate?: (id: string) => void;
  /** Rows of THIS page that are not available (with everything under them). Leave it out
      until the page knows (its facts arrive after it mounts): what it said the last time then
      stands. Once given it is remembered for the session and applied on every page. Pass a
      stable array (a constant or a memo). */
  hide?: readonly string[];
  /** Page context for the bar above the content: the operator's workspace picker. */
  context?: React.ReactNode;
  children: React.ReactNode;
}

const SHUT_KEY = 'cq_nav_shut';       // the groups a person closed by hand, kept across pages
const CTX_KEY = 'cq_nav_ctx';         // the side (platform / workspace) last looked at
const FOLD_KEY = 'cq_side';           // '0' = the sidebar is folded away on a wide screen
const SCROLL_KEY = 'cq_nav_scroll';   // the tree's scroll position, kept across page loads
const HIDE_KEY = 'cq_nav_hide';       // rows the pages took out for this session (lib/nav.ts)
const FIND_KEY = 'cq_nav_find';       // a feature picked on another page: what to scroll to on arrival
const FIND_FRESH_MS = 20000;          // older than this, the page load it was meant for never happened
const SEEK_EVERY_MS = 160;
const SEEK_TRIES = 20;                // about three seconds: panels fetch and draw after they mount
const FOUND_CLASS = 'nav-found';      // Shell.module.css
const NO_HIDE: readonly string[] = [];

/* The page is prerendered at build time, where a layout effect has nothing to lay out. */
const useBeforePaint = typeof window === 'undefined' ? useEffect : useLayoutEffect;

/** True when the sidebar is drawn over the page (a narrow screen, or folded by choice) rather
    than beside it. Asked at the moment it matters: it follows the window, not React state. */
function overlaid(): boolean {
  return document.documentElement.getAttribute('data-side') === 'collapsed'
    || !window.matchMedia('(min-width: 900px)').matches;
}

/* ---------------- finding a feature on the page ---------------- */

/** How good a place for a feature's name an element is, best first: what a section is called
    before what a control in it is called. An element counts for a row when it is one of
    these or sits inside one that holds little else. Anything else comes after them all. */
const RANKS = [
  'h1, h2, h3, h4, h5, h6',
  'legend, summary',
  'label',
  '[class*="title"], [class*="Title"], [class*="head"], [class*="Head"], th, strong, b',
  'button, [role="button"], [role="tab"], a',
];
/** A search box or an icon button has its name in an attribute, not in its text. */
const NAMED = 'input[placeholder], textarea[placeholder], [aria-label]';

const plain = (text: string | null | undefined): string =>
  (text || '').replace(/\s+/g, ' ').trim().replace(/[:：]$/, '').trim().toLowerCase();

/** The element's own words, without those of the elements inside it: a heading that also
    holds an info button or a badge is still called what its text says. */
const ownText = (el: Element): string =>
  plain(Array.from(el.childNodes).filter(n => n.nodeType === 3).map(n => n.textContent).join(' '));

function rankOf(el: HTMLElement, root: HTMLElement): number {
  for (let i = 0; i < RANKS.length; i += 1) {
    const up = el.closest<HTMLElement>(RANKS[i]);
    // "Holds little else": a whole card header with its buttons is not the card's title.
    if (up && root.contains(up) && (up.textContent || '').length <= 240) return i;
  }
  return RANKS.length;
}

/** The closed `<details>` to open so the element shows: [] when it is showing already, null
    when it cannot be shown (it sits in a panel that is not on screen). */
function foldsOver(el: HTMLElement): HTMLDetailsElement[] | null {
  if (el.getClientRects().length) return [];
  const folds: HTMLDetailsElement[] = [];
  for (let up = el.parentElement; up; up = up.parentElement) {
    if (up instanceof HTMLDetailsElement && !up.open) folds.push(up);
  }
  // Hidden for another reason as well: then the outermost fold is not on screen either.
  return folds.length && folds[folds.length - 1].getClientRects().length ? folds : null;
}

interface Found { el: HTMLElement; folds: HTMLDetailsElement[]; rank: number }

/** The element on the page that is CALLED one of `names`: the innermost one whose text is
    exactly the name (a `<span>` beside an info button inside a heading, not the heading and
    not the card), that is showing or only folded away. Of several, the best placed
    (`RANKS`), then the first on the page. A name that is only part of a sentence is not it. */
function findFeature(root: HTMLElement, names: Set<string>): Found | null {
  const so: { far: Found | null } = { far: null };
  const consider = (el: HTMLElement, rank: number) => {
    if (so.far && so.far.rank <= rank) return;                // the first on the page wins a tie
    const folds = foldsOver(el);
    if (folds) so.far = { el, folds, rank };
  };
  // Every piece of text on the page is looked at, twenty times: the cheap tests come first.
  const longest = Math.max(...Array.from(names, name => name.length)) + 8;
  const seen = new Set<Element>();
  const texts = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let node = texts.nextNode(); node; node = texts.nextNode()) {
    const el = node.parentElement;
    const text = node.nodeValue || '';
    if (!el || text.length > longest || seen.has(el) || !text.trim()) continue;
    seen.add(el);
    // Its own words: in one piece, or around an icon or a badge that sits in the middle.
    const named = names.has(plain(text)) || (el.childNodes.length > 1 && names.has(ownText(el)));
    if (named) consider(el, rankOf(el, root));
    if (so.far && so.far.rank === 0) return so.far;           // a heading: nothing is better placed
  }
  if (!so.far) {
    for (const el of Array.from(root.querySelectorAll<HTMLElement>(NAMED))) {
      if (names.has(plain(el.getAttribute('placeholder'))) || names.has(plain(el.getAttribute('aria-label')))) {
        consider(el, RANKS.length + 1);
      }
    }
  }
  return so.far;
}

/** How much of the top of the window the bar above the page covers right now. Both of its
    shapes are marked `data-nav-bar` (the whole bar, and on a small screen the first row
    alone); the one that is not in use has no height. */
function barHeight(root: HTMLElement | null): number {
  let height = 0;
  root?.querySelectorAll<HTMLElement>('[data-nav-bar]').forEach(el => {
    height = Math.max(height, el.getBoundingClientRect().height);
  });
  return height;
}

/** Bring the element under the sticky bar and mark it for a moment. */
function reveal(found: Found, root: HTMLElement | null): void {
  const { el, folds } = found;
  folds.forEach(d => { d.open = true; });
  const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const before = el.style.scrollMarginTop;
  el.style.scrollMarginTop = `${Math.round(barHeight(root) + 20)}px`;
  el.scrollIntoView({ behavior: calm ? 'auto' : 'smooth', block: 'start' });
  el.classList.add(FOUND_CLASS);
  window.setTimeout(() => {
    el.classList.remove(FOUND_CLASS);
    el.style.scrollMarginTop = before;
  }, 2200);
}

/* ---------------- the groups' icons ---------------- */

/* One small line drawing per group, in the text colour. Rows carry none: twenty pictures in a
   column are twenty things to look at, and the emoji they replaced were drawn differently by
   every system. A group is found by its picture and its name; a row by its name. */
const ICONS: Record<string, React.ReactNode> = {
  people: <><circle cx="6" cy="5.5" r="2.3" /><path d="M1.8 13c.4-2.4 2-3.7 4.2-3.7s3.8 1.3 4.2 3.7M10.6 3.5a2.2 2.2 0 0 1 0 4.2M12.2 9.7c1.2.6 1.9 1.7 2.1 3.3" /></>,
  chart: <path d="M2.5 13.5h11M4.5 11V7.5M8 11V3.5M11.5 11V6" />,
  pulse: <path d="M1.5 8.5h3l1.6-4.5 3 8 1.7-3.5h3.7" />,
  spark: <path d="M8 2.2 9.5 6.5 13.8 8 9.5 9.5 8 13.8 6.5 9.5 2.2 8l4.3-1.5z" />,
  chat: <path d="M2.5 3.5h11V11H7.5l-3 2.5V11h-2z" />,
  stack: <path d="M8 2.5 14 5.5 8 8.5 2 5.5zM2.5 8.6 8 11.3l5.5-2.7M2.5 11.2 8 13.9l5.5-2.7" />,
  calls: <path d="M3.3 2.6h2.2l1 2.7-1.4 1a7 7 0 0 0 3.6 3.6l1-1.4 2.7 1v2.2c0 .6-.5 1-1.1 1A9.4 9.4 0 0 1 2.3 3.7c0-.6.4-1.1 1-1.1z" />,
  book: <path d="M3 2.8h7.5a2 2 0 0 1 2 2v8.4H5a2 2 0 0 1-2-2zM3 11.2a2 2 0 0 1 2-2h7.5" />,
  sliders: <><path d="M2.5 4.5h6M11.5 4.5h2M2.5 11.5h2M7.5 11.5h6" /><circle cx="10" cy="4.5" r="1.5" /><circle cx="6" cy="11.5" r="1.5" /></>,
  user: <><circle cx="8" cy="5.5" r="2.6" /><path d="M3 13.5c.5-2.6 2.4-4 5-4s4.5 1.4 5 4" /></>,
  tool: <path d="M10.2 2.6a3.2 3.2 0 0 0-3.4 4.3l-4.2 4.2a1.6 1.6 0 1 0 2.3 2.3l4.2-4.2a3.2 3.2 0 0 0 4.3-3.4l-2 2-1.9-.5-.5-1.9z" />,
};

function GroupIcon({ name }: { name?: string }) {
  const drawing = name ? ICONS[name] : null;
  if (!drawing) return null;
  return (
    <svg className={s.grpIco} viewBox="0 0 16 16" width="15" height="15" aria-hidden
      fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round">
      {drawing}
    </svg>
  );
}

export default function Shell({
  tag, page, active = '', onNavigate, hide, context, children,
}: ShellProps) {
  const { lang, t, setLang } = useI18n();
  const { theme, toggle } = useTheme();

  /* null until read: the page is prerendered at BUILD time, where there is no session, and
     the tree is different for every kind of session. Nothing is listed until it is known. */
  const [ses, setSes] = useState<{ who: Who; sig: string } | null>(null);
  const who = ses ? ses.who : null;
  /** What the pages have said is not available to this session (lib/nav.ts). */
  const [store, setStore] = useState<HiddenStore | null>(null);
  /** Counts the sessions this frame has seen after the first: the visitor's bar reads the
      session once, when it mounts, so it is given a new key to start again. */
  const [epoch, setEpoch] = useState(0);
  const [drawer, setDrawer] = useState(false);
  /** What a person said about a group the current screen is NOT inside: true = closed by
      hand, false = opened by hand. Nothing said: the group's own start (`folded`, lib/nav.ts).
      Kept across pages. */
  const [closed, setClosed] = useState<Record<string, boolean>>({});
  /** Groups closed by hand that the current screen IS inside. Forgotten on the next move, so
      a group never hides the row a person has just navigated to. */
  const [shut, setShut] = useState<Record<string, boolean>>({});
  /** The side picked with the switch, until the next move; and the side last looked at. */
  const [ctxPick, setCtxPick] = useState<string | null>(null);
  const [ctxKept, setCtxKept] = useState<string | null>(null);
  const [q, setQ] = useState('');
  const [sel, setSel] = useState(0);
  const [mac, setMac] = useState(false);

  const sideRef = useRef<HTMLElement | null>(null);
  const treeRef = useRef<HTMLElement | null>(null);
  const searchRef = useRef<HTMLInputElement | null>(null);
  const mainRef = useRef<HTMLDivElement | null>(null);
  const menuRef = useRef<HTMLButtonElement | null>(null);
  /* For the handlers and timers that outlive the render they were made in. */
  const activeRef = useRef(active);
  activeRef.current = active;
  const drawerRef = useRef(drawer);
  drawerRef.current = drawer;
  const qRef = useRef(q);
  qRef.current = q;

  /* ---------------- the session ---------------- */

  const sigRef = useRef<string | null>(null);
  const sync = useCallback(() => {
    const now = readSession();
    const side = !!(now.admin || now.tenant || now.user);
    const root = document.documentElement;
    const frame = side ? 'side' : 'top';
    if (root.getAttribute('data-nav') !== frame) root.setAttribute('data-nav', frame);
    const sig = sessionSig([now.admin, now.tenant, now.user]);
    if (sigRef.current === sig) return;
    if (sigRef.current !== null) setEpoch(n => n + 1);
    sigRef.current = sig;
    // What was learned about another session goes with it.
    let kept: unknown = null;
    try { kept = JSON.parse(sessionStorage.getItem(HIDE_KEY) || 'null'); } catch { /* mangled or blocked: nothing is known */ }
    const known = hiddenStore(kept, sig);
    if (kept && !Object.keys(known.by).length) {
      try { sessionStorage.removeItem(HIDE_KEY); } catch { /* private mode */ }
    }
    setStore(known);
    // Read with the session, before the paint: the side to list on a screen that is in neither.
    try { setCtxKept(localStorage.getItem(CTX_KEY)); } catch { /* blocked storage: the platform first */ }
    setSes({ who: { admin: !!now.admin, tenant: !!now.tenant, user: !!now.user }, sig });
    if (!side) { setDrawer(false); setQ(''); }
  }, []);
  /* After EVERY render, before the paint: three reads of sessionStorage, and nothing is set
     unless the session is another one. A page that drops or stores a token renders again (it
     shows or hides its gate), so this alone follows it; the event is for a writer that does
     not. */
  useBeforePaint(() => { sync(); });
  useEffect(() => {
    window.addEventListener(SESSION_EVENT, sync);
    return () => window.removeEventListener(SESSION_EVENT, sync);
  }, [sync]);

  useEffect(() => {
    setMac(/Mac|iPhone|iPad/.test(navigator.platform || ''));
    try {
      const stored = JSON.parse(localStorage.getItem(SHUT_KEY) || '{}');
      if (stored && typeof stored === 'object') setClosed(stored as Record<string, boolean>);
    } catch { /* blocked or mangled storage: every group starts open */ }
  }, []);

  const signedIn = !!who && (who.admin || who.tenant || who.user);

  /* What this page says is not available is kept for the session, and what every other page
     said is left out here too: a member who may not configure the workspace does not get
     "Ask the KB" back by opening the audio editor. */
  useEffect(() => {
    if (!store || !page || hide === undefined || !signedIn) return;
    const next = hiddenAfter(store, page, hide);
    if (next === store) return;
    try {
      if (Object.keys(next.by).length) sessionStorage.setItem(HIDE_KEY, JSON.stringify(next));
      else sessionStorage.removeItem(HIDE_KEY);
    } catch { /* private mode: it holds for this page, as before */ }
    setStore(next);
  }, [store, page, hide, signedIn]);

  const hidden = useMemo(
    () => (store ? hiddenOn(store, page, hide) : (hide || NO_HIDE)),
    [store, page, hide],
  );
  const sections = useMemo(
    () => (who ? withoutNodes(buildNav(who), hidden) : []),
    [who, hidden],
  );

  const above = useMemo(() => ancestorsOf(sections, active), [sections, active]);
  useEffect(() => { setShut({}); setCtxPick(null); }, [active]);

  /* A group starts open or folded as the map says, stays the way a person left it, and the
     one the current screen is in opens again on arrival. */
  const isOpen = (node: NavNode) => {
    if (above.includes(node.id)) return !shut[node.id];
    const said = closed[node.id];
    return said === undefined ? !node.folded : !said;
  };
  const flip = (node: NavNode) => {
    const id = node.id;
    if (above.includes(id)) { setShut(prev => ({ ...prev, [id]: !prev[id] })); return; }
    const closing = isOpen(node);
    setClosed(prev => {
      const next = { ...prev, [id]: closing };
      try { localStorage.setItem(SHUT_KEY, JSON.stringify(next)); } catch { /* private mode */ }
      return next;
    });
  };

  /* Which side is listed (lib/nav.ts `contextFor`); null for a session with one side. */
  const ctx = useMemo(
    () => contextFor(sections, active, ctxPick, ctxKept),
    [sections, active, ctxPick, ctxKept],
  );
  useEffect(() => {
    if (!ctx || ctx === ctxKept) return;
    try { localStorage.setItem(CTX_KEY, ctx); } catch { /* private mode: it holds for this page */ }
    setCtxKept(ctx);
  }, [ctx, ctxKept]);
  const listed = useMemo(
    () => (ctx ? sections.filter(sec => sec.id === ctx || !(CONTEXTS as readonly string[]).includes(sec.id)) : sections),
    [sections, ctx],
  );

  /* ---------------- the address bar follows the screen ---------------- */

  /* When the screen did NOT change. The effect below writes every change of screen; but a page
     can be asked for a screen and refuse (a tab that is switched off, one that needs a
     session), and Back can land on an entry from before the page had a fragment. Then nothing
     changes and nothing is written, and the address would go on naming a screen that is not
     showing. So a moment after the page opens (or first has a screen: after a sign-in gate),
     and after every change of the fragment, once the page has had its say, the address is
     compared with the screen (`settleSteps`). */
  const settleTimer = useRef(0);
  const settleSoon = useCallback((onLoad: boolean, ms: number) => {
    window.clearTimeout(settleTimer.current);
    settleTimer.current = window.setTimeout(() => {
      const at = activeRef.current;
      if (!page || !at || pageOf(at) !== page) return;
      for (const step of settleSteps(window.location, at, onLoad)) {
        try { history.replaceState(null, '', step.url); } catch { /* a sandboxed frame refuses */ }
      }
    }, ms);
  }, [page]);
  useEffect(() => {
    if (!page) return;
    // Not at once: this listener is registered before the page's, and the page's answer is a
    // state change that has to be rendered before `active` says what it was.
    const onHash = () => settleSoon(false, 80);
    settleSoon(true, 150);
    window.addEventListener('hashchange', onHash);
    return () => { window.clearTimeout(settleTimer.current); window.removeEventListener('hashchange', onHash); };
  }, [page, settleSoon]);

  const seenRef = useRef<string | null>(null);
  useEffect(() => {
    const from = seenRef.current;
    seenRef.current = active;
    if (from === active) return;
    const moved = takeUserMove();
    if (!page || pageOf(active) !== page) return;
    /* Where the page STARTS is not written: the first value comes before the page has read its
       own fragment (a child's effects run ahead of its parent's, and this is the child), and
       writing it would replace the very fragment the page is about to honour. The same when
       the page had no screen until now (a sign-in gate). It is only checked, a moment later.
       From then on, every change is written. */
    if (!from) { settleSoon(true, 150); return; }
    for (const step of urlSteps(window.location, from, active, moved)) {
      try {
        if (step.how === 'push') history.pushState(null, '', step.url);
        else history.replaceState(null, '', step.url);
      } catch { /* a sandboxed frame refuses: the screen has changed all the same */ }
    }
  }, [active, page, settleSoon]);

  /* ---------------- the drawer (narrow screens, or folded by choice) ---------------- */

  /** Where focus goes when the drawer closes: back to the button that opened it, or to the
      page when a row was picked (the row is gone from the screen with the drawer). */
  const afterClose = useRef<'menu' | 'main'>('menu');
  const closeDrawer = useCallback(() => setDrawer(false), []);

  useEffect(() => {
    if (!drawer) return;
    const root = document.documentElement;
    const main = mainRef.current;
    afterClose.current = 'menu';
    /* The page behind: not reachable with Tab or a screen reader, and not scrollable. The
       scrollbar that goes with the scrolling is paid back in padding, or everything on a
       desktop would jump its width to the right. */
    const scrollbar = window.innerWidth - root.clientWidth;
    root.setAttribute('data-drawer', '');
    if (scrollbar > 0) root.style.paddingRight = `${scrollbar}px`;
    if (main) main.inert = true;
    /* Focus starts inside. On a touch screen it is the drawer itself, not the search box: a
       keyboard sliding over half the menu every time it opens is not what was asked for. */
    const touch = window.matchMedia('(hover: none)').matches;
    const focus = window.setTimeout(() => {
      if (sideRef.current?.contains(document.activeElement)) return;      // Ctrl+K put the caret there already
      (touch ? sideRef.current : searchRef.current)?.focus({ preventScroll: true });
    }, 60);                                                               // after it has become visible
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setDrawer(false); };
    // The window grew wide enough for the sidebar to stand beside the page: nothing to close.
    const wide = window.matchMedia('(min-width: 900px)');
    const onWide = () => { if (!overlaid()) setDrawer(false); };
    window.addEventListener('keydown', onKey);
    wide.addEventListener('change', onWide);
    return () => {
      window.clearTimeout(focus);
      window.removeEventListener('keydown', onKey);
      wide.removeEventListener('change', onWide);
      root.removeAttribute('data-drawer');
      root.style.paddingRight = '';
      if (main) main.inert = false;
      // Only now: nothing inside an inert element can take focus.
      (afterClose.current === 'main' ? main : menuRef.current)?.focus({ preventScroll: true });
    };
  }, [drawer]);

  const fold = (folded: boolean) => {
    const root = document.documentElement;
    if (folded) root.setAttribute('data-side', 'collapsed'); else root.removeAttribute('data-side');
    try { localStorage.setItem(FOLD_KEY, folded ? '0' : '1'); } catch { /* private mode */ }
    setDrawer(false);
  };

  /* ---------------- search ---------------- */

  const features = useMemo(
    () => (who ? featuresFor(sections, who, NAV_FEATURES) : []),
    [sections, who],
  );
  const hits = useMemo(() => {
    if (!q.trim()) return [];
    const others = LANGS.filter(l => l !== lang).map(l => DICT[l]);
    return searchNav(sections, q, [DICT[lang], ...others], 12, features);
  }, [q, sections, features, lang]);
  useEffect(() => { setSel(0); }, [q]);

  /* The hit chosen with the arrow keys stays in view. Moved by hand inside the list:
     `scrollIntoView` would scroll every scrollable ancestor, the window included. */
  useEffect(() => {
    const box = treeRef.current;
    const hit = hits.length ? document.getElementById(`side-hit-${sel}`) : null;
    if (!box || !hit) return;
    const b = box.getBoundingClientRect(), r = hit.getBoundingClientRect();
    if (r.top < b.top) box.scrollTop -= b.top - r.top + 6;
    else if (r.bottom > b.bottom) box.scrollTop += r.bottom - b.bottom + 6;
  }, [sel, hits]);

  /* Ctrl+K (Cmd+K on a Mac) from anywhere on the page: the one shortcut, and the reason the
     hint sits in the box. It opens the drawer first when the sidebar is not on screen.
       * `code`, not `key`: with a Georgian or Russian layout the same key types another letter.
       * One modifier per platform: on a Mac Ctrl+K is "delete to the end of the line" in every
         text field, and it must stay that.
       * Not while a dialog is open: the dialog owns the keyboard, and the sidebar is under it. */
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.code !== 'KeyK' || e.altKey || e.shiftKey) return;
      const apple = /Mac|iPhone|iPad/.test(navigator.platform || '');
      if (apple ? !e.metaKey || e.ctrlKey : !e.ctrlKey || e.metaKey) return;
      if (document.documentElement.getAttribute('data-nav') !== 'side') return;
      if (document.querySelector('.cq-modal-bg')) return;
      e.preventDefault();
      const focus = () => { searchRef.current?.focus(); searchRef.current?.select(); };
      // Pinned: at once, so the letters typed right after the shortcut land in the box.
      if (!overlaid()) { focus(); return; }
      // A drawer has to be made visible first: a hidden input cannot take focus.
      setDrawer(true);
      setTimeout(focus, 40);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  /* ---------------- scrolling to a feature ---------------- */

  const seekRef = useRef<number | null>(null);
  /** What is being looked for until it is found or given up on (see the effect below). */
  const wantRef = useRef<{ node: string; label: string } | null>(null);
  const stopSeek = useCallback(() => {
    if (seekRef.current !== null) { window.clearInterval(seekRef.current); seekRef.current = null; }
  }, []);
  useEffect(() => stopSeek, [stopSeek]);

  /** Look for the heading called `label` on the screen `node` and bring it into view. Tried
      for a few seconds, because a panel draws its cards after its data arrives, and only
      while that screen is the one showing: the same words on another screen are not it.
      Matched in all three languages, so it does not matter which one the page has settled on
      by the time the heading appears. Finding nothing is not an error: the screen is open,
      and some features are only there with a ticked row, a saved engine, a picked workspace. */
  const seek = useCallback((node: string, label: string) => {
    stopSeek();
    const names = new Set(LANGS.map(l => plain(DICT[l][label])).filter(Boolean));
    wantRef.current = names.size ? { node, label } : null;
    if (!names.size) return;
    let tries = 0;
    seekRef.current = window.setInterval(() => {
      tries += 1;
      const root = mainRef.current;
      const found = root && isUnder(activeRef.current, node) ? findFeature(root, names) : null;
      if (!found && tries < SEEK_TRIES) return;
      stopSeek();
      wantRef.current = null;
      if (found) reveal(found, root);
    }, SEEK_EVERY_MS);
  }, [stopSeek]);

  /* A feature picked on ANOTHER page: its name came along in sessionStorage. Read once this
     page is showing screens (a sign-in gate has no `active`), then removed, used or not. A
     fresh one meant for a different page is left alone: this page may only be a stop on the
     way there. */
  useEffect(() => {
    if (!page || !active || pageOf(active) !== page) return;
    /* In development React runs a mount's effects twice with a cleanup in between, which stops
       the timer after the name has already been taken out of storage: pick the search up. */
    const unfinished = wantRef.current;
    if (unfinished && seekRef.current === null) seek(unfinished.node, unfinished.label);
    let raw: string | null = null;
    try { raw = sessionStorage.getItem(FIND_KEY); } catch { return; }
    if (!raw) return;
    let want: { node?: unknown; label?: unknown; at?: unknown } = {};
    try { want = JSON.parse(raw) || {}; } catch { /* mangled: stale, below */ }
    const node = typeof want.node === 'string' ? want.node : '';
    const label = typeof want.label === 'string' ? want.label : '';
    const fresh = !!node && !!label && typeof want.at === 'number' && Date.now() - want.at < FIND_FRESH_MS;
    if (fresh && pageOf(node) !== page) return;
    try { sessionStorage.removeItem(FIND_KEY); } catch { /* private mode */ }
    if (fresh) seek(node, label);
  }, [active, page, seek]);

  /* ---------------- going somewhere ---------------- */

  const go = useCallback((id: string, e?: React.MouseEvent, feature?: FeatureRow) => {
    // A new browser tab or window is the browser's business: let the link be a link.
    if (e && (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.button !== 0)) return;
    const searching = !!qRef.current;
    setQ('');
    if (page && onNavigate && pageOf(id) === page) {
      e?.preventDefault();
      // Not a move: the row that is showing, or the group it is in (the page stays where it is).
      const moving = !isUnder(activeRef.current, id);
      if (moving) userMove();                     // a history entry of its own (see the top of the file)
      onNavigate(id);
      // A new screen starts at its top, as a new page would; a feature at its own heading.
      if (feature) seek(id, feature.label);
      else if (moving) window.scrollTo({ top: 0, behavior: 'instant' });
      /* What was clicked is about to leave the screen (a search hit, or the whole drawer), and
         focus must not fall back to <body>, from where Tab starts at the top of the document
         again. A row of the sidebar standing beside the page stays, and keeps the focus. */
      if (drawerRef.current) { afterClose.current = 'main'; setDrawer(false); }
      else if (searching) mainRef.current?.focus({ preventScroll: true });
      return;
    }
    setDrawer(false);
    if (feature) {
      try {
        sessionStorage.setItem(FIND_KEY, JSON.stringify({ node: id, label: feature.label, at: Date.now() }));
      } catch { /* private mode: the screen opens, without the scroll */ }
    }
    if (!e) window.location.href = hrefOf(id);    // picked with the keyboard: there is no link to follow
  }, [page, onNavigate, seek]);

  const onSearchKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); setSel(i => Math.min(i + 1, Math.max(hits.length - 1, 0))); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setSel(i => Math.max(i - 1, 0)); }
    else if (e.key === 'Enter') {
      const hit = hits[sel];
      if (hit) { e.preventDefault(); go(hit.node.id, undefined, hit.feature); }
    } else if (e.key === 'Escape' && q) {
      // The first Escape empties the box; the drawer's own listener closes it on the next.
      e.stopPropagation();
      e.nativeEvent.stopImmediatePropagation();
      setQ('');
    }
  };

  /* ---------------- the tree keeps its place across page loads ---------------- */

  useEffect(() => {
    const el = treeRef.current;
    if (!who || !el) return;
    try { el.scrollTop = Number(sessionStorage.getItem(SCROLL_KEY)) || 0; } catch { /* private mode */ }
    // Then make sure the current row is in view, without moving the PAGE (scrollIntoView
    // would scroll every scrollable ancestor, the window included).
    const row = el.querySelector<HTMLElement>('[aria-current="page"]');
    if (row) {
      const box = el.getBoundingClientRect(), r = row.getBoundingClientRect();
      if (r.top < box.top) el.scrollTop -= box.top - r.top + 8;
      else if (r.bottom > box.bottom) el.scrollTop += r.bottom - box.bottom + 8;
    }
    // Once per session seen, when the rows first exist. Following `active` here would move the
    // tree under the pointer of the person who has just clicked a row in it.
  }, [who]);   // eslint-disable-line react-hooks/exhaustive-deps
  const onTreeScroll = (e: React.UIEvent<HTMLElement>) => {
    if (q) return;                           // the results list is not the tree
    try { sessionStorage.setItem(SCROLL_KEY, String(e.currentTarget.scrollTop)); } catch { /* private mode */ }
  };

  /* ---------------- render ---------------- */

  /* The trail above the page: the group, then the screen. The side is not repeated: the
     switch (or, for everybody else, the only list there is) already says it. */
  const crumbs = useMemo(() => trailOf(sections, active).slice(1), [sections, active]);
  const searching = !!q.trim();

  const row = (node: NavNode) => {
    // A screen with no row of its own (a document's chunks) lights the row it sits under.
    const here = node.id === active || above.includes(node.id);
    return (
      <li key={node.id}>
        <a
          href={hrefOf(node.id)}
          className={`${s.row}${here ? ` ${s.here}` : ''}`}
          aria-current={here ? 'page' : undefined}
          onClick={e => go(node.id, e)}
        >
          <span className={s.text}>{t(node.label)}</span>
        </a>
      </li>
    );
  };

  const group = (node: NavNode) => {
    const rows = (node.children || []).filter(x => !x.hidden);
    if (!rows.length) return null;
    const shown = isOpen(node);
    // A closed group that holds the current screen stands in for it: the mark must not vanish.
    const holds = above.includes(node.id) && !shown;
    return (
      <div key={node.id} className={s.grp}>
        <button
          type="button"
          className={`${s.grpName}${holds ? ` ${s.grpHere}` : ''}`}
          aria-expanded={shown}
          title={t(shown ? 'nav.group.close' : 'nav.group.open', { name: t(node.label) })}
          onClick={() => flip(node)}
        >
          <GroupIcon name={node.icon} />
          <span className={s.text}>{t(node.label)}</span>
          <svg className={`${s.chev}${shown ? ` ${s.chevOpen}` : ''}`} viewBox="0 0 16 16" width="11" height="11" aria-hidden>
            <path d="M6 3.5 10.5 8 6 12.5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </button>
        {shown ? <ul>{rows.map(row)}</ul> : null}
      </div>
    );
  };

  return (
    <>
      {/* The visitor's frame. Not painted for anyone signed in (globals.css). */}
      <Header key={epoch} tag={tag} />

      <div className={s.shell}>
        <aside id="side-nav" ref={sideRef} tabIndex={-1}
          className={`${s.side}${drawer ? ` ${s.open}` : ''}`} aria-label={t('nav.menu')}>
          <div className={s.head}>
            <a className="brand" href="/">
              <img className="brand-logo on-dark" src="/cq-logo-on-dark.png" alt="CommuniQ" />
              <img className="brand-logo on-light" src="/cq-logo.png" alt="CommuniQ" />
              {tag ? <span className="brand-tag">{tag}</span> : null}
            </a>
            <button type="button" className={`${s.btn} ${s.fold}`} onClick={() => fold(true)}
              aria-label={t('nav.fold')} title={t('nav.fold')}>
              <svg viewBox="0 0 16 16" width="15" height="15" aria-hidden>
                <path d="M10 3.5 5.5 8l4.5 4.5M2.5 3v10" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
            <button type="button" className={`${s.btn} ${s.pin}`} onClick={() => fold(false)}
              aria-label={t('nav.pin')} title={t('nav.pin')}>
              <svg viewBox="0 0 16 16" width="15" height="15" aria-hidden>
                <path d="M6 3.5 10.5 8 6 12.5M13.5 3v10" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
            <button type="button" className={`${s.btn} ${s.x}`} onClick={closeDrawer}
              aria-label={t('nav.close')} title={t('nav.close')}>
              <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden>
                <path d="m4 4 8 8M12 4l-8 8" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
              </svg>
            </button>
          </div>

          <div className={s.search}>
            <svg className={s.searchIco} viewBox="0 0 16 16" width="14" height="14" aria-hidden>
              <circle cx="7" cy="7" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.7" />
              <path d="m10.5 10.5 3 3" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
            </svg>
            {/* A combobox over a list: the caret stays in the box and the arrow keys move the
                choice, which a screen reader hears through `aria-activedescendant`. */}
            <input
              ref={searchRef}
              type="search"
              role="combobox"
              aria-expanded={searching && hits.length > 0}
              aria-controls={searching && hits.length ? 'side-hits' : undefined}
              aria-autocomplete="list"
              aria-activedescendant={searching && hits[sel] ? `side-hit-${sel}` : undefined}
              value={q}
              onChange={e => setQ(e.target.value)}
              onKeyDown={onSearchKey}
              placeholder={t('nav.search.ph')}
              aria-label={t('nav.search')}
              title={t('nav.search')}
              autoComplete="off"
              spellCheck={false}
            />
            {q ? null : <kbd className={s.kbd} aria-hidden>{mac ? '⌘K' : 'Ctrl K'}</kbd>}
          </div>

          {/* Two sides, one at a time. Picking one changes what is listed and nothing else. */}
          {ctx && !searching ? (
            <div className={s.ctx} role="group" aria-label={t('nav.ctx')}>
              {sections.filter(sec => (CONTEXTS as readonly string[]).includes(sec.id)).map(sec => (
                <button key={sec.id} type="button" aria-pressed={sec.id === ctx}
                  className={`${s.ctxBtn}${sec.id === ctx ? ` ${s.ctxOn}` : ''}`}
                  onClick={() => setCtxPick(sec.id)}>
                  {t(sec.label)}
                </button>
              ))}
            </div>
          ) : null}

          <nav id="side-tree" className={s.tree} ref={treeRef} onScroll={onTreeScroll}>
            {searching ? (
              hits.length ? (
                <ul id="side-hits" role="listbox" aria-label={t('nav.search')}>
                  {/* A screen, or a feature on one: the same row, and the trail under a feature's
                      name ends with the screen it is on. */}
                  {hits.map((hit, i) => (
                    <li key={hit.feature ? `${hit.node.id}#${hit.feature.label}` : hit.node.id} role="presentation">
                      <a
                        id={`side-hit-${i}`}
                        role="option"
                        aria-selected={i === sel}
                        href={hrefOf(hit.node.id)}
                        className={`${s.hit}${hit.feature ? ` ${s.hitPart}` : ''}${i === sel ? ` ${s.hitSel}` : ''}`}
                        onClick={e => go(hit.node.id, e, hit.feature)}
                        onMouseEnter={() => setSel(i)}
                      >
                        <span className={s.hitName}>{t(hit.feature ? hit.feature.label : hit.node.label)}</span>
                        <span className={s.hitTrail}>{hit.trail.map(k => t(k)).join(' › ')}</span>
                      </a>
                    </li>
                  ))}
                </ul>
              ) : <p className={s.none} role="status">{t('nav.search.none', { q: q.trim() })}</p>
            ) : listed.map(sec => sec.nodes.map(group))}
          </nav>

          <div className={s.foot}>
            <div className="lang-switch" role="group" aria-label={t('nav.lang')}>
              {LANGS.map(l => (
                <button key={l} type="button" className={l === lang ? 'active' : undefined}
                  onClick={() => setLang(l as Lang)}>
                  {l.toUpperCase()}
                </button>
              ))}
            </div>
            <button className="icon-btn" type="button" onClick={toggle}
              aria-label={t('nav.theme')} title={t('nav.theme')}>
              {theme === 'light' ? '☾' : '☀'}
            </button>
            {/* Nothing until the session has been read: "Sign in" must not flash at somebody
                who is signed in. */}
            {!who ? null : signedIn ? (
              <a href="#" className={s.out}
                onClick={e => { e.preventDefault(); signOut(); window.location.href = '/'; }}>
                {t('nav.logout')}
              </a>
            ) : <a href="/account" className={s.out}>{t('nav.signin')}</a>}
          </div>
        </aside>
        <div className={s.scrim} onClick={closeDrawer} aria-hidden />

        {/* Focusable by script only: where focus lands after a pick, so Tab goes on from the
            top of the page that was opened and not from the top of the document. */}
        <div className={s.main} ref={mainRef} tabIndex={-1}>
          {/* One bar on a desktop. With page context on a small screen it comes apart: the
              first row stays stuck to the top, the context scrolls away with the page. */}
          <div className={`${s.top}${context ? ` ${s.split}` : ''}`} data-nav-bar>
            <div className={s.crumbs} data-nav-bar>
              <button type="button" ref={menuRef} className={`${s.btn} ${s.menuBtn}`} onClick={() => setDrawer(true)}
                aria-label={t('nav.menu')} title={t('nav.menu')}
                aria-expanded={drawer} aria-controls="side-nav">
                <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden>
                  <path d="M2.5 4.5h11M2.5 8h11M2.5 11.5h11" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
                </svg>
              </button>
              <ol className={s.trail} aria-label={t('nav.where')}>
                {crumbs.map((c, i) => (
                  <li key={c.id} aria-current={i === crumbs.length - 1 ? 'page' : undefined}>{t(c.label)}</li>
                ))}
              </ol>
            </div>
            {context ? <div className={s.context}>{context}</div> : null}
          </div>
          {children}
        </div>
      </div>
    </>
  );
}
