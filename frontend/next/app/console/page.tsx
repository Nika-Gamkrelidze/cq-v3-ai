'use client';
import { useCallback, useEffect, useState } from 'react';
import Shell from '@/components/Shell';
import { hrefOf, movedTo, pageOf, restOf } from '@/lib/nav';
import { readSession } from '@/lib/session';
import { useHashNav } from '@/lib/useHashNav';
import { useI18n } from '@/lib/useI18n';
import { SIGN_IN, SessionExpired, adminGet } from './api';
import AiProvidersTab from './AiProvidersTab';
import AnonymousTab from './AnonymousTab';
import BotControlTab from './BotControlTab';
import DefaultBotTab from './DefaultBotTab';
import DefaultCrmTab from './DefaultCrmTab';
import DefaultRubricTab from './DefaultRubricTab';
import EmbeddingsTab from './EmbeddingsTab';
import IntegrationsTab from './IntegrationsTab';
import StorageTab from './StorageTab';
import TenantsTab from './TenantsTab';
import UsersTab from './UsersTab';
import VoicesTab from './VoicesTab';

/* The operator console — `admin.html` → `/console`.
   ================================================
   Nine screens over one credential. Everything here is `/admin/*` and therefore superadmin-only:
   there is no tenant mode on this page and no act-as-tenant header on any of its requests (see
   `api.ts`). Login itself happens on the unified sign-in page; this console is token-gated only.

   WHICH TABS ARE MOUNTED, and why it is not uniform:

     * Eight of them are mounted from the moment the console opens and hidden with `.panel`,
       exactly as the legacy page's ten `<section>`s were. That is what `loadAll()` did — every
       panel's data fetched at boot, in parallel — and it is why switching tabs here is instant
       and why a half-typed form survives a trip to another tab and back.
     * BOT CONTROL, DEFAULT BOT and AI PROVIDERS are mounted only while their tab is open, so
       they fetch on every activation. The legacy comment on the first two says why they were
       kept out of `loadAll()`: those routes ship with a feature of their own, and "a console
       that fails to open because one tab's endpoint is not deployed yet would take the kill
       switch down with it". The registry is the same kind of thing — it arrives with the
       provider feature and a console one deploy ahead of its backend must still open. Unmounting
       on the way out is the same thing the legacy `loadDefBot()` did on the way in — it
       overwrote the form from the server — so nothing is lost that was not already; the
       registry's forms live in modals, which close with the tab anyway.

   `?tab=<key>` opens the console on a tab. The AI setup page links to `?tab=ai` so an operator
   who needs a connection that does not exist yet lands on the table that creates one, not on
   Tenants. It is read once at boot and not written back — the tab list is not a router.

   THE TABS ARE ROWS OF THE SIDEBAR now (`components/Shell.tsx`, the tree in `lib/nav.ts`), not
   a strip on this page: thirteen pills wrapped to three rows on a tablet. `TABS` below is still
   the list of what exists here; `lib/nav.ts` lists the same screens under the groups a person
   looks for them in (Customers, AI, Chat bot, Defaults) and `lib/__tests__/nav.test.mts`
   reads this file and fails when the two disagree, so keep each entry on one line in the
   `{ key: '…', label: '…' }` shape. `/console#<key>` is how the sidebar opens a tab from
   another page.

   THIRTEEN TABS BECAME NINE (2026-12-10), because four of them were a card each and one was
   somewhere else already:
     * Voices and Embeddings are cards of AI PROVIDERS. Both answer the question that screen
       answers ("which provider, which model, which key"): the voice list belongs to the
       text-to-speech connection, and embeddings is a provider with a form of its own.
     * Storage (one number) and Integrations (transcription defaults, analysis instructions,
       the capability test) are one screen, ANALYSIS & STORAGE. The card that only said "the
       keys moved to AI providers" is gone: that screen is two rows up in the same list.
     * Health moved to the monitoring page (`/noc#trends`, "Server load"), which draws the same
       sampler's numbers; two pages called Health and NOC answered one question.
   The old addresses still open the right screen (`MOVED` in lib/nav.ts).

   Re-translation needs no help here. The legacy page listened for `cq:lang` and re-ran six
   render functions by hand, because its tables were built as HTML strings that `applyI18n`
   could not reach; every string on this page goes through `t` during render, so a language
   change re-renders all ten panels for free. */

type TabKey =
  | 'tenants' | 'users' | 'anon' | 'ai' | 'defbot' | 'bot' | 'defrubric' | 'defcrm' | 'analysis';

/* In the order of the sidebar's groups: customers, AI, chat bot, defaults. */
const TABS: { key: TabKey; label: string }[] = [
  { key: 'tenants', label: 'adm.tenants' },
  { key: 'users', label: 'pb.users' },
  { key: 'anon', label: 'nav.s.visitors' },
  { key: 'ai', label: 'ai.tab' },
  { key: 'defbot', label: 'pb.defbot' },
  { key: 'bot', label: 'adm.bot' },
  { key: 'defrubric', label: 'pb.defrubric' },
  { key: 'defcrm', label: 'crm.def.tab' },
  { key: 'analysis', label: 'nav.s.analysis' },
];

const isTab = (v: string): v is TabKey => TABS.some(x => x.key === v);

/** What a tab name in an address means today. A name from before the tabs were folded
    together is the screen its cards are on now (`voices` is `ai`); one that left this page
    (`health`) is answered with the address it went to. */
function placeOf(name: string): { tab: TabKey } | { href: string } | null {
  const id = movedTo(`console/${name}`);
  if (pageOf(id) !== 'console') return { href: hrefOf(id) };
  const key = restOf(id);
  return isTab(key) ? { tab: key } : null;
}

type Phase = 'boot' | 'ready' | 'down';

export default function ConsolePage() {
  const { t } = useI18n();
  const [phase, setPhase] = useState<Phase>('boot');
  const [tab, setTab] = useState<TabKey>('tenants');

  /* The Voices tab's reload counter. A speech connection saved, defaulted or deactivated in
     the AI providers tab may mean the voice list now comes from a different account, so that
     tab bumps this and Voices re-fetches. Owned here because the two tabs never see each
     other. */
  const [voicesEpoch, setVoicesEpoch] = useState(0);

  /* Boot is one probe, not a load: `GET /admin/settings` answers the only two questions that
     decide whether this page can exist at all — is the token still good, and is the API up. The
     panels below fetch their own data, so the response itself is thrown away.

       * no token at all -> the sign-in page, before anything renders;
       * 401             -> `api.ts` has already cleared it and started the same redirect;
       * anything else   -> a visible retry, not a permanently blank page. */
  useEffect(() => {
    if (!readSession().admin) { location.replace(SIGN_IN); return; }
    const want = placeOf(new URLSearchParams(location.search).get('tab') || '');
    if (want && 'href' in want) { location.replace(want.href); return; }
    if (want) setTab(want.tab);
    let live = true;
    adminGet('/admin/settings')
      .then(() => { if (live) setPhase('ready'); })
      .catch(e => {
        if (e instanceof SessionExpired) return;    // already leaving
        if (live) setPhase('down');
      });
    return () => { live = false; };
  }, []);

  /* `/console#users`: how the sidebar opens a tab from another page, what the address says
     while that tab is showing (the frame writes it), and how Back and Forward arrive. A
     fragment wins over `?tab=`, which is read first, above. */
  useHashNav(fragment => {
    const want = placeOf(fragment);
    if (want && 'href' in want) location.replace(want.href);
    else if (want) setTab(want.tab);
  });
  /** A row of this page picked in the sidebar: the node id is `console/<tab>`. */
  const onNavigate = useCallback((id: string) => {
    const key = restOf(id);
    if (isTab(key)) setTab(key);
  }, []);

  if (phase !== 'ready') {
    return (
      <Shell tag="Console" page="console" active={`console/${tab}`}>
        <main className="console">
          {phase === 'down' ? (
            <div className="card" style={{ textAlign: 'center' }}>
              <p>{t('err.unavailable')}</p>
              <button className="primary" type="button" onClick={() => location.reload()}>
                {t('btn.retry')}
              </button>
            </div>
          ) : null}
        </main>
      </Shell>
    );
  }

  return (
    <Shell tag="Console" page="console" active={`console/${tab}`} onNavigate={onNavigate}>
      <main className="console">
        <Panel id="tenants" tab={tab}><TenantsTab /></Panel>
        <Panel id="users" tab={tab}><UsersTab /></Panel>
        {/* Mounted with the console like its neighbours (the limits form loads at boot), but
            told when it is open: its visitors report runs only then. See VisitorsPanel. */}
        <Panel id="anon" tab={tab}><AnonymousTab active={tab === 'anon'} /></Panel>
        {/* The registry is mounted on activation (see the top of the file); the two cards
            under it load with the console, as they did when each was a tab of its own. */}
        <Panel id="ai" tab={tab}>
          {tab === 'ai' ? <AiProvidersTab onVoiceChanged={() => setVoicesEpoch(n => n + 1)} /> : null}
          <VoicesTab epoch={voicesEpoch} />
          <EmbeddingsTab />
        </Panel>
        {/* Mounted on activation — see the note at the top of the file. */}
        <Panel id="defbot" tab={tab}>{tab === 'defbot' ? <DefaultBotTab /> : null}</Panel>
        <Panel id="bot" tab={tab}>{tab === 'bot' ? <BotControlTab /> : null}</Panel>
        <Panel id="defrubric" tab={tab}><DefaultRubricTab /></Panel>
        {/* Mounted on activation, like the bot tabs: its routes ship with the CRM feature, and a
            console one deploy ahead of its backend must still open. */}
        <Panel id="defcrm" tab={tab}>{tab === 'defcrm' ? <DefaultCrmTab /> : null}</Panel>
        <Panel id="analysis" tab={tab}>
          <IntegrationsTab />
          <StorageTab />
        </Panel>
      </main>
    </Shell>
  );
}

/* `.panel` / `.panel.active` is `display:none` / `display:block` plus the fade-in, from
   globals.css. Not React's `hidden`: the class is what carries the animation, and it is what
   the legacy sheet already styles. */
function Panel({ id, tab, children }: { id: TabKey; tab: TabKey; children: React.ReactNode }) {
  return (
    <section
      id={`panel-${id}`}
      className={`panel${tab === id ? ' active' : ''}`}
    >
      {children}
    </section>
  );
}
