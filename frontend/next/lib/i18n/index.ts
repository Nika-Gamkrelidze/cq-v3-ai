/* The dictionary, assembled — and nothing else.
   =============================================
   No string lives in this file. Six page agents and a shared-chrome module each own a slice
   of the dictionary, and they are merged here at import time. Splitting it that way is not
   tidiness: one `i18n.ts` is a file every page has to edit, which under parallel work means
   a merge conflict on every branch and, worse, two people quietly defining the same key with
   different wording. `scripts/check_i18n.py` now fails when two MIGRATED modules claim one
   key, so ownership is checked by machine rather than by review.

   A key that a legacy .html page still needs is COPIED into its module here, not moved out of
   `brand.js`. The checker reports every such pair as shared between the two stacks, and flags
   any pair whose wording has since diverged; the count is meant to fall to zero as the last
   .html files go.

   Module order below decides who wins a collision — but the checker fails before that can
   matter, so it is documentation, not a mechanism to rely on.

   ADDING A MODULE — two steps, and BOTH are checked, because each one alone fails silently:
     1. Declare the blocks as literally `export const en: Dict = { … }`, and the same for `ka`
        and `ru`. `scripts/check_i18n.py` finds them by that exact spelling; the equally valid
        `export const en = { … } satisfies Dict` type-checks, runs identically, and drops the
        module out of the parity and ownership checks with no diagnostic — so the checker now
        fails a module it cannot parse rather than shrugging.
     2. Import it and list it in `MODULES` below. A module that is imported but not listed
        contributes nothing to `DICT`, and `tsc` has no opinion about that; the checker fails
        on both halves. This is the one line that lives outside the module's own file, so it
        is the one that gets lost in a rebase — which is why it is machine-checked and not a
        review item. What the operator sees when it goes missing is raw key names. */

/* WHO OWNS WHICH PREFIX — the whole map, so a port does not have to grep for it.

     chrome.ts              nav. login. session. err. btn. th. tab. rec. drop. lang. role.
                            feat. cap. res. toast. msg. f. tip.
     navWords.ts            navk.          (what is on each screen, for the sidebar's search)
     features/ai.ts         ai.
     features/analysis.ts   an. fc. sn. stt. hist.
     features/bot.ts        bot.
     features/bulkAnalysis.ts   bk.
     features/reports.ts        rep.
     features/convert.ts    cv.
     features/crm.ts        crm.
     features/curation.ts   cur.
     features/editor.ts     ed.
     features/kb.ts         kb. kba. tkb. vis. bulk. imp.
     features/retrieval.ts  retr. pg.
     features/scoring.ts    sc.
     features/sentimentTab.ts   snt.
     features/timeline.ts   tl.
     features/transcription.ts  tr.
     features/tts.ts        tts. quota.
     features/workbench.ts  wb.
     pages/account.ts       ac.            (account.html  -> /account)
     pages/aicfg.ts         aicfg.         (new page      -> /ai-config)
     pages/console.ts       adm. pb. cred. kill. v.   (admin.html -> /console)
     pages/engine.ts        eng.           (the BOT tab's operator-only Answer engine card)
     pages/home.ts          hero.          (index.html    -> /)
     pages/noc.ts           noc.           (new page      -> /noc)
     pages/nocHistory.ts    noch.          (the /noc History view)
     pages/usage.ts         usage.         (new page      -> /usage)
     pages/usageLists.ts    ul.            (the /usage lists and drill-downs)
     pages/usageMoney.ts    um.            (the /usage cost columns and Prices tab)
     pages/workspace.ts     tn. con.       (tenant.html   -> /workspace; since 2026-12-11 the
                                            account page reads some `tn.` keys too, through
                                            the rubric editor and history lists it shares
                                            with the workspace: `components/rubric`,
                                            `components/history`)

   features/ vs pages/ is not a filing preference: a prefix is a FEATURE when more than one
   surface renders it, and a PAGE's when exactly one does. That is why the workbench, the
   timeline and the audio editor are features although one page mounts each today (they are
   components, and `ed.title` and three `wb.` keys are already read from a second page), and
   why the console's five prefixes are a page's although they are five separate tabs.

   The prefix is the unit of ownership, never the individual key: a module that claims `kb.`
   claims all of it. Splitting one prefix across two modules type-checks and passes the
   duplicate check, and then nobody can answer "where does this string live?" without a grep. */

import * as chrome from './chrome';
import * as navWords from './navWords';
import * as ai from './features/ai';
import * as analysis from './features/analysis';
import * as bot from './features/bot';
import * as bulkAnalysis from './features/bulkAnalysis';
import * as reports from './features/reports';
import * as convert from './features/convert';
import * as crm from './features/crm';
import * as curation from './features/curation';
import * as editor from './features/editor';
import * as kb from './features/kb';
import * as retrieval from './features/retrieval';
import * as scoring from './features/scoring';
import * as sentimentTab from './features/sentimentTab';
import * as timeline from './features/timeline';
import * as transcription from './features/transcription';
import * as tts from './features/tts';
import * as workbench from './features/workbench';
import * as account from './pages/account';
import * as aicfg from './pages/aicfg';
import * as consolePage from './pages/console';
import * as copilot from './pages/copilot';
import * as engine from './pages/engine';
import * as home from './pages/home';
import * as noc from './pages/noc';
import * as nocHistory from './pages/nocHistory';
import * as usage from './pages/usage';
import * as usageLists from './pages/usageLists';
import * as usageMoney from './pages/usageMoney';
import * as workspace from './pages/workspace';

export type Lang = 'en' | 'ka' | 'ru';
export const LANGS: Lang[] = ['en', 'ka', 'ru'];

export type Dict = Record<string, string>;

const MODULES: Record<Lang, Dict>[] = [
  chrome, navWords,
  ai, analysis, bot, bulkAnalysis, convert, crm, curation, editor, kb, reports, retrieval, scoring, sentimentTab,
  timeline,
  transcription,
  tts, workbench,
  account, aicfg, consolePage, copilot, engine, home, noc, nocHistory, usage, usageLists, usageMoney,
  workspace,
];

function assemble(lang: Lang): Dict {
  const out: Dict = {};
  for (const m of MODULES) Object.assign(out, m[lang]);
  return out;
}

export const DICT: Record<Lang, Dict> = {
  en: assemble('en'),
  ka: assemble('ka'),
  ru: assemble('ru'),
};

const STORAGE_KEY = 'cq_lang';

/** The language the visitor last chose, shared with the legacy pages through the same key so
    switching language does not reset when crossing between the two stacks.

    The browser fallback matters as much as the stored value: `brand.js` falls back to
    `navigator.language.slice(0,2)`, so a Georgian first-time visitor who has never touched the
    switch gets Georgian on a legacy page. Falling back to English here instead would make the
    app appear to change language as they navigate between the two stacks. */
export function currentLang(): Lang {
  if (typeof window === 'undefined') return 'en';
  try {
    const v = window.localStorage.getItem(STORAGE_KEY) as Lang | null;
    if (v && LANGS.includes(v)) return v;
  } catch { /* private mode */ }
  const nav = (typeof navigator !== 'undefined' ? navigator.language || '' : '').slice(0, 2) as Lang;
  return LANGS.includes(nav) ? nav : 'en';
}

export function setLang(lang: Lang): void {
  try { window.localStorage.setItem(STORAGE_KEY, lang); } catch { /* private mode */ }
  // `lang` on <html> drives hyphenation, font selection and how a screen reader pronounces the
  // page. brand.js sets it; a ported page that did not would leave a Georgian page announcing
  // itself as English.
  document.documentElement.setAttribute('lang', lang);
  // BOTH targets, and neither is redundant. A `CustomEvent` does not bubble unless asked, and
  // brand.js dispatches on `document` with the default (`brand.js:1333`) — so a document
  // dispatch never reaches a window listener and a window dispatch never reaches a document
  // one. Verified in a browser, because the intuition that document events reach window is
  // wrong here and it is exactly the kind of wrong that survives review.
  //
  // So BOTH stacks were deaf to each other: switching language from a ported header left every
  // brand.js widget still on the page (the workbench, the timeline, an open tip) in the old
  // language, and a legacy switch left a ported component in the old one. `useI18n` listens on
  // both for the same reason. Drop the document side when the last legacy script is gone, and
  // not one commit before.
  const ev = () => new CustomEvent('cq:lang', { detail: lang });
  document.dispatchEvent(ev());
  window.dispatchEvent(ev());
}

/** Look up a key. Falls back to English, then to the key itself — a missing translation
    should read as slightly wrong English, never as a blank space where a label belongs. */
export function translate(lang: Lang, key: string, vars?: Record<string, string | number>): string {
  let s = DICT[lang]?.[key] ?? DICT.en[key] ?? key;
  if (vars) {
    for (const [k, v] of Object.entries(vars)) s = s.split(`{${k}}`).join(String(v));
  }
  return s;
}
