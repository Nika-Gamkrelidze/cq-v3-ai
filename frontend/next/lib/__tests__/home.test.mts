import test from 'node:test';
import assert from 'node:assert/strict';
import {
  ADV_DEFAULTS, advBody, advCaps, advEffectiveModel, advLoadFrom, advReset,
  type AdvState, type ModelCaps,
} from '../../components/tts/advanced.ts';
import { charCount, speechAllowance, speechOver, speechRefusalKey } from '../../components/tts/limits.ts';
import { conversionAllowance } from '../../components/convert/queue.ts';
import {
  clockLength, quotaView, uploadClearlyOver, uploadMinutes, uploadRefusalKey, uploadRefusalVars,
  type LimitsSnapshot,
} from '../../app/home/quota.ts';

/* The public page's pieces of pure logic.
   ======================================
   All of them are things a browser cannot show you going wrong. The speech form and the
   converter are one panel each for this page and the account page now, so their rules are
   imported from `components/tts` and `components/convert`; the allowance banner is still
   this page's own (`app/home/quota.ts`).

   `components/tts/advanced` decides what ends up in a `POST /tts` body. A value that is out
   of range, or that belongs to a different model, produces a 422 whose cause is a number in
   localStorage — invisible from the page, and unreachable without clearing site data.

   `quota` decides which of four sentences the allowance banner shows, and one of them is new:
   `GET /limits` now answers `enabled:false, visitor_identified:false` when the deployment
   cannot tell one anonymous visitor from another, with every `remaining` count zeroed. Reading
   those zeroes as usage is the specific lie this port exists to stop telling. */

/* ----------------------------------------------------- advLoadFrom: sanitising the blob */

test('advLoadFrom: nothing stored is the defaults', () => {
  assert.deepEqual(advLoadFrom(null), ADV_DEFAULTS);
  assert.deepEqual(advLoadFrom(''), ADV_DEFAULTS);
});

test('advLoadFrom: a blob that is not an object is the defaults', () => {
  assert.deepEqual(advLoadFrom('not json at all'), ADV_DEFAULTS);
  assert.deepEqual(advLoadFrom('42'), ADV_DEFAULTS);
  assert.deepEqual(advLoadFrom('"a string"'), ADV_DEFAULTS);
});

test('advLoadFrom: out-of-range numbers fall back per field, they do not clamp', () => {
  // Clamping would silently honour a value nobody chose; the default is the honest answer.
  const s = advLoadFrom(JSON.stringify({ stability: 900, similarity: -3, style: 1e9, speed: 4 }));
  assert.equal(s.stability, 50);
  assert.equal(s.similarity, 75);
  assert.equal(s.style, 0);
  assert.equal(s.speed, 1);
});

test('advLoadFrom: in-range numbers survive, including the edges', () => {
  const s = advLoadFrom(JSON.stringify({ stability: 0, similarity: 100, style: 37, speed: 0.7 }));
  assert.equal(s.stability, 0);
  assert.equal(s.similarity, 100);
  assert.equal(s.style, 37);
  assert.equal(s.speed, 0.7);
});

test('advLoadFrom: the v3 preset is SNAPPED to 0 / 0.5 / 1', () => {
  // ElevenLabs rejects any other value for v3, so a slider position left over from another
  // model has to land on one of the three rather than be sent as-is.
  assert.equal(advLoadFrom(JSON.stringify({ preset: 0.1 })).preset, 0);
  assert.equal(advLoadFrom(JSON.stringify({ preset: 0.4 })).preset, 0.5);
  assert.equal(advLoadFrom(JSON.stringify({ preset: 0.9 })).preset, 1);
  assert.equal(advLoadFrom(JSON.stringify({ preset: 'x' })).preset, 0.5);
});

test('advLoadFrom: the two checkboxes default ON and only an explicit false turns them off', () => {
  assert.equal(advLoadFrom(JSON.stringify({})).boost, true);
  assert.equal(advLoadFrom(JSON.stringify({ boost: false })).boost, false);
  assert.equal(advLoadFrom(JSON.stringify({ boost: 'nonsense' })).boost, true);
  assert.equal(advLoadFrom(JSON.stringify({ forcelang: false })).forcelang, false);
});

test('advLoadFrom: a non-string model is dropped', () => {
  assert.equal(advLoadFrom(JSON.stringify({ model: 17 })).model, '');
  assert.equal(advLoadFrom(JSON.stringify({ model: 'eleven_v3' })).model, 'eleven_v3');
});

/* ------------------------------------------------------ advEffectiveModel: what Auto means */

test('advEffectiveModel: an explicit pick always wins', () => {
  assert.equal(advEffectiveModel('eleven_flash_v2_5', 'ka', { ka: 'eleven_v3' }), 'eleven_flash_v2_5');
});

test('advEffectiveModel: Auto follows the API answer for the language', () => {
  assert.equal(advEffectiveModel('', 'ka', { ka: 'eleven_v3' }), 'eleven_v3');
  assert.equal(advEffectiveModel('', 'en', { en: 'eleven_multilingual_v2' }), 'eleven_multilingual_v2');
});

test('advEffectiveModel: with no API answer, Georgian still resolves to v3', () => {
  // The hardcoded pair only covers a /languages that predates the `model` field, and it must
  // keep the Georgian path on v3 — the whole reason Georgian sounds Georgian.
  assert.equal(advEffectiveModel('', 'ka', {}), 'eleven_v3');
  assert.equal(advEffectiveModel('', 'en', {}), 'eleven_multilingual_v2');
});

/* ------------------------------------------------------------ advCaps: which controls exist */

test('advCaps: the model list is believed when it describes the model', () => {
  const supports: ModelCaps = { presets: false, style: false, speaker_boost: false, speed: true, language_code: 'enforced' };
  assert.deepEqual(advCaps('eleven_flash_v2_5', [{ model_id: 'eleven_flash_v2_5', supports }]), supports);
});

test('advCaps: an unlisted v3 id falls back to the v3 family shape', () => {
  const caps = advCaps('eleven_v3_preview', []);
  assert.equal(caps.presets, true);
  assert.equal(caps.style, false);
  assert.equal(caps.speed, false);
  assert.equal(caps.language_code, 'rejected');
});

test('advCaps: anything else falls back to the multilingual shape', () => {
  const caps = advCaps('eleven_multilingual_v2', []);
  assert.equal(caps.presets, false);
  assert.equal(caps.style, true);
  assert.equal(caps.speed, true);
});

/* ------------------------------------------------------- advBody: what reaches the API */

const V3: ModelCaps = { presets: true, style: false, speaker_boost: true, speed: false, language_code: 'rejected' };
const ML: ModelCaps = { presets: false, style: true, speaker_boost: true, speed: true, language_code: 'ignored' };
const FLASH: ModelCaps = { presets: false, style: true, speaker_boost: true, speed: true, language_code: 'enforced' };

const state = (over: Partial<AdvState> = {}): AdvState => ({ ...ADV_DEFAULTS, ...over });

test('advBody: Customise off sends NOTHING the panel owns', () => {
  // The default clip has to stay byte-for-byte the request this page made before the panel
  // existed — a voice speaks with the settings its creator tuned until someone says otherwise.
  assert.deepEqual(advBody(state({ custom: false }), ML), {});
  assert.deepEqual(advBody(state({ custom: false, model: 'eleven_v3' }), V3), { model_id: 'eleven_v3' });
});

test('advBody: percentages become 0..1', () => {
  const body = advBody(state({ custom: true, stability: 40, similarity: 90, style: 20 }), ML);
  assert.equal(body.voice_settings?.stability, 0.4);
  assert.equal(body.voice_settings?.similarity_boost, 0.9);
  assert.equal(body.voice_settings?.style, 0.2);
});

test('advBody: v3 sends the PRESET as stability and no style or speed at all', () => {
  const body = advBody(state({ custom: true, preset: 1, stability: 33, style: 80, speed: 1.2 }), V3);
  assert.equal(body.voice_settings?.stability, 1);
  assert.equal('style' in (body.voice_settings ?? {}), false);
  assert.equal('speed' in (body.voice_settings ?? {}), false);
});

test('advBody: a value remembered for another model is never sent to one that rejects it', () => {
  // The regression this guards: a speed set while Multilingual v2 was selected, still in
  // localStorage when the visitor switches to v3, which 422s on the field.
  const remembered = state({ custom: true, speed: 0.8, style: 55 });
  assert.equal(advBody(remembered, ML).voice_settings?.speed, 0.8);
  assert.equal(advBody(remembered, V3).voice_settings?.speed, undefined);
});

test('advBody: speed is rounded to two places', () => {
  assert.equal(advBody(state({ custom: true, speed: 1.15 }), ML).voice_settings?.speed, 1.15);
  assert.equal(advBody(state({ custom: true, speed: 0.7000001 }), ML).voice_settings?.speed, 0.7);
});

test('advBody: enforce_language rides along only for the family that honours it', () => {
  assert.equal(advBody(state({ custom: true }), FLASH).enforce_language, true);
  assert.equal(advBody(state({ custom: true, forcelang: false }), FLASH).enforce_language, false);
  assert.equal('enforce_language' in advBody(state({ custom: true }), ML), false);
  assert.equal('enforce_language' in advBody(state({ custom: true }), V3), false);
});

test('advReset: the voice values go back, the two CHOICES do not', () => {
  const dirty = state({ custom: true, open: true, model: 'eleven_v3', stability: 12, boost: false, speed: 1.2 });
  const clean = advReset(dirty);
  assert.equal(clean.stability, ADV_DEFAULTS.stability);
  assert.equal(clean.boost, ADV_DEFAULTS.boost);
  assert.equal(clean.speed, ADV_DEFAULTS.speed);
  assert.equal(clean.custom, true);
  assert.equal(clean.open, true);
  assert.equal(clean.model, 'eleven_v3');
});

/* ------------------------------------------------------------- quotaView: the four states */

test('quotaView: a non-anonymous snapshot shows no banner', () => {
  assert.equal(quotaView({ anonymous: false, enabled: true }, true).kind, 'none');
  assert.equal(quotaView(null, false).kind, 'none');
});

test('quotaView: enabled:false alone is the operator switch', () => {
  assert.equal(quotaView({ anonymous: true, enabled: false }, false).kind, 'disabled');
});

test('quotaView: enabled:false WITH visitor_identified:false is the server condition', () => {
  // The state that must not read as "you have used your allowance": the zeroes below are the
  // absence of a per-visitor counter, not a spent one.
  const v = quotaView(
    { anonymous: true, enabled: false, visitor_identified: false, remaining: { analyses: 0, tts: 0, conversions: 0 } },
    false,
  );
  assert.equal(v.kind, 'unavailable');
});

test('quotaView: a server that does not send visitor_identified still says "disabled"', () => {
  // Additive field: absent is not false, or every older deployment would change its wording.
  assert.equal(quotaView({ anonymous: true, enabled: false, remaining: {} }, false).kind, 'disabled');
});

test('quotaView: signed out, the transcription allowance is not quoted', () => {
  // Those tabs are not rendered for a signed-out visitor, so naming their allowance would be
  // advertising a door that is not in the wall.
  const v = quotaView({ anonymous: true, enabled: true, remaining: { analyses: 4, tts: 9 } }, false);
  assert.equal(v.kind, 'counts');
  if (v.kind !== 'counts') return;
  assert.deepEqual(v.parts.map(p => p.labelKey), ['quota.clips']);
});

test('quotaView: signed in with an anonymous snapshot quotes transcriptions too', () => {
  const v = quotaView({ anonymous: true, enabled: true, remaining: { analyses: 4, tts: 9 } }, true);
  assert.equal(v.kind, 'counts');
  if (v.kind !== 'counts') return;
  assert.deepEqual(v.parts.map(p => p.labelKey), ['quota.analyses', 'quota.clips']);
});

test('quotaView: an ABSENT conversions key claims nothing; a null one is uncapped', () => {
  const without = quotaView({ anonymous: true, enabled: true, remaining: { tts: 1 } }, false);
  const withNull = quotaView({ anonymous: true, enabled: true, remaining: { tts: 1, conversions: null } }, false);
  if (without.kind !== 'counts' || withNull.kind !== 'counts') { assert.fail('expected counts'); return; }
  assert.equal(without.parts.length, 1);
  assert.equal(withNull.parts.length, 2);
  assert.equal(withNull.parts[1].left, null);      // rendered as ∞, never as 0
});

test('quotaView: an exhausted count turns the banner amber, an uncapped one does not', () => {
  const spent = quotaView({ anonymous: true, enabled: true, remaining: { tts: 0 } }, false);
  const free = quotaView({ anonymous: true, enabled: true, remaining: { tts: null } }, false);
  if (spent.kind !== 'counts' || free.kind !== 'counts') { assert.fail('expected counts'); return; }
  assert.equal(spent.warn, true);
  assert.equal(free.warn, false);
});

/* ------------------------------------------------- conversionAllowance: the converter's line */

/** The public page hands the converter and the speech form its whole `GET /limits` snapshot,
    which carries more than either of them reads (`enabled`, the other counters). A snapshot
    written through this is that type, so the tests below feed the helpers what the page does. */
const snap = (d: LimitsSnapshot): LimitsSnapshot => d;

test('conversionAllowance: no cap named means claim nothing', () => {
  assert.equal(conversionAllowance(snap({ anonymous: true, enabled: true })), null);
  assert.equal(conversionAllowance(snap({ anonymous: true, enabled: true, max_conversions_per_day: 0 })), null);
  assert.equal(conversionAllowance({ anonymous: false, max_conversions_per_day: 60 }), null);
});

test('conversionAllowance: an unreported remainder falls back to the whole cap', () => {
  assert.deepEqual(
    conversionAllowance(snap({ anonymous: true, enabled: true, max_conversions_per_day: 60, remaining: {} })),
    { max: 60, left: 60 },
  );
  assert.deepEqual(
    conversionAllowance(snap({ anonymous: true, enabled: true, max_conversions_per_day: 60, remaining: { conversions: 7 } })),
    { max: 60, left: 7 },
  );
});

/* --------------------------------------- what an anonymous visitor may turn into speech */

test('speechAllowance: nothing is claimed unless the server names a speech limit', () => {
  assert.equal(speechAllowance(null), null);
  assert.equal(speechAllowance(snap({ anonymous: true, enabled: true })), null);
  assert.equal(speechAllowance({ anonymous: true, speech: {} }), null);
  assert.equal(speechAllowance({ anonymous: true, speech: { clip_chars: null, day_chars_left: null } }), null);
  // A signed-in caller has no speech limits, whatever the snapshot carries.
  assert.equal(speechAllowance({ anonymous: false, speech: { clip_chars: 300 } }), null);
});

test('speechAllowance: each limit is reported on its own, and 0 left today is a real zero', () => {
  assert.deepEqual(speechAllowance({ anonymous: true, speech: { clip_chars: 300 } }), { clip: 300, dayLeft: null, account: false });
  assert.deepEqual(speechAllowance({ anonymous: true, speech: { day_chars_left: 0 } }), { clip: null, dayLeft: 0, account: false });
  assert.deepEqual(
    speechAllowance({ anonymous: true, speech: { clip_chars: 300, clip_seconds: 20, day_chars_left: 1200 } }),
    { clip: 300, dayLeft: 1200, account: false });
});

test('speechAllowance: a registered account has one per-request limit, marked as its own', () => {
  assert.deepEqual(
    speechAllowance({ anonymous: false, speech: { clip_chars: 100, account: true } }),
    { clip: 100, dayLeft: null, account: true });
  assert.equal(speechAllowance({ anonymous: false, speech: { clip_chars: 100 } }), null);
  assert.equal(speechOver({ clip: 100, dayLeft: null, account: true }, 101), 'clip');
  assert.equal(speechRefusalKey('tts_account_text_too_long'), 'tts.err.tts_account_text_too_long');
});

test('speechOver: the clip limit is named before the day, and the limit itself fits', () => {
  const a = { clip: 300, dayLeft: 100 };
  assert.equal(speechOver(null, 99999), null);
  assert.equal(speechOver(a, 100), null);
  assert.equal(speechOver(a, 101), 'day');
  assert.equal(speechOver(a, 301), 'clip');
  assert.equal(speechOver({ clip: 300, dayLeft: null }, 300), null);
  assert.equal(speechOver({ clip: null, dayLeft: 0 }, 1), 'day');
});

test('charCount: characters as the server counts them', () => {
  assert.equal(charCount('გამარჯობა'), 9);
  assert.equal(charCount('hi 👋'), 4);          // `.length` would say 5
  assert.equal(charCount(''), 0);
});

test('speechRefusalKey: only the speech codes are translated here', () => {
  assert.equal(speechRefusalKey('tts_daily_chars'), 'tts.err.tts_daily_chars');
  assert.equal(speechRefusalKey('tts_clip_too_long'), 'tts.err.tts_clip_too_long');
  assert.equal(speechRefusalKey('model_unavailable'), null);
  assert.equal(speechRefusalKey(undefined), null);
});

/* ------------------------------------------- how long a recording a visitor may upload */

test('uploadMinutes: nothing is claimed unless the server names a length for an anonymous visitor', () => {
  assert.equal(uploadMinutes(null), null);
  assert.equal(uploadMinutes({ anonymous: true, enabled: true }), null);          // an older server
  assert.equal(uploadMinutes({ anonymous: true, max_audio_minutes: 0 }), null);   // 0 = no limit
  assert.equal(uploadMinutes({ anonymous: true, max_audio_minutes: 5 }), 5);
  // A signed-in account is not limited by it, whatever the body carries.
  assert.equal(uploadMinutes({ anonymous: false, max_audio_minutes: 5 }), null);
  assert.equal(uploadMinutes({ anonymous: true, max_audio_minutes: Number.NaN }), null);
});

test('uploadClearlyOver: only a length the browser reads as far over the limit stops the upload', () => {
  assert.equal(uploadClearlyOver(5, 1800), true);
  // Close to the limit is the server's call: it measures the audio, the browser reads a header.
  assert.equal(uploadClearlyOver(5, 301), false);
  assert.equal(uploadClearlyOver(5, 360), false);
  assert.equal(uploadClearlyOver(5, 361), true);
  // No length (a format the browser does not play, the microphone's own clip) is sent.
  assert.equal(uploadClearlyOver(5, null), false);
  assert.equal(uploadClearlyOver(5, Number.POSITIVE_INFINITY), false);
  assert.equal(uploadClearlyOver(null, 99999), false);
});

test('uploadRefusalKey: only the upload codes are translated here', () => {
  assert.equal(uploadRefusalKey('upload_too_long'), 'stt.err.upload_too_long');
  assert.equal(uploadRefusalKey('upload_length_unknown'), 'stt.err.upload_length_unknown');
  assert.equal(uploadRefusalKey('tts_daily_chars'), null);
  assert.equal(uploadRefusalKey(undefined), null);
});

test('uploadRefusalVars: the limit in minutes and the length as m:ss', () => {
  assert.deepEqual(uploadRefusalVars({ limit_minutes: 5, seconds: 754 }), { limit: 5, length: '12:34' });
  // `upload_length_unknown` carries no length.
  assert.deepEqual(uploadRefusalVars({ limit_minutes: 5 }), { limit: 5, length: '0:00' });
  assert.equal(clockLength(59.6), '1:00');
  assert.equal(clockLength(3725), '62:05');
  assert.equal(clockLength(Number.NaN), '0:00');
});
