'use client';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Header from '@/components/Header';
import { DICT, LANGS, type Lang } from '@/lib/i18n';
import {
  ancestorsOf, buildNav, hrefOf, pageOf, searchNav, trailOf, withoutNodes,
  type NavNode, type Who,
} from '@/lib/nav';
import { readSession, signOut } from '@/lib/session';
import { useI18n } from '@/lib/useI18n';
import { useTheme } from '@/lib/useTheme';
import s from './Shell.module.css';

/* The frame every page sits in: navigation on the left, the page on the right.
   =========================================================================
   The top bar ran out of room (nine pages for an operator, wrapping to two rows on a tablet)
   and under it each page grew its own strip of tabs, and under the knowledge base's tab a
   third strip of sections. Three rows of pills answered "where am I" three different ways.
   Now there is one tree, on the left, for all three levels, and a search box over it.

   WHO GETS WHICH FRAME. A visitor with no session keeps the top bar (`Header`): three links
   do not need a sidebar, and the public page should stay a page, not an application. Anyone
   signed in gets the sidebar. Both are in the markup and `html[data-nav]` decides which is
   painted. That attribute is stamped by the inline script in `app/layout.tsx` BEFORE first
   paint, from the same three session keys `readSession()` reads, so a signed-in page never
   draws the top bar first and then jumps a column to the right. This component stamps it
   again on mount, which is what makes a sign-in that does not reload the page (the account
   page, the workspace gate) switch frames: those pages remount the shell with a `key`,
   exactly as they remounted the header before.

   SAME PAGE, NO RELOAD. Every row is a real link (`hrefOf`), so middle-click and "open in a
   new tab" work and a row on another page is an ordinary navigation. A row on the page that
   is already open is handed to that page instead (`onNavigate`): its panels stay mounted, a
   half-typed form and a recording loaded in the workbench survive, as they did when the tab
   strip was on the page.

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
  /** Node ids that are not available right now (with everything under them). Pass a stable
      array (a constant or a memo): a new one on every render rebuilds the tree every time. */
  hide?: readonly string[];
  /** Page context for the bar above the content: the operator's workspace picker. */
  context?: React.ReactNode;
  children: React.ReactNode;
}

const OPEN_KEY = 'cq_nav_open';       // the groups a person opened by hand, kept across pages
const FOLD_KEY = 'cq_side';           // '0' = the sidebar is folded away on a wide screen
const SCROLL_KEY = 'cq_nav_scroll';   // the tree's scroll position, kept across page loads
const NO_HIDE: readonly string[] = [];

/** True when the sidebar is drawn over the page (a narrow screen, or folded by choice) rather
    than beside it. Asked at the moment it matters: it follows the window, not React state. */
function overlaid(): boolean {
  return document.documentElement.getAttribute('data-side') === 'collapsed'
    || !window.matchMedia('(min-width: 900px)').matches;
}

export default function Shell({
  tag, page, active = '', onNavigate, hide = NO_HIDE, context, children,
}: ShellProps) {
  const { lang, t, setLang } = useI18n();
  const { theme, toggle } = useTheme();

  /* null until mounted: the page is prerendered at BUILD time, where there is no session, and
     the tree is different for every kind of session. Nothing is listed until it is known. */
  const [who, setWho] = useState<Who | null>(null);
  const [drawer, setDrawer] = useState(false);
  /** Groups opened by hand that the current screen is NOT inside. Kept across pages. */
  const [open, setOpen] = useState<Record<string, boolean>>({});
  /** Groups closed by hand that the current screen IS inside. Forgotten on the next move, so
      a group never hides the row a person has just navigated to. */
  const [shut, setShut] = useState<Record<string, boolean>>({});
  const [q, setQ] = useState('');
  const [sel, setSel] = useState(0);
  const [mac, setMac] = useState(false);

  const treeRef = useRef<HTMLElement | null>(null);
  const searchRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    const ses = readSession();
    const next: Who = { admin: !!ses.admin, tenant: !!ses.tenant, user: !!ses.user };
    setWho(next);
    document.documentElement.setAttribute(
      'data-nav', next.admin || next.tenant || next.user ? 'side' : 'top');
    setMac(/Mac|iPhone|iPad/.test(navigator.platform || ''));
    try {
      const stored = JSON.parse(localStorage.getItem(OPEN_KEY) || '{}');
      if (stored && typeof stored === 'object') setOpen(stored as Record<string, boolean>);
    } catch { /* blocked or mangled storage: every group starts closed */ }
  }, []);

  const signedIn = !!who && (who.admin || who.tenant || who.user);
  const sections = useMemo(
    () => (who ? withoutNodes(buildNav(who), hide) : []),
    [who, hide],
  );

  const above = useMemo(() => ancestorsOf(sections, active), [sections, active]);
  useEffect(() => { setShut({}); }, [active]);

  const isOpen = (id: string) => (above.includes(id) ? !shut[id] : !!open[id]);
  const flip = (id: string) => {
    if (above.includes(id)) { setShut(prev => ({ ...prev, [id]: !prev[id] })); return; }
    setOpen(prev => {
      const next = { ...prev, [id]: !prev[id] };
      try { localStorage.setItem(OPEN_KEY, JSON.stringify(next)); } catch { /* private mode */ }
      return next;
    });
  };

  /* ---------------- the drawer (narrow screens, or folded by choice) ---------------- */

  const closeDrawer = useCallback(() => setDrawer(false), []);
  useEffect(() => {
    if (!drawer) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setDrawer(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [drawer]);

  const fold = (folded: boolean) => {
    const root = document.documentElement;
    if (folded) root.setAttribute('data-side', 'collapsed'); else root.removeAttribute('data-side');
    try { localStorage.setItem(FOLD_KEY, folded ? '0' : '1'); } catch { /* private mode */ }
    setDrawer(false);
  };

  /* ---------------- search ---------------- */

  const hits = useMemo(() => {
    if (!q.trim()) return [];
    const others = LANGS.filter(l => l !== lang).map(l => DICT[l]);
    return searchNav(sections, q, [DICT[lang], ...others]);
  }, [q, sections, lang]);
  useEffect(() => { setSel(0); }, [q]);

  /* Ctrl+K (Cmd+K) from anywhere on the page: the one shortcut, and the reason the hint sits
     in the box. It opens the drawer first when the sidebar is not on screen. */
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey || e.key.toLowerCase() !== 'k') return;
      if (document.documentElement.getAttribute('data-nav') !== 'side') return;
      e.preventDefault();
      if (overlaid()) setDrawer(true);
      // After the drawer has been made visible: a hidden input cannot take focus.
      setTimeout(() => { searchRef.current?.focus(); searchRef.current?.select(); }, 40);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  /* ---------------- going somewhere ---------------- */

  const go = useCallback((id: string, e?: React.MouseEvent) => {
    // A new browser tab or window is the browser's business: let the link be a link.
    if (e && (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.button !== 0)) return;
    setQ('');
    setDrawer(false);
    if (page && onNavigate && pageOf(id) === page) {
      e?.preventDefault();
      onNavigate(id);
    } else if (!e) {
      window.location.href = hrefOf(id);     // picked with the keyboard: there is no link to follow
    }
  }, [page, onNavigate]);

  const onSearchKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); setSel(i => Math.min(i + 1, Math.max(hits.length - 1, 0))); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setSel(i => Math.max(i - 1, 0)); }
    else if (e.key === 'Enter') {
      const hit = hits[sel];
      if (hit) { e.preventDefault(); searchRef.current?.blur(); go(hit.node.id); }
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
    // Once per mount, when the rows first exist. Following `active` here would move the tree
    // under the pointer of the person who has just clicked a row in it.
  }, [who]);   // eslint-disable-line react-hooks/exhaustive-deps
  const onTreeScroll = (e: React.UIEvent<HTMLElement>) => {
    if (q) return;                           // the results list is not the tree
    try { sessionStorage.setItem(SCROLL_KEY, String(e.currentTarget.scrollTop)); } catch { /* private mode */ }
  };

  /* ---------------- render ---------------- */

  const crumbs = useMemo(() => trailOf(sections, active), [sections, active]);

  const row = (node: NavNode) => {
    const kids = node.children && node.children.length ? node.children : null;
    const exact = node.id === active;
    const onPath = !exact && above.includes(node.id);
    const shown = !!kids && isOpen(node.id);
    // A closed group that holds the current screen stands in for it: the mark must not vanish.
    const here = exact || (onPath && !shown);
    return (
      <li key={node.id}>
        <div className={`${s.row}${here ? ` ${s.here}` : ''}${onPath ? ` ${s.onPath}` : ''}`}>
          <a
            href={hrefOf(node.id)}
            className={s.link}
            aria-current={exact ? 'page' : undefined}
            onClick={e => {
              // Going to a group's page also opens the group: its tabs are why one goes there.
              if (kids && !shown && !e.ctrlKey && !e.metaKey && !e.shiftKey) flip(node.id);
              go(node.id, e);
            }}
          >
            {node.icon ? <span className={s.ico} aria-hidden>{node.icon}</span> : null}
            <span className={s.text}>{t(node.label)}</span>
          </a>
          {kids ? (
            <button
              type="button"
              className={`${s.twist}${shown ? ` ${s.twistOpen}` : ''}`}
              aria-expanded={shown}
              aria-label={t(shown ? 'nav.group.close' : 'nav.group.open', { name: t(node.label) })}
              onClick={() => flip(node.id)}
            >
              <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden>
                <path d="M6 3.5 10.5 8 6 12.5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
          ) : null}
        </div>
        {shown ? <ul className={s.kids}>{kids!.map(row)}</ul> : null}
      </li>
    );
  };

  return (
    <>
      {/* The visitor's frame. Not painted for anyone signed in (globals.css). */}
      <Header tag={tag} />

      <div className={s.shell}>
        <aside className={`${s.side}${drawer ? ` ${s.open}` : ''}`} aria-label={t('nav.menu')}>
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
            <input
              ref={searchRef}
              type="search"
              value={q}
              onChange={e => setQ(e.target.value)}
              onKeyDown={onSearchKey}
              placeholder={t('nav.search.ph')}
              aria-label={t('nav.search')}
              title={t('nav.search')}
              aria-controls="side-tree"
              autoComplete="off"
              spellCheck={false}
            />
            {q ? null : <kbd className={s.kbd} aria-hidden>{mac ? '⌘K' : 'Ctrl K'}</kbd>}
          </div>

          <nav id="side-tree" className={s.tree} ref={treeRef} onScroll={onTreeScroll}>
            {q.trim() ? (
              hits.length ? (
                <ul>
                  {hits.map((hit, i) => (
                    <li key={hit.node.id}>
                      <a
                        href={hrefOf(hit.node.id)}
                        className={`${s.hit}${i === sel ? ` ${s.hitSel}` : ''}`}
                        onClick={e => go(hit.node.id, e)}
                        onMouseEnter={() => setSel(i)}
                      >
                        <span className={s.hitName}>{t(hit.node.label)}</span>
                        <span className={s.hitTrail}>{hit.trail.map(k => t(k)).join(' › ')}</span>
                      </a>
                    </li>
                  ))}
                </ul>
              ) : <p className={s.none}>{t('nav.search.none', { q: q.trim() })}</p>
            ) : sections.map(sec => (
              <div key={sec.id} className={s.sec}>
                <div className={s.secName}>{t(sec.label)}</div>
                <ul>{sec.nodes.map(row)}</ul>
              </div>
            ))}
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
            {signedIn ? (
              <a href="#" className={s.out}
                onClick={e => { e.preventDefault(); signOut(); window.location.href = '/'; }}>
                {t('nav.logout')}
              </a>
            ) : <a href="/account" className={s.out}>{t('nav.signin')}</a>}
          </div>
        </aside>
        <div className={s.scrim} onClick={closeDrawer} aria-hidden />

        <div className={s.main}>
          <div className={s.crumbs}>
            <button type="button" className={`${s.btn} ${s.menuBtn}`} onClick={() => setDrawer(true)}
              aria-label={t('nav.menu')} title={t('nav.menu')}>
              <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden>
                <path d="M2.5 4.5h11M2.5 8h11M2.5 11.5h11" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
              </svg>
            </button>
            <ol className={s.trail} aria-label={t('nav.where')}>
              {crumbs.map((c, i) => (
                <li key={c.id} aria-current={i === crumbs.length - 1 ? 'page' : undefined}>{t(c.label)}</li>
              ))}
            </ol>
            {context ? <div className={s.context}>{context}</div> : null}
          </div>
          {children}
        </div>
      </div>
    </>
  );
}
