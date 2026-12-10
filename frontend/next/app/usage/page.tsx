'use client';
import { useCallback, useEffect, useState } from 'react';
import Shell from '@/components/Shell';
import { restOf } from '@/lib/nav';
import { readSession } from '@/lib/session';
import { useHashNav, userMove } from '@/lib/useHashNav';
import { useI18n } from '@/lib/useI18n';
import CallsTab from './CallsTab';
import ConversationsTab from './ConversationsTab';
import FilterBar from './Filters';
import OverviewTab from './OverviewTab';
import PricesTab from './PricesTab';
import RecordingsTab from './RecordingsTab';
import { EMPTY_FILTERS, type Filters, type TabProps } from './types';

/* AI usage, for operators.
   =======================
   Where every AI call the platform makes is accounted for: text models in tokens,
   speech-to-text in tokens or in audio length (ElevenLabs Scribe reports no tokens),
   text-to-speech in characters. Four views over one filter bar — the totals, each recording,
   each chat conversation, and every call — so a figure on the overview can be followed down
   to the calls that make it up without re-choosing the period or the workspace.

   Money comes from the operator's own price list and markup (the Prices tab): every call is
   costed at the price in force when it ran, so a price change never re-prices last month, and
   a call with no price is shown as unpriced rather than free. Superadmin only, like the API.

   The views are rows of the sidebar (`components/Shell.tsx`; the tree is `lib/nav.ts`, and
   `lib/__tests__/nav.test.mts` reads `TABS` below and fails when the two disagree, so keep
   each entry on one line). `/usage#<view>` is how the sidebar opens one from another page. */

const TABS = [
  { key: 'overview', label: 'usage.tab.overview' },
  { key: 'recordings', label: 'usage.tab.recordings' },
  { key: 'bot', label: 'usage.tab.bot' },
  { key: 'calls', label: 'usage.tab.calls' },
  { key: 'prices', label: 'um.tab.prices' },
] as const;
type TabKey = typeof TABS[number]['key'];

const TAB_STORE = 'cq_usage_tab';
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

const isTab = (v: unknown): v is TabKey => TABS.some(x => x.key === v);

export default function UsagePage() {
  const { t } = useI18n();
  const [ready, setReady] = useState(false);
  const [isOperator, setIsOperator] = useState(false);
  const [tab, setTab] = useState<TabKey>('overview');
  const [filters, setFilters] = useState<Filters>(EMPTY_FILTERS);

  // The session, the remembered tab and the hash are only readable in the browser: this page
  // is prerendered at build time. All three are settled in ONE effect, before `ready`, so the
  // first request a tab makes already carries the deep-linked workspace instead of fetching
  // the unfiltered page and then throwing it away.
  useEffect(() => {
    const { role } = readSession();
    // Every workspace's spend side by side: a signed-in tenant or user is sent to their own
    // page rather than shown even the shell of this one. The API refuses them regardless
    // (`require_admin`, pinned by tests/test_usage_superadmin_only.py); this is the screen.
    if (role === 'tenant' || role === 'user') {
      window.location.replace(role === 'tenant' ? '/workspace' : '/account');
      return;
    }
    setIsOperator(role === 'superadmin');
    try {
      const stored = localStorage.getItem(TAB_STORE);
      if (isTab(stored)) setTab(stored);
    } catch { /* storage blocked: start on the overview */ }

    // The AI-setup console links here as /usage#<client_id>. Honoured once, on the overview —
    // the view that answers "what did this workspace spend" — and then removed from the URL,
    // so a reload after clearing the filter does not quietly put it back. What replaces it is
    // the view the link opened: the fragment is the screen (see `useHashNav` below), and the
    // hook that reads it runs straight after this effect, so the view is also remembered.
    const hash = window.location.hash.slice(1);
    if (UUID.test(hash)) {
      setFilters(f => ({ ...f, client_id: hash.toLowerCase() }));
      setTab('overview');
      history.replaceState(null, '', `${window.location.pathname}${window.location.search}#overview`);
    }
    // The console's visitors list links here as /usage?tab=calls&ip=<address>. The address
    // filter is honoured once and removed from the URL, for the same reason as the workspace
    // above; the view moves from the query to the fragment, where it stays true on a reload.
    // A fragment that is already there wins over `?tab=` (the hook below reads it next).
    const params = new URLSearchParams(window.location.search);
    const ip = (params.get('ip') || '').trim();
    const wantTab = params.get('tab');
    if (ip || isTab(wantTab)) {
      if (ip) setFilters(f => ({ ...f, ip }));
      if (isTab(wantTab)) setTab(wantTab);
      params.delete('ip');
      params.delete('tab');
      const rest = params.toString();
      const view = window.location.hash.length > 1 ? window.location.hash : isTab(wantTab) ? `#${wantTab}` : '';
      history.replaceState(null, '', window.location.pathname + (rest ? `?${rest}` : '') + view);
    }
    setReady(true);
  }, []);

  const choose = useCallback((key: TabKey) => {
    setTab(key);
    try { localStorage.setItem(TAB_STORE, key); } catch { /* private mode */ }
  }, []);

  // After the effect above on purpose: `#<workspace id>` is that effect's, and it has already
  // taken it out of the address by the time this one looks. A view's own fragment
  // (`/usage#prices`) stays in the address: the frame keeps it in step with the view, so a
  // reload opens it and Back and Forward arrive here.
  useHashNav(fragment => { if (isTab(fragment)) choose(fragment); });
  /** A row of this page picked in the sidebar: the node id is `usage/<view>`. */
  const onNavigate = useCallback((id: string) => {
    const key = restOf(id);
    if (isTab(key)) choose(key);
  }, [choose]);

  const onFilter = useCallback((patch: Partial<Filters>) => setFilters(f => ({ ...f, ...patch })), []);

  if (!ready) return <Shell tag="Console" page="usage" active={`usage/${tab}`}><main /></Shell>;

  if (!isOperator) {
    return (
      <Shell tag="Console" page="usage">
        <main className="narrow">
          <div className="card">
            <p className="lead">{t('usage.adminonly')}</p>
            <div className="actions">
              <a className="ghost" href="/tenant.html">{t('nav.signin')}</a>
            </div>
          </div>
        </main>
      </Shell>
    );
  }

  const props: TabProps = { filters, onFilter, onPrices: () => { userMove(); choose('prices'); }, t };

  return (
    <Shell tag="Console" page="usage" active={`usage/${tab}`} onNavigate={onNavigate}>
      <main className="console">
        <div style={{ marginBottom: 18 }}>
          <h1 style={{ margin: 0, fontSize: 'clamp(24px,4vw,32px)' }}>{t('usage.title')}</h1>
          <p className="lead">{t('usage.lead')}</p>
        </div>

        {/* The price list is not filtered by period or workspace: it is the whole list. */}
        {tab !== 'prices' ? <FilterBar {...props} /> : null}

        {/* Only the active tab is mounted. Every tab refetches when the shared filters change,
            and a hidden one doing so would multiply the heaviest queries for a view nobody is
            reading; what must survive a tab switch — the filters — lives up here. */}
        <section id="usage-panel">
          {tab === 'overview' ? <OverviewTab {...props} /> : null}
          {tab === 'recordings' ? <RecordingsTab {...props} /> : null}
          {tab === 'bot' ? <ConversationsTab {...props} /> : null}
          {tab === 'calls' ? <CallsTab {...props} /> : null}
          {tab === 'prices' ? <PricesTab t={t} /> : null}
        </section>
      </main>
    </Shell>
  );
}
