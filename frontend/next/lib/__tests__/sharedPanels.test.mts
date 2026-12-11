import test from 'node:test';
import assert from 'node:assert/strict';
import {
  ADV_DEFAULTS, ADV_VOICE_KEYS, advBody, advCaps, advLoad, advLoadFrom, advReset, advSave,
  type AdvState,
} from '../../components/tts/advanced.ts';
import { languageRows, modelRows, startLanguage, voiceRows } from '../../components/tts/catalog.ts';
import { speechRefusalKey, ttsRefusal } from '../../components/tts/limits.ts';
import { GENERATE_SCOPE, previewScope } from '../../components/tts/variant.ts';
import {
  addFiles, applyFrame, batchRefusal, catalogOf, downloadPath, markNext, requeue, signsBatch,
  streamFailure, unwind, verdictOf, type Row,
} from '../../components/convert/queue.ts';

/* The speech form and the audio converter are ONE panel each, mounted by the public page and
   by the account page (`components/tts`, `components/convert`). They were two copies each.
   ==========================================================================================
   Two kinds of test here:

     * what the two pages must keep doing DIFFERENTLY. Both differences are about which
       credential a request carries, which nothing on screen shows.
     * what the two copies did differently by accident, now one behaviour. Each of these was
       a fix one copy had and the other lacked.

   The rules both copies already agreed on keep their own files: `home.test.mts` and
   `accountTts.test.mts`. */

/* ----------------------------------------------- the differences that are deliberate */

test('speech: a clip is generated as the registered account, on both pages', () => {
  // `scope: 'user'` is the account's Bearer and nothing else. Never the tab's admin or
  // workspace token: that would promote an operator on the public surface.
  assert.equal(GENERATE_SCOPE, 'user');
});

test('speech: a synthesised preview is unsigned on the public page and signed on the account page', () => {
  // Public: charging "Hello." to a signed-in account would file a clip in its History for
  // every voice it auditioned. Account: every request of that page is the account's.
  assert.equal(previewScope('public'), 'public');
  assert.equal(previewScope('account'), 'user');
});

test('converter: the public batch is a guest request, the account batch is the account\'s', () => {
  // The public page quotes the ANONYMOUS allowance and the anonymous two hours next to the
  // button, so its batch has to be anonymous even when an account is signed in. The same
  // answer decides how the ZIP is fetched: a batch and its download are one principal.
  assert.equal(signsBatch('public'), false);
  assert.equal(signsBatch('account'), true);
});

/* ------------------------------------------------------ the advanced voice panel, unified */

const state = (over: Partial<AdvState> = {}): AdvState => ({ ...ADV_DEFAULTS, ...over });

test('advReset puts back exactly the voice values and nothing else', () => {
  // One copy reset through a list of keys, the other through a function that named the
  // fields again. One list now; this pins that the two agree.
  const dirty = state({
    open: true, model: 'eleven_v3', custom: true,
    preset: 1, stability: 3, similarity: 4, style: 5, boost: false, speed: 1.2, forcelang: false,
  });
  const clean = advReset(dirty);
  for (const k of ADV_VOICE_KEYS) assert.equal(clean[k], ADV_DEFAULTS[k], k);
  const choices = (Object.keys(ADV_DEFAULTS) as (keyof AdvState)[])
    .filter(k => !(ADV_VOICE_KEYS as readonly string[]).includes(k));
  assert.deepEqual(choices, ['open', 'model', 'custom']);
  for (const k of choices) assert.equal(clean[k], dirty[k], k);
  assert.notEqual(clean, dirty);                     // a new object: React has to see a change
});

test('advCaps: a model record that leaves a capability out reads as "no", not undefined', () => {
  // The public copy handed the record through as it came; the account copy filled the gaps.
  const caps = advCaps('m', [{ model_id: 'm', supports: { style: true } }]);
  assert.deepEqual(caps, { presets: false, style: true, speaker_boost: false, speed: false, language_code: '' });
  // So nothing undefined can reach a request body.
  const body = advBody(state({ custom: true, style: 40 }), caps);
  assert.deepEqual(body.voice_settings, { stability: 0.5, similarity_boost: 0.75, style: 0.4 });
  assert.equal('enforce_language' in body, false);
});

test('advCaps: a model listed with no capabilities at all falls back to its family', () => {
  assert.equal(advCaps('eleven_v3', [{ model_id: 'eleven_v3' }]).presets, true);
  assert.equal(advCaps('eleven_multilingual_v2', [{ model_id: 'eleven_multilingual_v2' }]).speed, true);
});

test('advLoad and advSave: no storage at all is the defaults and never a throw', () => {
  // The tests run with no localStorage, which is a private window with storage switched off.
  assert.deepEqual(advLoad(), ADV_DEFAULTS);
  assert.doesNotThrow(() => advSave(state({ custom: true })));
});

test('what one page saved, the other reads back: one key, one shape', () => {
  const saved = state({ open: true, custom: true, model: 'eleven_flash_v2_5', stability: 20, speed: 0.9 });
  assert.deepEqual(advLoadFrom(JSON.stringify(saved)), saved);
});

/* ---------------------------------------------------------------- the three catalogues */

test('catalogue rows: a row the form cannot select is dropped, on both pages', () => {
  // Only the account copy filtered; a language with no code is an option that selects
  // `undefined`.
  assert.deepEqual(
    languageRows([{ code: 'ka' }, null, { name: 'no code' }, { code: 'en', model: 'm' }]),
    [{ code: 'ka' }, { code: 'en', model: 'm' }],
  );
  assert.deepEqual(voiceRows([{ voice_id: 'a' }, {}, null]), [{ voice_id: 'a' }]);
  assert.deepEqual(languageRows(null), []);
  assert.deepEqual(voiceRows({ detail: 'nope' }), []);
});

test('model list: a failed list is null, an empty one is not', () => {
  // null puts "could not load the model list" under the dropdown; [] is a dropdown with
  // Auto alone and no apology.
  assert.equal(modelRows(null), null);
  assert.equal(modelRows({ detail: 'nope' }), null);
  assert.deepEqual(modelRows([]), []);
  assert.deepEqual(modelRows([{ model_id: 'a' }, { name: 'no id' }, null]), [{ model_id: 'a' }]);
});

test('the language the form opens on', () => {
  const rows = [{ code: 'en' }, { code: 'ru' }, { code: 'ka' }];
  // The public page, signed out: Georgian first.
  assert.equal(startLanguage(rows, '', true), 'ka');
  // The account page, and the public page signed in: the first language listed.
  assert.equal(startLanguage(rows, '', false), 'en');
  // What the person picked themselves outranks both, on either page.
  assert.equal(startLanguage(rows, 'ru', true), 'ru');
  assert.equal(startLanguage(rows, 'ru', false), 'ru');
  // A remembered language the server no longer lists is not a pick.
  assert.equal(startLanguage(rows, 'de', true), 'ka');
  assert.equal(startLanguage(rows, 'de', false), 'en');
  // No Georgian on offer, no list at all.
  assert.equal(startLanguage([{ code: 'en' }], '', true), 'en');
  assert.equal(startLanguage([], 'ka', true), '');
});

/* ------------------------------------------------------------- a refused `POST /tts` */

test('ttsRefusal: the server\'s sentence, its code and its numbers', () => {
  const r = ttsRefusal({ detail: 'Too long.', code: 'tts_text_too_long', limit: 333, chars: 400, note: 'x' });
  assert.deepEqual(r, { detail: 'Too long.', code: 'tts_text_too_long', numbers: { limit: 333, chars: 400 } });
  assert.equal(speechRefusalKey(r.code), 'tts.err.tts_text_too_long');
});

test('ttsRefusal: a detail that is not a sentence is not shown', () => {
  // FastAPI's validation refusal sends a LIST as `detail`. The account copy showed it as
  // "[object Object]"; the public copy fell back to our own wording. One behaviour now.
  assert.equal(ttsRefusal({ detail: [{ loc: ['body', 'text'], msg: 'field required' }] }).detail, '');
  assert.equal(ttsRefusal({ detail: { message: 'x' } }).detail, '');
  assert.equal(ttsRefusal({ detail: 'Plain.' }).code, null);
});

test('ttsRefusal: a body that is not an object is an empty refusal, never a crash', () => {
  for (const body of [null, undefined, 'an nginx page', 42, ['a']]) {
    assert.deepEqual(ttsRefusal(body), { detail: '', code: null, numbers: {} });
  }
});

/* -------------------------------------------------------------------- the converter */

const file = (name: string, size = 1000, type = 'audio/wav', lastModified = 1): File =>
  ({ name, size, type, lastModified }) as File;
const queued = (...names: string[]): Row[] =>
  names.map(n => ({ file: file(n), state: 'queued', error: null, output: null, bytes: null }));

test('catalogOf: the formats, the limits and the format the form opens on', () => {
  const cat = catalogOf({
    formats: [{ id: 'wav' }, { id: 'alaw' }], default: 'alaw', limits: { max_files: 40 }, available: true,
  });
  assert.deepEqual(cat, { formats: [{ id: 'wav' }, { id: 'alaw' }], caps: { max_files: 40 }, start: 'alaw' });
  // A default that is not one of the formats is not a default.
  assert.equal(catalogOf({ formats: [{ id: 'wav' }], default: 'mp3' })?.start, 'wav');
  assert.deepEqual(catalogOf({ formats: [{ id: 'wav' }] })?.caps, {});
});

test('catalogOf: every way a server says "no converter here" is null', () => {
  assert.equal(catalogOf({ available: false, formats: [{ id: 'wav' }] }), null);   // no ffmpeg
  assert.equal(catalogOf({ available: true }), null);
  assert.equal(catalogOf({ formats: [] }), null);
  // The account copy read `rows[0].id` here and crashed on a list with nothing usable in it.
  assert.equal(catalogOf({ formats: [null, { label: 'no id' }] }), null);
  assert.equal(catalogOf(null), null);
  assert.equal(catalogOf('<html>'), null);
});

test('addFiles: a folder, an empty file and a file already listed are left out quietly', () => {
  const start = queued('a.wav');
  const out = addFiles(start, [
    file('folder', 0, ''),            // a dropped folder: zero bytes, no type
    file('a.wav'),                    // already there (same name, size and date)
    file('b.wav'),
  ], {});
  assert.deepEqual(out.rows.map(r => r.file.name), ['a.wav', 'b.wav']);
  assert.equal(out.refused, null);
});

test('addFiles: the limits come from the server, and the last refusal is the one said', () => {
  const caps = { max_files: 2, max_file_bytes: 5000 };
  const out = addFiles([], [file('big.wav', 9000), file('a.wav'), file('b.wav'), file('c.wav')], caps);
  assert.deepEqual(out.rows.map(r => r.file.name), ['a.wav', 'b.wav']);
  assert.deepEqual(out.refused, { why: 'toomany', max: 2 });
  assert.deepEqual(addFiles([], [file('big.wav', 9000)], caps).refused, { why: 'toobig', name: 'big.wav', max: 5000 });
  // No limit named is no limit checked: the page never invents a number.
  assert.equal(addFiles([], [file('big.wav', 9e9)], {}).refused, null);
});

test('addFiles: any change to the list queues every row again', () => {
  // The ZIP of the last run was built from the old list; a row still reading "Done" beside a
  // download that is gone would be a lie.
  const done: Row[] = [{ file: file('a.wav'), state: 'done', error: null, output: 'a.alaw', bytes: 10 }];
  const out = addFiles(done, [file('b.wav')], {});
  assert.deepEqual(out.rows.map(r => [r.state, r.output, r.bytes]), [['queued', null, null], ['queued', null, null]]);
  assert.deepEqual(requeue(done).map(r => r.state), ['queued']);
});

test('batchRefusal: too many files is said before too many bytes', () => {
  const rows = queued('a', 'b', 'c');
  assert.equal(batchRefusal(rows, {}), null);
  assert.equal(batchRefusal(rows, { max_files: 3, max_batch_bytes: 3000 }), null);
  assert.deepEqual(batchRefusal(rows, { max_files: 2, max_batch_bytes: 1 }), { why: 'toomany', max: 2 });
  assert.deepEqual(batchRefusal(rows, { max_batch_bytes: 2999 }), { why: 'batchtoobig', max: 2999 });
});

test('a run: frames land on their own rows, and the next queued row is the one converting', () => {
  let rows = markNext(queued('a', 'b', 'c'));
  assert.deepEqual(rows.map(r => r.state), ['converting', 'queued', 'queued']);
  rows = markNext(applyFrame(rows, { index: 0, ok: true, output: 'a.alaw', bytes: 80 }, 'failed'));
  assert.deepEqual(rows.map(r => r.state), ['done', 'converting', 'queued']);
  assert.deepEqual([rows[0].output, rows[0].bytes], ['a.alaw', 80]);
  rows = markNext(applyFrame(rows, { index: 1, ok: false }, 'failed'));
  assert.deepEqual(rows.map(r => [r.state, r.error]), [['done', null], ['failed', 'failed'], ['converting', null]]);
  // The server's own reason for one file wins over the generic sentence.
  assert.equal(applyFrame(rows, { index: 2, ok: false, error: 'not audio' }, 'failed')[2].error, 'not audio');
});

test('a frame that names no row changes nothing', () => {
  const rows = queued('a');
  for (const index of [undefined, -1, 1, 0.5, Number.NaN]) {
    assert.equal(applyFrame(rows, { index, ok: true }, 'failed'), rows);
  }
});

test('unwind: a row the server never reported on goes back to queued', () => {
  const rows = markNext(applyFrame(markNext(queued('a', 'b')), { index: 0, ok: true }, 'failed'));
  assert.deepEqual(unwind(rows).map(r => r.state), ['done', 'queued']);
});

test('verdictOf: the counts of the terminal frame, and what is assumed when it leaves one out', () => {
  assert.deepEqual(verdictOf({ total: 5, converted: 3, failed: 2 }, 5), { total: 5, ok: 3, fail: 2 });
  assert.deepEqual(verdictOf({ converted: 3 }, 5), { total: 5, ok: 3, fail: 2 });
  assert.deepEqual(verdictOf({}, 4), { total: 4, ok: 0, fail: 4 });
  // A quota refusal part-way: the server says how many it did not even try.
  assert.deepEqual(verdictOf({ total: 30, converted: 10, failed: 0 }, 30), { total: 30, ok: 10, fail: 0 });
});

test('downloadPath: only a real batch under /convert/ is offered', () => {
  assert.equal(downloadPath({ token: 't', download_path: '/convert/t/download' }), '/convert/t/download');
  assert.equal(downloadPath({ token: null, download_path: '/convert/t/download' }), null);   // nothing converted
  assert.equal(downloadPath({ token: 't', download_path: null }), null);
  assert.equal(downloadPath({ token: 't', download_path: 'https://elsewhere.example/x.zip' }), null);
  assert.equal(downloadPath({ token: 't', download_path: '/admin/anything' }), null);
});

test('streamFailure: each kind of failed run gets its own sentence', () => {
  assert.deepEqual(streamFailure('network', null), { kind: 'key', key: 'sc.import.netfail' });
  assert.deepEqual(streamFailure('truncated', null), { kind: 'key', key: 'cv.fail' });
  assert.deepEqual(streamFailure('server', ''), { kind: 'key', key: 'cv.fail' });
  // A refusal with a status (too large, out of quota) is left to `apiMessage`.
  assert.deepEqual(streamFailure('http', 'Too many files.'), { kind: 'other' });
  assert.deepEqual(streamFailure('badresp', null), { kind: 'other' });
  assert.deepEqual(streamFailure(undefined, null), { kind: 'other' });
});

test('streamFailure: the server\'s own reason for giving up is shown, not "connection lost"', () => {
  // The account copy tested `status === 0` for "nothing answered". A server `error` frame and
  // a stream cut mid-run carry status 0 too, so both were reported as a lost connection and
  // the reason the server sent was dropped.
  assert.deepEqual(streamFailure('server', 'ffmpeg is not installed'), { kind: 'text', text: 'ffmpeg is not installed' });
  assert.notDeepEqual(streamFailure('truncated', null), streamFailure('network', null));
});
