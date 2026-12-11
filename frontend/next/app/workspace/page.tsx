'use client';
/* The workspace portal — `tenant.html` → `/workspace`.
   ===================================================
   THIS PAGE IS BOTH CONSOLES.

   The operator's KB console used to be a second implementation of everything below
   (`kb-admin.html`), and the two drifted: the same feature with two behaviours and two sets of
   bugs. They are now one page. A superadmin arrives with an admin token, picks a workspace
   from the header, and every call goes to the CUSTOMER'S OWN route with `X-Act-As-Tenant`
   beside the admin token — so what the operator sees is what the customer sees, by
   construction rather than by discipline.

   The picker grants nothing. It names which workspace an already-authorised operator is
   looking at; every route re-checks the superadmin token server-side, and a tenant's browser
   has no admin token to send in the first place. Calls to `/admin/...` (the workspace list)
   must NOT carry the scope header, or they would present as a tenant and be refused —
   `adminOnlyHeaders()`, exactly `tenant.html`'s `adminOnlyH()`.

   Only the shell lives here: boot, the gate, the picker, the tabs and the 401 funnel. Each tab
   is its own file.

   THE TABS ARE ROWS OF THE SIDEBAR (`components/Shell.tsx`; the tree is `lib/nav.ts`), and so
   are the knowledge base's sections under its row. This page used to stack three rows of
   navigation: the site's bar, eleven tab pills, nine section buttons. `TABS` below is still
   the list of what exists and in which order; `lib/__tests__/nav.test.mts` reads it and fails
   when the sidebar's copy disagrees, so keep each entry on one line. A screen's address is
   `/workspace#<tab>`, or `/workspace#kb/<section>` for a section of the knowledge base. */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Shell from '@/components/Shell';
import { Select } from '@/components/ui/Select';
import { toast } from '@/components/ui/Toast';
import type { WorkbenchHandle } from '@/components/Workbench';
import { movedTo, restOf } from '@/lib/nav';
import { userMove } from '@/lib/useHashNav';
import {
  ApiError, apiGet, apiMessage, apiSend, getActingTenant, readSession, sessionChanged, setActingTenant,
} from '@/lib/session';
import { useI18n } from '@/lib/useI18n';
import { AiTab } from './AiTab';
import { AnalyseTab } from './AnalyseTab';
import { BotTab } from './BotTab';
import { CrmTab } from './CrmTab';
import { makeJson, makeSend, SCOPE, WsContext, type TabName, type Ws } from './ctx';
import { Gate } from './Gate';
import { HealthTab } from './HealthTab';
import { BulkTab } from './BulkTab';
import { HistoryTab } from './HistoryTab';
import { isKbSection, KbTab, type KbSection } from './KbTab';
import { RubricTab } from './RubricTab';
import { SentimentTab } from './SentimentTab';
import { TranscriptionTab } from './TranscriptionTab';

interface TenantRow { id: string; name: string }
interface LoginReply {
  scope: 'admin' | 'tenant' | 'user';
  token: string;
  role?: string;
  client?: { id: string; name: string; slug: string | null };
}
interface MeReply {
  kind: string;
  role?: string;
  client?: { name: string; slug: string | null };
}

/* Allowlist for `?next=` after an admin sign-in. It is an allowlist and not a redirect because
   the value comes from the URL — anything else is an open redirect wearing a convenience's
   clothes. Both spellings of the console are listed on purpose: this is one of the three places
   MIGRATION.md flags as hardcoding `admin.html`, and they have to move together on the day that
   page becomes `/console`. */
const NEXT_OK = ['admin.html', 'kb-admin.html', '/console'];
/* The console has moved to `/console` in this same tree, so the address moves with it — that is
   the whole point of MIGRATION.md listing the three hardcodings together. The two .html
   spellings stay in the allowlist above only for a `?next=` produced by a page that has not been
   deleted yet. */
const CONSOLE_HREF = '/console';

const TABS: { key: TabName; icon: string; label: string; operatorOnly?: boolean }[] = [
  { key: 'kb', icon: '📚', label: 'tab.kb' },
  { key: 'analyze', icon: '🎧', label: 'tab.analyze' },
  /* Beside the one-call workbench: the same checks over many calls, optionally at the AI
     provider's half-price batch (docs/BULK_ANALYSIS.md). Results land in History. */
  { key: 'bulk', icon: '📦', label: 'bk.tab' },
  { key: 'rubric', icon: '🎯', label: 'tab.scoring' },
  /* Beside the rubric: the other thing a workspace defines once and every analysed call is
     measured against — here, the CRM form the AI fills from the call. */
  { key: 'crm', icon: '📋', label: 'crm.forms.tab' },
  /* Beside the rubric because the rubric now DEPENDS on it: the courtesy dimension is scored
     from the tone analyser this tab configures, so the guidance written here moves a number on
     every scorecard. It also carries the only place in the product that says out loud whether
     the voice half is actually running. */
  { key: 'sentiment', icon: '💬', label: 'snt.tab' },
  /* Its own tab, beside the rubric and the bot, because it is the same KIND of thing: a
     per-workspace AI setting with an inherited default. It sits before them deliberately —
     transcription is upstream of everything else here, and a rubric scored off a misheard word
     is a compliance verdict made of a typo. `tr.heading` is the shared feature string the
     console and the upload panel also use, so the three surfaces are named alike. */
  { key: 'transcription', icon: '🎙', label: 'tr.heading' },
  /* Same KIND of thing again — a per-workspace AI setting with an inherited default — and the
     one underneath all the others: which provider key the text and voice models run on. It
     sits right after transcription so the three settings tabs read as a group. `ai.tab` is the
     shared vocabulary the console's registry uses.
     OPERATOR ONLY since 2026-11-10 (the owner's decision): which provider and whose key a
     workspace spends on is CommuniQ's call, so a workspace's own users never see this tab and
     `/ai/config` refuses them (403) — the superadmin, acting on a workspace, still does. */
  { key: 'ai', icon: '🔑', label: 'ai.tab', operatorOnly: true },
  { key: 'health', icon: '🩺', label: 'cur.tab' },
  { key: 'bot', icon: '🤖', label: 'tab.bot' },
  { key: 'history', icon: '🗂', label: 'tab.history' },
];
const TAB_KEYS = TABS.map(x => x.key);
/** Where the page starts, and where it falls back to. */
const HOME_TAB: TabName = 'analyze';

/** A fragment (or the part of a node id after `workspace/`) as a screen of this page:
    `rubric`, `kb`, `kb/import`. Null for anything else, so another page's fragment or a typo
    changes nothing. */
function parseScreen(rest: string): { tab: TabName; sec?: KbSection } | null {
  // A section that was folded into a neighbour (`kb/overview`) is the neighbour (lib/nav.ts).
  const [head, sub = ''] = restOf(movedTo(`workspace/${rest}`)).split('/');
  if (!TAB_KEYS.includes(head as TabName)) return null;
  if (head === 'kb' && sub) return isKbSection(sub) ? { tab: 'kb', sec: sub } : null;
  return sub ? null : { tab: head as TabName };
}

export default function WorkspacePage() {
  const { t } = useI18n();

  const [boot, setBoot] = useState<'checking' | 'gate' | 'app'>('checking');
  const [notice, setNotice] = useState<React.ReactNode>(null);
  /** Operator mode — an admin token and NO tenant session. A superadmin who deliberately signed
      into a workspace stays that workspace's user, exactly as before. */
  const [operator, setOperator] = useState(false);
  const [role, setRole] = useState('');              // tenant user role (owner|member)
  const [tenants, setTenants] = useState<TenantRow[] | null>(null);
  const [tenantHint, setTenantHint] = useState('');
  const [tid, setTid] = useState('');
  /* Starts on Analyse a call: the first row of the workspace's sidebar (Calls), and what a
     workspace is opened for day to day. It started on the knowledge base until 2026-12-11,
     from when the KB was the first tab of the old tab strip. */
  const [tab, setTab] = useState<TabName>(HOME_TAB);
  /** Which section of the knowledge base is showing. Here, not in `KbTab`, because the
      sidebar chooses it. */
  const [kbSec, setKbSec] = useState<KbSection>('documents');

  /* Switching workspace starts fresh loads while the previous ones are still in flight.
     Whichever lands last wins the DOM, so without this an operator who switches quickly can end
     up reading workspace A's documents under workspace B's name. Every load carries the
     generation it was issued in; a reply from an older one is dropped. */
  const [genState, setGenState] = useState(0);
  const genRef = useRef(0);
  const gen = useCallback(() => genRef.current, []);

  const tidRef = useRef('');
  useEffect(() => { tidRef.current = tid; }, [tid]);

  const wbRef = useRef<WorkbenchHandle | null>(null);

  /** Mirrors the server's `may_configure_workspace`: an operator acting on a workspace has the
      same authority over its settings as the account's own owner. */
  const canConfigure = operator || role === 'owner';
  const ready = !operator || !!tid;

  /* ------------------------------------------------------------------ the 401 funnel */

  const sessionExpired = useCallback(() => {
    try { sessionStorage.removeItem('cq_tenant_token'); } catch { /* private mode */ }
    sessionChanged();     // the sidebar goes with the session (components/Shell.tsx)
    setBoot('gate');
    setNotice(t('session.expired'));
    document.title = 'CommuniQ — ' + t('login.heading');
  }, [t]);

  /** An expired token mid-session: one gate, one message, instead of every feature quietly
      failing in its own way. Every API caller funnels through here. */
  const unauthorized = useCallback(() => {
    // `else if`, deliberately: sessionExpired() clears the tenant token, which would make
    // "am I an operator" flip TRUE inside the SAME call and tear down a still-valid console
    // session too. Both conditions re-read the store on purpose, so the hazard the `else if`
    // guards is the real one and not an artefact of a snapshot taken above.
    if (readSession().tenant) sessionExpired();
    else if (isOperatorNow() && tidRef.current) {
      // An expired admin token must not leave every panel failing in its own way either.
      // Guarded on the selected workspace: a 401 from a call made before one was chosen means
      // that call forgot its scope header — throwing away a perfectly good console session over
      // it would turn one caller's bug into a mystery logout.
      try { sessionStorage.removeItem('cq_admin_token'); } catch { /* private mode */ }
      setActingTenant(null);
      location.replace('/workspace');
    }
  }, [sessionExpired]);

  const funnel = useCallback((e: unknown) => {
    if (e instanceof ApiError && e.status === 401) unauthorized();
  }, [unauthorized]);

  const json = useMemo(() => makeJson(funnel, gen), [funnel, gen]);
  const send = useMemo(() => makeSend(funnel, t), [funnel, t]);

  /* ------------------------------------------------------------------ entering */

  const enterAsOperator = useCallback(async () => {
    setOperator(true);
    setBoot('app');
    document.title = 'CommuniQ — ' + t('nav.kb');

    let list: unknown = null;
    try {
      list = await apiGet<unknown>('/admin/tenants', { scope: 'admin' });
    } catch {
      // null means the request failed. Saying "no workspaces yet" then would be a claim about
      // the customer list made from a request that never reached it.
      setTenants(null);
      setTenantHint(t('err.unavailable'));
      return;
    }
    const rows: TenantRow[] = Array.isArray(list)
      ? (list as TenantRow[])
      : (Array.isArray((list as { tenants?: TenantRow[] }).tenants) ? (list as { tenants: TenantRow[] }).tenants : []);
    if (!rows.length) { setTenants([]); setTenantHint(t('con.tenant.none')); return; }
    setTenants(rows);
    setTenantHint('');

    // Remember the workspace across reloads — an operator working one account should not
    // re-pick it after every refresh. ?tenant= wins, so a shared link opens where it says.
    const wanted = new URLSearchParams(location.search).get('tenant') || getActingTenant();
    const picked = wanted && rows.some(x => String(x.id) === wanted) ? wanted : String(rows[0].id);
    // BEFORE anything mounts that fetches: `setActingTenant` is what puts the workspace on
    // every request, and the workbench starts fetching the moment it appears.
    setActingTenant(picked);
    setTid(picked);
  }, [t]);

  const enter = useCallback((client: MeReply['client'] | LoginReply['client'], r?: string) => {
    setOperator(false);
    setRole(r || '');
    setBoot('app');
    // The workspace's name lives in the document title. The legacy header had a `who` slot
    // beside the brand tag for it; the shared <Header/> has none, and inventing one here would
    // mean editing a phase-1 component every other page also renders.
    if (client) document.title = 'CommuniQ — ' + client.name;
  }, []);

  /* ------------------------------------------------------------------ boot */

  useEffect(() => {
    const s = readSession();
    if (s.tenant) {
      // Freeze the gate while the session check is in flight, so a user with a valid session
      // never sees an interactive sign-in form flash at them.
      setNotice(t('login.checking'));
      apiGet<MeReply>('/auth/me', { scope: SCOPE })
        .then(me => {
          setNotice(null);
          if (me.kind === 'tenant') enter(me.client, me.role);
          else {
            try { sessionStorage.removeItem('cq_tenant_token'); } catch { /* */ }
            sessionChanged();
            setBoot('gate');
          }
        })
        .catch((e: unknown) => {
          setNotice(null);
          const status = e instanceof ApiError ? e.status : 0;
          if (status === 401 || status === 403) {
            try { sessionStorage.removeItem('cq_tenant_token'); } catch { /* */ }
            sessionChanged();
            setBoot('gate');
            return;
          }
          // Network/API down: KEEP the token and offer a retry, rather than signing somebody
          // out over an outage.
          setBoot('gate');
          setNotice(
            <>
              {t('err.unavailable')}{' '}
              <button type="button" className="ghost" onClick={() => location.reload()}>{t('btn.retry')}</button>
            </>,
          );
        });
      return;
    }
    if (s.admin) {
      // A superadmin with a live console session gets the console itself — this page, in
      // operator mode, with a workspace picker — instead of a password prompt for an account
      // they do not have.
      apiGet<MeReply>('/auth/me', { scope: 'admin' })
        .then(me => {
          if (me && me.kind === 'superadmin') return enterAsOperator();
          try { sessionStorage.removeItem('cq_admin_token'); } catch { /* */ }
          sessionChanged();
          setBoot('gate');
          return undefined;
        })
        .catch(() => { setBoot('gate'); });
      return;
    }
    setBoot('gate');
    // Runs once, on mount: this is the session check, not a reaction to anything on screen.
  }, []);   // eslint-disable-line react-hooks/exhaustive-deps

  /* ------------------------------------------------------------------ sign in */

  const login = useCallback(async (username: string, password: string) => {
    setNotice(null);
    let d: LoginReply;
    try {
      d = await apiSend<LoginReply>('POST', '/auth/login', { username, password }, { scope: 'public' });
    } catch (e) {
      throw new Error(e instanceof ApiError && e.status === 401 ? t('login.failed') : apiMessage(e, t));
    }
    if (d.scope === 'admin') {
      try { sessionStorage.setItem('cq_admin_token', d.token); } catch { /* private mode */ }
      const next = new URLSearchParams(location.search).get('next');
      location.href = next && NEXT_OK.includes(next) ? next : CONSOLE_HREF;
      return;
    }
    try { sessionStorage.setItem('cq_tenant_token', d.token); } catch { /* private mode */ }
    sessionChanged();
    enter(d.client, d.role);
    toast(t('toast.welcome') + (d.client ? ', ' + d.client.name : ''), 'ok');
  }, [enter, t]);

  /* ------------------------------------------------------------------ tab plumbing */

  /* A `#ai` bookmark (or a sign-out from operator mode) must not leave a workspace user on a
     tab they have no button for: back to the first one. */
  useEffect(() => {
    if (!operator && TABS.some(x => x.key === tab && x.operatorOnly)) setTab(HOME_TAB);
  }, [operator, tab]);

  /** For the buttons inside the panels ("open the knowledge base"). A person's move: the frame
      gives it a history entry of its own (`userMove`, lib/useHashNav.ts). */
  const showTab = useCallback((next: TabName) => { userMove(); setTab(next); }, []);

  /* The workbench's "edit the rubric" and "edit the forms" are <a href="/workspace#rubric">
     and `#crm` inside components this page does not own, so the hash is the contract. Handled
     BOTH ways: the capture-phase click below keeps it a tab switch rather than a navigation,
     and `hashchange` catches a link followed from anywhere else (or a bookmark). */
  const showScreen = useCallback((rest: string): boolean => {
    const screen = parseScreen(rest);
    if (!screen) return false;
    setTab(screen.tab);
    if (screen.sec) setKbSec(screen.sec);
    return true;
  }, []);
  /** A row of this page picked in the sidebar: the node id is `workspace/<tab>[/<section>]`. */
  const onNavigate = useCallback((id: string) => { showScreen(restOf(id)); }, [showScreen]);

  useEffect(() => {
    const fromHash = () => { showScreen(location.hash.slice(1)); };
    fromHash();
    window.addEventListener('hashchange', fromHash);
    return () => window.removeEventListener('hashchange', fromHash);
  }, [showScreen]);

  /* EVERY link to a tab of this page, not just the rubric's. `hashchange` cannot be the only
     handler for the rest of them: it fires when the fragment CHANGES, so a click on a link to
     the fragment that is already in the bar does nothing at all (a fragment for the KB tab
     names a section too, `#kb/documents`, so a plain `#kb` link is rarely that, but `#crm`
     is). The same click is also a full document load for an operator who arrived at
     `/workspace?tenant=<uuid>`, because the target differs from the current URL outside the
     fragment, and reloading the SPA abandons the recording loaded in the workbench. A path is
     matched before the hash so a `#crm` on some other page stays a navigation.

     The page does not write the address here. The frame does, from the screen that ends up
     showing (`components/Shell.tsx`); `userMove` tells it this was a person's click, so the
     screen gets a history entry and Back returns to the one they left, through the
     `hashchange` listener above. */
  const onAppClick = useCallback((e: React.MouseEvent) => {
    if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;   // a new tab or window, not this one
    const href = (e.target as HTMLElement).closest?.('a[href]')?.getAttribute('href') || '';
    const cut = href.indexOf('#');
    if (cut < 0) return;
    const path = href.slice(0, cut);
    if (path && path !== '/workspace' && path !== location.pathname) return;
    if (!parseScreen(href.slice(cut + 1))) return;
    e.preventDefault();
    userMove();
    showScreen(href.slice(cut + 1));
  }, [showScreen]);

  const openRecording = useCallback((id: string) => {
    userMove();
    setTab('analyze');
    wbRef.current?.open(id);
  }, []);
  const openSummary = useCallback((id: string) => {
    userMove();
    setTab('analyze');
    wbRef.current?.openSummary(id);
  }, []);

  const pickWorkspace = useCallback((next: string) => {
    setActingTenant(next);
    genRef.current += 1;                 // abandon anything still in flight for the old one
    setGenState(genRef.current);
    setTid(next);
  }, []);

  const ws: Ws = useMemo(() => ({
    t, operator, tid, ready, canConfigure, gen, json, send, funnel, unauthorized,
    showTab, openRecording, openSummary,
  }), [t, operator, tid, ready, canConfigure, gen, json, send, funnel, unauthorized,
    showTab, openRecording, openSummary]);

  /* ------------------------------------------------------------------ render */

  /** Rows the sidebar must not offer here: Ask the KB is the owner's and the operator's. */
  const hidden = useMemo(() => (canConfigure ? [] : ['workspace/kb/ask']), [canConfigure]);

  if (boot !== 'app') {
    return (
      <Shell tag="Tenant" page="workspace">
        <main className="console">
          <Gate frozen={boot === 'checking'} notice={notice} onLogin={login} />
        </main>
      </Shell>
    );
  }

  /* Operator only: which workspace this page is showing. It sits in the bar over the page,
     beside "where you are", because it is the other half of that answer. Not rendered at all
     for a customer, who has one workspace and no business seeing a list of the others. */
  const picker = operator ? (
    <>
      <label htmlFor="tenantPick">{t('con.tenant')}</label>
      <Select
        id="tenantPick"
        value={tid}
        onChange={pickWorkspace}
        options={(tenants || []).map(x => ({ value: String(x.id), label: x.name }))}
        ariaLabel={t('con.tenant')}
        style={{ flex: 1, minWidth: 180, maxWidth: 340 }}
      />
      {tenantHint ? <span className="hint" style={{ margin: 0 }}>{tenantHint}</span> : null}
    </>
  ) : null;

  return (
    /* Signing in here does not reload the page. The shell follows the session by itself (it
       hears `sessionChanged()` and reads it again after every render), so it is the SAME
       shell before and after the gate: no `key`, and what was typed in its search box stays.
       Only the TAG differs by mode; the tree is derived from the session. */
    <Shell
      tag={operator ? 'Console' : 'Tenant'}
      page="workspace"
      active={tab === 'kb' ? `workspace/kb/${kbSec}` : `workspace/${tab}`}
      onNavigate={onNavigate}
      hide={hidden}
      context={picker}
    >
      <main className="console" onClickCapture={onAppClick}>
        <WsContext.Provider value={ws}>
          {/* Every panel stays MOUNTED and is hidden with `.panel`, exactly as the legacy DOM
              did it. Each one loads when it becomes visible (and reloads when the workspace
              changes under it), so nothing fetches for a tab nobody has opened — and the
              workbench, which History opens rows into, survives a trip through other tabs. */}
          <section className={`panel${tab === 'kb' ? ' active' : ''}`}><KbTab on={tab === 'kb'} gen={genState} sec={kbSec} onSec={setKbSec} /></section>
          <section className={`panel${tab === 'analyze' ? ' active' : ''}`}><AnalyseTab wbRef={wbRef} /></section>
          <section className={`panel${tab === 'bulk' ? ' active' : ''}`}><BulkTab on={tab === 'bulk'} gen={genState} /></section>
          <section className={`panel${tab === 'rubric' ? ' active' : ''}`}><RubricTab on={tab === 'rubric'} gen={genState} /></section>
          <section className={`panel${tab === 'crm' ? ' active' : ''}`}><CrmTab on={tab === 'crm'} gen={genState} /></section>
          <section className={`panel${tab === 'sentiment' ? ' active' : ''}`}><SentimentTab on={tab === 'sentiment'} gen={genState} /></section>
          <section className={`panel${tab === 'transcription' ? ' active' : ''}`}><TranscriptionTab on={tab === 'transcription'} gen={genState} /></section>
          {operator
            ? <section className={`panel${tab === 'ai' ? ' active' : ''}`}><AiTab on={tab === 'ai'} gen={genState} /></section>
            : null}
          <section className={`panel${tab === 'health' ? ' active' : ''}`}><HealthTab on={tab === 'health'} gen={genState} /></section>
          <section className={`panel${tab === 'bot' ? ' active' : ''}`}><BotTab on={tab === 'bot'} gen={genState} /></section>
          <section className={`panel${tab === 'history' ? ' active' : ''}`}><HistoryTab on={tab === 'history'} gen={genState} /></section>
        </WsContext.Provider>
      </main>
    </Shell>
  );
}

/** Operator mode, read LIVE from the store — see the note in the 401 funnel. */
function isOperatorNow(): boolean {
  const s = readSession();
  return !!s.admin && !s.tenant;
}
