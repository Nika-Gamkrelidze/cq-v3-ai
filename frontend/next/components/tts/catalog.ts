/* The three catalogues behind the speech form, as the form reads them.
   ==================================================================
   `GET /languages`, `GET /voices` and `GET /tts/models` describe what the server offers, not
   what one caller may have, and take no principal at all. Pure, no React: what is here is the
   part of loading them that can be got wrong without anything on screen saying so. */

import type { TtsModel } from './advanced';

export interface Language { code: string; name?: string; note?: string; model?: string }
export interface Voice { voice_id: string; name?: string; category?: string; is_default?: boolean; preview_url?: string }

/* A row the form cannot use is dropped, not shown: a language with no code or a voice with no
   id would be an option that selects `undefined`. Anything that is not a list is "none". */

export function languageRows(list: unknown): Language[] {
  return Array.isArray(list) ? (list as Language[]).filter(l => l && l.code) : [];
}

export function voiceRows(list: unknown): Voice[] {
  return Array.isArray(list) ? (list as Voice[]).filter(v => v && v.voice_id) : [];
}

/** The model list, or NULL when the answer was not a list (the request failed). The two are
    different facts: a failed list is said once as a hint under the Model dropdown, an empty
    one is just a dropdown with Auto alone in it. */
export function modelRows(list: unknown): TtsModel[] | null {
  return Array.isArray(list) ? (list as TtsModel[]).filter(m => m && m.model_id) : null;
}

/** Which language the form opens on.

    A language the person picked themselves comes first and survives a reload of the tab
    (`sessionStorage cq_tts_lang`, one key for both pages). Then, only where `georgianFirst`
    is asked for, Georgian: the product is sold to Georgian call centres and Georgian is what
    it is differentiated on, so an English default made every visitor change the dropdown
    before hearing what we built. Otherwise the first language the server lists. */
export function startLanguage(rows: readonly Language[], remembered: string, georgianFirst: boolean): string {
  const has = (code: string) => rows.some(l => l.code === code);
  if (remembered && has(remembered)) return remembered;
  if (georgianFirst && has('ka')) return 'ka';
  return rows.length ? rows[0].code : '';
}
