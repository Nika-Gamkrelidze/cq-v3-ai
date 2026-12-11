/* Advanced voice settings: the rules, with no React and no DOM.
   ============================================================
   ONE copy, read by the one text-to-speech form (`./TtsPanel.tsx`) that the public page and
   the account page both mount. It used to be two files that said "mirrored, change both", and
   they had drifted anyway: the argument order of `advCaps`, how much of a model record was
   trusted, and which of them had a `reset`.

   Kept as plain functions so the two things most likely to regress can be tested directly
   (`lib/__tests__/home.test.mts`, `accountTts.test.mts`, `sharedPanels.test.mts`):

     * the STORED blob is sanitised field by field. A stale or hand-edited `cq_tts_adv` must
       never put an out-of-range number into a request: the server 422s every clip, and the
       visitor has no way to see why, because the offending value is in localStorage.
     * the REQUEST carries only the controls the resolved model actually honours. A speed
       remembered from Multilingual v2 sent to Eleven v3 is a field v3 rejects; a `style`
       remembered the same way is silently ignored. Sending only what is on screen is what
       makes "the panel shows what the model takes" true rather than decorative.

   How the pieces fit: the Model dropdown is filled from `GET /tts/models`. The EFFECTIVE model
   is the explicit pick or, on Auto, the one the server resolves to for the selected language
   (the `model` field of `GET /languages`), and only the controls that model honours are
   rendered. Everything sits behind "Customise" because a voice's own settings are the ones its
   creator tuned: until that is ticked the request carries no `voice_settings`, so the default
   clip is exactly what it was before the panel existed. */

/** localStorage key. One per browser, so the public form and the account form remember the
    same panel: a person who tuned a voice signed out finds it tuned after signing in. */
export const ADV_KEY = 'cq_tts_adv';

export interface AdvState {
  /** Whether the <details> is open. A view preference, remembered like the rest. */
  open: boolean;
  /** Explicit model pick; '' means Auto (resolve from the selected language). */
  model: string;
  /** Off means "the voice speaks with the settings its creator chose": nothing is sent. */
  custom: boolean;
  /** v3's three-way stability, already in the 0 / 0.5 / 1 the API takes. */
  preset: number;
  /** Everything else is a percent (0..100) or, for speed, a multiplier. */
  stability: number;
  similarity: number;
  style: number;
  boost: boolean;
  speed: number;
  forcelang: boolean;
}

export const ADV_DEFAULTS: AdvState = {
  open: false, model: '', custom: false, preset: 0.5, stability: 50,
  similarity: 75, style: 0, boost: true, speed: 1, forcelang: true,
};

/** Only the VOICE values: what the "reset" link puts back. The model pick, the Customise
    switch and whether the panel is open are choices the visitor made about this form, not
    settings about a voice. */
export const ADV_VOICE_KEYS = ['preset', 'stability', 'similarity', 'style', 'boost', 'speed', 'forcelang'] as const;

/** What one model accepts, as `GET /tts/models` reports it (`supports`). `language_code` is a
    word, not a boolean: 'enforced' (Flash/Turbo, the only family that honours it and the only
    value that puts the language checkbox on screen), 'rejected' (v3 400s on one) or 'ignored'. */
export interface ModelCaps {
  presets: boolean;
  style: boolean;
  speaker_boost: boolean;
  speed: boolean;
  language_code: string;
}

export interface TtsModel {
  model_id: string;
  name?: string;
  description?: string;
  max_chars?: number;
  languages?: string[];
  /** Partial on purpose: the record comes from a provider's catalogue, and a field a model
      does not list is "no", not a crash. `advCaps` fills the gaps. */
  supports?: Partial<ModelCaps>;
}

/** The v3 family, by id prefix. The presets, the absent speed control and the language_code
    rejection are documented v3 behaviour that the model record does not advertise per model,
    which is why this is a prefix rule and not a field lookup. */
export const isV3 = (id: string | null | undefined): boolean => /^eleven_v3/.test(id || '');

/** A number inside its range, or the default. Never clamped: clamping would silently honour
    a value nobody chose. */
function advNum(v: unknown, lo: number, hi: number, def: number): number {
  const n = Number(v);
  return Number.isFinite(n) && n >= lo && n <= hi ? n : def;
}

/** Read the remembered panel out of a raw localStorage string, sanitising every field.

    Field by field, not merged wholesale: one bad number must not reset the whole panel, and
    must not reach a request either. Never throws: a corrupt blob and a first visit are both
    "the defaults". Takes the raw string so it is testable without a browser. */
export function advLoadFrom(raw: string | null): AdvState {
  const d: AdvState = { ...ADV_DEFAULTS };
  try {
    const s = JSON.parse(raw || 'null') as Partial<Record<keyof AdvState, unknown>> | null;
    if (s && typeof s === 'object') {
      d.open = !!s.open;
      d.custom = !!s.custom;
      d.model = typeof s.model === 'string' ? s.model : '';
      // The preset is snapped, not clamped: v3 rejects anything but 0 / 0.5 / 1 and the
      // segmented control can show nothing else, so a slider value left over from a non-v3
      // model has to land on one of the three.
      const p = advNum(s.preset, 0, 1, 0.5);
      d.preset = p < 0.25 ? 0 : p > 0.75 ? 1 : 0.5;
      d.stability = advNum(s.stability, 0, 100, 50);
      d.similarity = advNum(s.similarity, 0, 100, 75);
      d.style = advNum(s.style, 0, 100, 0);
      d.speed = advNum(s.speed, 0.7, 1.2, 1);
      // Only an explicit `false` is a decision; anything else is "never chose", which is ON.
      d.boost = s.boost !== false;
      d.forcelang = s.forcelang !== false;
    }
  } catch { /* nothing stored, or not JSON: the defaults are the answer */ }
  return d;
}

/** The remembered panel of this browser. A private window with no storage at all is the
    defaults too. Call it after mount: there is no localStorage while a page is prerendered. */
export function advLoad(): AdvState {
  let raw: string | null = null;
  try { raw = localStorage.getItem(ADV_KEY); } catch { /* no storage: the defaults */ }
  return advLoadFrom(raw);
}

export function advSave(adv: AdvState): void {
  try { localStorage.setItem(ADV_KEY, JSON.stringify(adv)); } catch { /* nothing to remember with */ }
}

/** Which model this request will really use: the explicit pick, or what Auto resolves to for
    the selected language.

    `langModel` is `GET /languages`' own `model` field, the API's answer first. The hardcoded
    pair below only covers a `/languages` that predates that field, and mirrors what the server
    has always done for Auto. Georgian must stay on v3 there: Georgian on Multilingual v2 is
    the English-accented fake Georgian this product exists to avoid. */
export function advEffectiveModel(
  pick: string,
  langCode: string,
  langModel: Readonly<Record<string, string>>,
): string {
  if (pick) return pick;
  return langModel[langCode] || (langCode === 'ka' ? 'eleven_v3' : 'eleven_multilingual_v2');
}

/** What the effective model accepts. The list is believed when it describes the model (with
    every field made a real boolean or word, so a record that leaves one out reads as "no").
    Otherwise it falls back to the documented shape of the family: the form still renders the
    right controls for the two models this product actually synthesizes with when the model
    list failed to load or the id is not in it. */
export function advCaps(id: string, models: readonly TtsModel[]): ModelCaps {
  const hit = models.find(m => m && m.model_id === id);
  if (hit && hit.supports) {
    return {
      presets: !!hit.supports.presets,
      style: !!hit.supports.style,
      speaker_boost: !!hit.supports.speaker_boost,
      speed: !!hit.supports.speed,
      language_code: String(hit.supports.language_code ?? ''),
    };
  }
  return isV3(id)
    ? { presets: true, style: false, speaker_boost: true, speed: false, language_code: 'rejected' }
    : { presets: false, style: true, speaker_boost: true, speed: true, language_code: 'ignored' };
}

export interface VoiceSettings {
  stability: number;
  similarity_boost: number;
  style?: number;
  use_speaker_boost?: boolean;
  speed?: number;
}

export interface AdvBody {
  model_id?: string;
  voice_settings?: VoiceSettings;
  enforce_language?: boolean;
}

/** The fields the panel contributes to a `POST /tts` body.

    Slider percentages become 0..1, and ONLY the controls currently on screen are included,
    so a value remembered for another model (say, speed while v3 is in play) is never sent to
    one that rejects it. With "Customise" off nothing the panel owns is sent at all, which is
    what keeps the default clip byte-for-byte the request the form made before the panel
    existed. */
export function advBody(adv: AdvState, caps: ModelCaps): AdvBody {
  const out: AdvBody = {};
  if (adv.model) out.model_id = adv.model;
  if (!adv.custom) return out;              // voice defaults: nothing the panel owns is sent
  const vs: VoiceSettings = {
    stability: caps.presets ? adv.preset : adv.stability / 100,
    similarity_boost: adv.similarity / 100,
  };
  if (caps.style) vs.style = adv.style / 100;
  if (caps.speaker_boost) vs.use_speaker_boost = !!adv.boost;
  if (caps.speed) vs.speed = Math.round(adv.speed * 100) / 100;
  out.voice_settings = vs;
  if (caps.language_code === 'enforced') out.enforce_language = !!adv.forcelang;
  return out;
}

/** The value badge beside a slider: a multiplier for speed, a percentage for everything else. */
export function advFmt(key: string, v: number): string {
  return key === 'speed' ? `${Number(v).toFixed(2)}×` : `${Math.round(v)}%`;
}

/** Reset returns only the VOICE values (`ADV_VOICE_KEYS`). Resetting the rest would move the
    visitor off the model they deliberately picked and fold the panel they deliberately
    opened. */
export function advReset(adv: AdvState): AdvState {
  const voice = Object.fromEntries(ADV_VOICE_KEYS.map(k => [k, ADV_DEFAULTS[k]])) as
    Pick<AdvState, typeof ADV_VOICE_KEYS[number]>;
  return { ...adv, ...voice };
}
