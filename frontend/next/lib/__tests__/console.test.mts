import test from 'node:test';
import assert from 'node:assert/strict';
import {
  BOT_SOURCE, DAY_KEYS, IP_RULE_KEYS, PERIODS, RUBRIC_SOURCE, TIMEZONE_FALLBACK, builtinCopyOf, checkKeyterms, checkScope, clipCharsLimit, defaultsPayload, formFromConfig, formFromDefaults, formatIds, keyState, killListAfter, killRowState, languageCodes, looksLikeIp, moneyInput, nextVisitorSort, pageSpan, parseIpRule, parseKeyterms, parseOverrides, payloadFromForm, ruleFormOf, ruleStatus, shortAgent, sourcePill, timezoneOptions, unblockVerb, usd, visitorsQuery, wholeInput,
} from '../../app/console/logic.ts';

/* The operator console's decisions. Every one of these was an inline expression inside a render
   function in `admin.html`, and every one of them is a SAFE-DIRECTION default that reads like an
   arbitrary choice — which is exactly the kind of thing a port flips by accident. */

const OFF = { global_disabled: false, disabled_clients: [] as string[] };

test('killRowState: a workspace that never switched autopilot on reads as off, not stopped', () => {
  const row = { id: 'a', name: 'Acme', autopilot: false, reachable: true };
  assert.deepEqual(killRowState(row, OFF), { cls: 'notinkb', key: 'kill.state.off' });
  // Even under the global brake: telling an operator a bot is "stopped" when the customer never
  // turned it on invites them to resume something that was never running.
  assert.equal(killRowState(row, { ...OFF, global_disabled: true }).key, 'kill.state.off');
  assert.equal(killRowState(row, { ...OFF, disabled_clients: ['a'] }).key, 'kill.state.off');
});

test('killRowState: live, and both ways of being stopped', () => {
  const row = { id: 'a', name: 'Acme', autopilot: true, reachable: true };
  assert.deepEqual(killRowState(row, OFF), { cls: 'ready', key: 'kill.state.live' });
  assert.equal(killRowState(row, { ...OFF, global_disabled: true }).key, 'kill.state.stopped');
  assert.equal(killRowState(row, { ...OFF, disabled_clients: ['a'] }).key, 'kill.state.stopped');
  // Another workspace's stop is not this one's.
  assert.equal(killRowState(row, { ...OFF, disabled_clients: ['b'] }).key, 'kill.state.live');
});

test('killListAfter: stopping twice does not duplicate an id', () => {
  const once = killListAfter(OFF, 'a', true);
  assert.deepEqual(once, ['a']);
  assert.deepEqual(killListAfter({ ...OFF, disabled_clients: once }, 'a', true), ['a']);
  assert.deepEqual(killListAfter({ ...OFF, disabled_clients: ['a', 'b'] }, 'a', false), ['b']);
  // Resuming something that was never stopped is a no-op, not an error.
  assert.deepEqual(killListAfter(OFF, 'a', false), []);
});

test('keyState: revoked, expired, still-valid-until, and plain live', () => {
  const now = Date.parse('2026-09-08T12:00:00Z');
  assert.equal(keyState({ revoked_at: '2026-09-01T00:00:00Z' }, now), 'revoked');
  // Revoked wins over an expiry that has not elapsed: the key is gone either way.
  assert.equal(keyState({ revoked_at: '2026-09-01T00:00:00Z', expires_at: '2026-12-01T00:00:00Z' }, now), 'revoked');
  assert.equal(keyState({ expires_at: '2026-09-01T00:00:00Z' }, now), 'expired');
  assert.equal(keyState({ expires_at: '2026-09-15T00:00:00Z' }, now), 'expires');
  assert.equal(keyState({}, now), 'live');
  // A malformed stamp must not render as "expires NaN" — it is simply not an expiring key.
  assert.equal(keyState({ expires_at: 'whenever' }, now), 'live');
});

test('parseOverrides: an empty box is "use the tier", not zero', () => {
  const r = parseOverrides({
    max_analyses_per_day: '', max_audio_mb: '25', max_tts_per_day: '  ', max_conversions_per_day: '0',
  });
  assert.equal(r.ok, true);
  // Only the two that were filled in — and 0 is a real override ("none allowed"), not an absence.
  assert.deepEqual(r.limits, { max_audio_mb: 25, max_conversions_per_day: 0 });
});

test('parseOverrides: a negative or unparseable cap fails the whole submit', () => {
  assert.equal(parseOverrides({ max_audio_mb: '-1' }).ok, false);
  assert.equal(parseOverrides({ max_audio_mb: 'lots' }).ok, false);
});

test('formFromConfig: the answer policy is documents-only unless something literally says general', () => {
  const policy = (settings: Record<string, unknown>) => formFromConfig({ settings }).scope.answerPolicy;
  assert.equal(formFromConfig({}).scope.answerPolicy, 'kb_only');
  // A config saved before `answer_policy` existed: only a literal `true` reads as general.
  assert.equal(policy({ allow_general_knowledge: 'yes' }), 'kb_only');
  assert.equal(policy({ allow_general_knowledge: true }), 'general');
  // The new key wins over the legacy one, in both directions…
  assert.equal(policy({ answer_policy: 'kb_only', allow_general_knowledge: true }), 'kb_only');
  assert.equal(policy({ answer_policy: 'general', allow_general_knowledge: false }), 'general');
  assert.equal(policy({ answer_policy: 'open', allow_general_knowledge: false }), 'open');
  // …but an unknown word is not a policy, so the legacy key decides again.
  assert.equal(policy({ answer_policy: 'sometimes', allow_general_knowledge: true }), 'general');
  assert.equal(policy({ answer_policy: 'sometimes' }), 'kb_only');
  // The mirror image: the handoff summary is on unless it is literally false.
  assert.equal(formFromConfig({}).handoffSummary, true);
  assert.equal(formFromConfig({ settings: { handoff_summary: false } }).handoffSummary, false);
});

test('the chat model round-trips, and an emptied box goes back to the deployment default', () => {
  assert.equal(formFromConfig({}).chatModel, '');
  const form = formFromConfig({ settings: { chat_model: 'claude-haiku-4-5' } });
  assert.equal(form.chatModel, 'claude-haiku-4-5');
  assert.equal(payloadFromForm({ ...form, chatModel: '  claude-sonnet-5 ' }, null).settings.chat_model,
    'claude-sonnet-5');
  // Empty is sent as empty, not left as the old value by the `...prev` spread.
  assert.equal(payloadFromForm({ ...form, chatModel: '' },
    { settings: { chat_model: 'claude-haiku-4-5' } }).settings.chat_model, '');
});

test('formFromConfig: an unknown disclosure mode falls back to disclosing, never to silence', () => {
  assert.equal(formFromConfig({}).disclosureMode, 'first');
  assert.equal(formFromConfig({ settings: { disclosure_mode: 'sometimes' } }).disclosureMode, 'first');
  assert.equal(formFromConfig({ settings: { disclosure_mode: 'off' } }).disclosureMode, 'off');
});

test('formFromConfig: a stored 0 survives, an absent value gets the built-in default', () => {
  assert.equal(formFromConfig({}).minScore, '0.35');
  assert.equal(formFromConfig({ min_score: 0 }).minScore, '0');
  assert.equal(formFromConfig({ min_hits: 3 }).minHits, '3');
  // A cap nobody set stays EMPTY — an empty box means "the built-in default", where a 0 would
  // read as "none allowed".
  assert.equal(formFromConfig({}).caps.tenant, '');
  assert.equal(formFromConfig({ settings: { limits: { tenant_per_minute: 12 } } }).caps.tenant, '12');
});

test('formFromConfig: escalation keywords arrive as a list and are shown as one line', () => {
  assert.equal(formFromConfig({ settings: { escalation_keywords: ['lawyer', 'chargeback'] } }).escalation,
    'lawyer, chargeback');
  // A server that stored a bare string is not a crash.
  assert.equal(formFromConfig({ settings: { escalation_keywords: 'lawyer' } }).escalation, 'lawyer');
  assert.equal(formFromConfig({}).escalation, '');
});

test('payloadFromForm: an empty language box is omitted, never sent as silence', () => {
  const form = formFromConfig({ greeting: { en: 'Hi', ka: '  ' } });
  const body = payloadFromForm(form, null);
  // `ka` would otherwise shadow the built-in Georgian wording with an empty string for every
  // workspace inheriting this default.
  assert.deepEqual(body.greeting, { en: 'Hi' });
  assert.deepEqual(body.refusal_copy, {});
});

test('payloadFromForm: a cleared cap goes back to the built-in, it does not survive', () => {
  const cfg = { settings: { limits: { tenant_per_minute: 12, enduser_per_hour: 5 } } };
  const form = formFromConfig(cfg);
  form.caps.tenant = '';                       // the operator emptied the box
  const settings = payloadFromForm(form, cfg).settings as { limits: Record<string, number> };
  assert.deepEqual(settings.limits, { enduser_per_hour: 5 });
});

test('payloadFromForm: an unknown knob in settings survives a save from this form', () => {
  const cfg = { settings: { strict: true, some_future_knob: 7 } };
  const settings = payloadFromForm(formFromConfig(cfg), cfg).settings as Record<string, unknown>;
  assert.equal(settings.strict, true);
  assert.equal(settings.some_future_knob, 7);
  // …while the fields this form owns are the form's values, not the previous blob's.
  assert.equal(settings.min_score, 0.35);
});

test('payloadFromForm: keywords are split, trimmed and de-blanked', () => {
  const form = formFromConfig({});
  form.escalation = ' lawyer ,, chargeback , ';
  const settings = payloadFromForm(form, null).settings as { escalation_keywords: string[] };
  assert.deepEqual(settings.escalation_keywords, ['lawyer', 'chargeback']);
});

test('payloadFromForm: canned snippets are carried through untouched', () => {
  // The form has no editor for them; dropping them would silently delete a workspace-wide
  // feature on the next unrelated save.
  const cfg = { canned: [{ q: 'hours', a: '9-5' }] };
  assert.deepEqual(payloadFromForm(formFromConfig(cfg), cfg).canned, [{ q: 'hours', a: '9-5' }]);
  assert.deepEqual(payloadFromForm(formFromConfig({}), {}).canned, []);
});

/* ------------------------------------- answer policy, opening hours, off-topic */

test('payloadFromForm: writes answer_policy and drops the legacy key the spread would carry', () => {
  const cfg = { settings: { allow_general_knowledge: true } };
  const settings = payloadFromForm(formFromConfig(cfg), cfg).settings;
  assert.equal(settings.answer_policy, 'general');
  assert.equal('allow_general_knowledge' in settings, false);
  // Narrowing it back is written just as explicitly.
  const form = formFromConfig(cfg);
  form.scope.answerPolicy = 'kb_only';
  assert.equal(payloadFromForm(form, cfg).settings.answer_policy, 'kb_only');
});

test('answer policy: `open` round-trips, and nothing unknown ever reads or writes as it', () => {
  const policy = (settings: Record<string, unknown>) => formFromConfig({ settings }).scope.answerPolicy;
  const cfg = { settings: { answer_policy: 'open' } };
  const form = formFromConfig(cfg);
  assert.equal(form.scope.answerPolicy, 'open');
  const settings = payloadFromForm(form, cfg).settings;
  assert.equal(settings.answer_policy, 'open');
  // Read back what was written: still `open`.
  assert.equal(formFromConfig({ settings }).scope.answerPolicy, 'open');
  // The legacy boolean predates `open`, so at its widest it is `general`.
  assert.equal(policy({ allow_general_knowledge: true }), 'general');
  // Near-misses are not the word: they fall back to documents-only, not to the widest policy.
  for (const word of ['Open', 'OPEN', ' open', 'any', 'all', '', null, 1, true]) {
    assert.equal(policy({ answer_policy: word }), 'kb_only', `answer_policy: ${JSON.stringify(word)}`);
  }
  // A form holding a word the server would refuse is written as the narrowest policy.
  const bogus = formFromConfig(cfg);
  (bogus.scope as { answerPolicy: string }).answerPolicy = 'everything';
  assert.equal(payloadFromForm(bogus, cfg).settings.answer_policy, 'kb_only');
  // Narrowing from `open` is written explicitly, both steps down.
  const narrowed = formFromConfig(cfg);
  narrowed.scope.answerPolicy = 'general';
  assert.equal(payloadFromForm(narrowed, cfg).settings.answer_policy, 'general');
  narrowed.scope.answerPolicy = 'kb_only';
  assert.equal(payloadFromForm(narrowed, cfg).settings.answer_policy, 'kb_only');
});

test('payloadFromForm: the engine knobs with no UI survive a save', () => {
  const cfg = { settings: { direct_min_score: 0.6, handoff_on_kb_commitments: true, emergency_number: '911' } };
  const settings = payloadFromForm(formFromConfig(cfg), cfg).settings;
  assert.equal(settings.direct_min_score, 0.6);
  assert.equal(settings.handoff_on_kb_commitments, true);
  assert.equal(settings.emergency_number, '911');
});

test('formFromConfig: scope defaults — Tbilisi, warn at 3, stop at 5, hours not configured', () => {
  const s = formFromConfig({}).scope;
  assert.equal(s.timezone, 'Asia/Tbilisi');
  assert.equal(s.warnAfter, '3');
  assert.equal(s.cutoffAfter, '5');
  assert.equal(s.hoursOn, false);
  // The week waiting behind the unticked box: Mon–Fri 09:00–18:00, the weekend closed.
  assert.deepEqual(s.days.mon, { open: true, from: '09:00', to: '18:00', rest: [] });
  assert.equal(s.days.fri.open, true);
  assert.equal(s.days.sat.open, false);
  assert.equal(s.days.sun.open, false);
  // A stored 0 means "never" and must not be replaced by the default.
  const zero = formFromConfig({ settings: { off_topic_warn_after: 0, off_topic_cutoff_after: 0 } }).scope;
  assert.equal(zero.warnAfter, '0');
  assert.equal(zero.cutoffAfter, '0');
});

test('payloadFromForm: hours off are null; on, all seven days with a closed day as []', () => {
  const form = formFromConfig({});
  assert.equal(payloadFromForm(form, null).settings.opening_hours, null);
  form.scope.hoursOn = true;
  const hours = payloadFromForm(form, null).settings.opening_hours as Record<string, unknown>;
  assert.deepEqual(Object.keys(hours), [...DAY_KEYS]);
  assert.deepEqual(hours.mon, [{ open: '09:00', close: '18:00' }]);
  assert.deepEqual(hours.sat, []);
  // Every day closed is still a configured week, not "not configured".
  for (const d of DAY_KEYS) form.scope.days[d].open = false;
  assert.deepEqual(payloadFromForm(form, null).settings.opening_hours,
    Object.fromEntries(DAY_KEYS.map(d => [d, []])));
});

test('stored hours round-trip: extra intervals kept, a missing day closed, past midnight allowed', () => {
  const cfg = { settings: { opening_hours: {
    mon: [{ open: '09:00', close: '13:00' }, { open: '14:00', close: '18:00' }],
    tue: [{ open: '9:30', close: '02:00' }],
    sat: [],
  } } };
  const form = formFromConfig(cfg);
  assert.equal(form.scope.hoursOn, true);
  assert.deepEqual(form.scope.days.mon, {
    open: true, from: '09:00', to: '13:00', rest: [{ open: '14:00', close: '18:00' }],
  });
  assert.equal(form.scope.days.tue.from, '09:30');       // padded, not shown as an empty box
  assert.equal(form.scope.days.wed.open, false);         // absent from the object = closed
  assert.equal(checkScope(form.scope), null);            // 09:30–02:00 is past midnight, not an error
  const hours = payloadFromForm(form, cfg).settings.opening_hours as Record<string, unknown>;
  assert.deepEqual(hours.mon, [{ open: '09:00', close: '13:00' }, { open: '14:00', close: '18:00' }]);
  assert.deepEqual(hours.tue, [{ open: '09:30', close: '02:00' }]);
  assert.deepEqual(hours.wed, []);
  // Closing the day sends [] — the split shift goes with it.
  form.scope.days.mon.open = false;
  assert.deepEqual((payloadFromForm(form, cfg).settings.opening_hours as Record<string, unknown>).mon, []);
});

test('payloadFromForm: off-topic copy sends only the languages with text', () => {
  const cfg = { settings: { off_topic_warning: { en: 'Let us stay on topic.', ka: '  ' } } };
  const form = formFromConfig(cfg);
  form.scope.offTopicCutoff.ru = ' Давайте вернёмся к теме. ';
  const settings = payloadFromForm(form, cfg).settings;
  assert.deepEqual(settings.off_topic_warning, { en: 'Let us stay on topic.' });
  assert.deepEqual(settings.off_topic_cutoff, { ru: 'Давайте вернёмся к теме.' });
  assert.equal(settings.off_topic_warn_after, 3);
  assert.equal(settings.off_topic_cutoff_after, 5);
});

test('checkScope: stop must come after warn unless one is off, and numbers stay in range', () => {
  const scope = () => formFromConfig({}).scope;
  assert.equal(checkScope(scope()), null);
  const s = scope();
  s.warnAfter = '5'; s.cutoffAfter = '5';
  assert.deepEqual(checkScope(s), { key: 'bot.offtopic.order' });
  s.cutoffAfter = '4';
  assert.deepEqual(checkScope(s), { key: 'bot.offtopic.order' });
  s.cutoffAfter = '0';                                   // 0 = never stop
  assert.equal(checkScope(s), null);
  s.warnAfter = '0'; s.cutoffAfter = '2';                // 0 = never warn
  assert.equal(checkScope(s), null);
  s.warnAfter = '51';
  assert.deepEqual(checkScope(s), { key: 'bot.offtopic.range' });
  s.warnAfter = '2.5';
  assert.deepEqual(checkScope(s), { key: 'bot.offtopic.range' });
  s.warnAfter = '-1';
  assert.deepEqual(checkScope(s), { key: 'bot.offtopic.range' });
  s.warnAfter = '1'; s.cutoffAfter = '101';
  assert.deepEqual(checkScope(s), { key: 'bot.offtopic.range' });
});

test('checkScope: an open day needs two different times, and only while hours are on', () => {
  const s = formFromConfig({}).scope;
  s.days.wed.to = '';
  assert.equal(checkScope(s), null);                     // hours off: the week is not sent
  s.hoursOn = true;
  assert.deepEqual(checkScope(s), { key: 'bot.hours.invalid', day: 'wed' });
  s.days.wed.to = s.days.wed.from;
  assert.deepEqual(checkScope(s), { key: 'bot.hours.invalid', day: 'wed' });
  s.days.wed.open = false;                               // a closed day's boxes do not matter
  assert.equal(checkScope(s), null);
  s.days.sun.open = true; s.days.sun.from = '22:00'; s.days.sun.to = '02:00';
  assert.equal(checkScope(s), null);
});

test('timezoneOptions: the stored zone is always offered, and UTC is never missing', () => {
  // No Intl list: the short fallback, as it is.
  assert.deepEqual(timezoneOptions('Asia/Tbilisi', []), [...TIMEZONE_FALLBACK]);
  // V8's list has no plain UTC; it is added, and a stored zone the list lacks is shown first.
  const opts = timezoneOptions('Europe/Kiev', ['Europe/Berlin', 'Asia/Tbilisi']);
  assert.equal(opts[0], 'Europe/Kiev');
  assert.ok(opts.includes('UTC'));
  assert.ok(opts.includes('Asia/Tbilisi'));
  assert.equal(timezoneOptions('UTC', ['UTC', 'Asia/Tbilisi']).filter(z => z === 'UTC').length, 1);
});

test('builtinCopyOf: the engine wording per language, blank when a server does not send it', () => {
  const b = builtinCopyOf({ builtin_copy: { refusal: { en: 'Sorry.', ka: 'ბოდიში.' }, disclosure: { ru: 'Бот.' }, off_topic_cutoff: 'nope' } });
  assert.deepEqual(b.disclosure, { en: '', ka: '', ru: 'Бот.' });
  assert.deepEqual(b.refusal, { en: 'Sorry.', ka: 'ბოდიში.', ru: '' });
  assert.deepEqual(b.offTopicCutoff, { en: '', ka: '', ru: '' });
  assert.deepEqual(builtinCopyOf(null).offTopicWarning, { en: '', ka: '', ru: '' });
});

/* ------------------------------------------------------- the transcription defaults */

test('formFromDefaults: speakers stay separated unless the server literally says otherwise', () => {
  // Diarization is what splits a call into turns; a field that failed to arrive must not read
  // as "off" and quietly cost the per-speaker analysis on every future upload.
  assert.equal(formFromDefaults({}).diarize, true);
  assert.equal(formFromDefaults(null).diarize, true);
  assert.equal(formFromDefaults({ diarize: false }).diarize, false);
  // Not truthiness: only an explicit false turns it off.
  assert.equal(formFromDefaults({ diarize: 0 }).diarize, true);
});

test('formFromDefaults: an absent format reads as today\'s conversion, not as an opinion', () => {
  assert.equal(formFromDefaults({}).format, 'mp3_16k');
  assert.equal(formFromDefaults({ audio_format: '' }).format, 'mp3_16k');
  assert.equal(formFromDefaults({ audio_format: 'flac_16k' }).format, 'flac_16k');
});

test('formFromDefaults: detect-automatically is an empty box, and key terms are one per line', () => {
  const f = formFromDefaults({ language_code: null, keyterms: ['თვემდე', 'ფრანშიზა'] });
  assert.equal(f.language, '');
  assert.equal(f.keyterms, 'თვემდე\nფრანშიზა');
  // A keyterms field that is not a list at all must not crash the card.
  assert.equal(formFromDefaults({ keyterms: 'nope' }).keyterms, '');
});

test('parseKeyterms: lines only — a comma inside a term is part of the term', () => {
  assert.deepEqual(parseKeyterms('  a \n\n b  \n'), ['a', 'b']);
  assert.deepEqual(parseKeyterms(''), []);
  assert.deepEqual(parseKeyterms('Smith, Jones'), ['Smith, Jones']);
});

test('checkKeyterms: the first offending term is named, and nothing else is', () => {
  assert.equal(checkKeyterms(['fine', 'also fine']), null);
  // Characters the API rejects outright.
  assert.deepEqual(checkKeyterms(['ok', 'a<b', 'c{d']), { key: 'tr.keyterms.badchars', vars: { term: 'a<b' } });
  assert.deepEqual(checkKeyterms(['a\\b']), { key: 'tr.keyterms.badchars', vars: { term: 'a\\b' } });
  // Five words is allowed, six is not.
  assert.equal(checkKeyterms(['one two three four five']), null);
  assert.deepEqual(checkKeyterms(['one two three four five six']),
    { key: 'tr.keyterms.toolong', vars: { term: 'one two three four five six' } });
  // 50 characters is the documented ceiling, so it passes; 51 does not.
  assert.equal(checkKeyterms(['x'.repeat(50)]), null);
  assert.equal(checkKeyterms(['x'.repeat(51)])?.key, 'tr.keyterms.toolong');
});

test('checkKeyterms: too many terms is reported through the counter, with both numbers', () => {
  assert.equal(checkKeyterms(Array(1000).fill('x')), null);
  assert.deepEqual(checkKeyterms(Array(1001).fill('x')),
    { key: 'tr.keyterms.count', vars: { n: 1001, max: 1000 } });
});

test('defaultsPayload: an empty language is null, never an empty string', () => {
  // '' is not a language code; the field is absent-means-detect, and the two must not be
  // conflated when the server layers this default under a workspace override.
  assert.deepEqual(
    defaultsPayload({ language: '  ', diarize: true, keyterms: ' ka \n\n', format: 'flac_16k' }),
    { language_code: null, diarize: true, keyterms: ['ka'], audio_format: 'flac_16k' },
  );
  assert.equal(defaultsPayload({ language: 'ka', diarize: false, keyterms: '', format: 'original' }).language_code, 'ka');
});

test('languageCodes: detect first, and a stored code the catalogue does not list survives', () => {
  const rows = [{ code: 'en' }, { code: 'ka' }, { code: 'ru' }];
  assert.deepEqual(languageCodes(rows, ''), ['', 'en', 'ka', 'ru']);
  assert.deepEqual(languageCodes(rows, 'ka'), ['', 'en', 'ka', 'ru']);
  // Speech-to-text accepts far more languages than the TTS catalogue lists: an operator who set
  // `pl` through the API must not open a picker that reads "detect" and save that over it.
  assert.deepEqual(languageCodes(rows, 'pl'), ['', 'en', 'ka', 'ru', 'pl']);
  assert.deepEqual(languageCodes([], 'pl'), ['', 'pl']);
});

test('formatIds: the five known ids, plus an unknown stored one shown first', () => {
  assert.deepEqual(formatIds('flac_16k'),
    ['original', 'flac_full', 'flac_16k', 'wav_16k', 'mp3_16k']);
  assert.equal(formatIds('opus_48k')[0], 'opus_48k');
  assert.equal(formatIds('opus_48k').length, 6);
  assert.equal(formatIds('').length, 5);
});

test('sourcePill: demo and builtin both mean "nothing is saved here yet"', () => {
  assert.deepEqual(sourcePill(RUBRIC_SOURCE, 'stored', 'builtin'), { key: 'pb.src.stored', cls: 'ready' });
  assert.deepEqual(sourcePill(RUBRIC_SOURCE, 'demo', 'builtin'), { key: 'pb.src.demo', cls: 'processing' });
  // An unknown or missing source is never reported as stored.
  assert.deepEqual(sourcePill(RUBRIC_SOURCE, undefined, 'builtin'), { key: 'pb.src.builtin', cls: 'notinkb' });
  assert.deepEqual(sourcePill(BOT_SOURCE, 'nonsense', 'builtin'),
    { key: 'pb.defbot.source.builtin', cls: 'notinkb' });
});

/* ------------------------------------------- anonymous visitors and their spend */

test('usd: cents from a dollar up, four decimals below, and never a zero that reads as free', () => {
  assert.equal(usd(12.5), '$12.50');
  assert.equal(usd(1234.5), '$1,234.50');
  assert.equal(usd(0), '$0.00');
  // One call often costs a fraction of a cent: two decimals would print every row as $0.00.
  assert.equal(usd(0.0123), '$0.0123');
  assert.equal(usd(0.00004), '<$0.0001');
  // No value is not $0: a call with no price must not look free.
  assert.equal(usd(null), '\u2014');
  assert.equal(usd(undefined), '\u2014');
  assert.equal(usd(Number.NaN), '\u2014');
});

test('moneyInput: a dollar box is a non-negative number, and anything else is "no cap"', () => {
  assert.equal(moneyInput('2.5'), 2.5);
  assert.equal(moneyInput(' 0,75 '), 0.75);   // a comma typed as the decimal point
  assert.equal(moneyInput(''), 0);
  assert.equal(moneyInput('abc'), 0);
  // The server answers a negative cap with a 422 field list; a minus in a limit box means none.
  assert.equal(moneyInput('-3'), 0);
});

test('IP_RULE_KEYS: the eleven limits the server accepts for one address, dollars the only fraction', () => {
  // backend/app/services/visitors.py::RULE_LIMIT_KEYS. A key missing here cannot be set from
  // the dialog; an extra one makes every save a 400.
  assert.deepEqual(IP_RULE_KEYS.map(k => k[0]).sort(), [
    'max_analyses_per_day', 'max_audio_mb', 'max_audio_minutes', 'max_conversions_per_day',
    'max_tokens_per_day', 'max_tts_chars', 'max_tts_chars_per_day', 'max_tts_minutes_per_day',
    'max_tts_per_day', 'max_tts_seconds', 'max_usd_per_day',
  ]);
  assert.deepEqual(IP_RULE_KEYS.filter(k => k[2] === 'money').map(k => k[0]), ['max_usd_per_day']);
  assert.deepEqual([...PERIODS], ['1', '7', '30', '90']);
});

test('parseIpRule: empty is "the normal limit", 0 is "no limit for this address"', () => {
  const r = parseIpRule({
    max_analyses_per_day: '', max_tts_per_day: '0', max_tokens_per_day: ' 50000 ',
    max_usd_per_day: '0,25', max_audio_mb: '   ',
  });
  assert.equal(r.ok, true);
  // The PUT replaces the blob: only what was filled in is sent, and a 0 is sent.
  assert.deepEqual(r.limits, { max_tts_per_day: 0, max_tokens_per_day: 50000, max_usd_per_day: 0.25 });
  assert.deepEqual(parseIpRule({}), { ok: true, limits: {} });
});

test('parseIpRule: a box the limiter would not read fails the whole submit', () => {
  assert.equal(parseIpRule({ max_tokens_per_day: '-1' }).ok, false);
  assert.equal(parseIpRule({ max_tokens_per_day: 'lots' }).ok, false);
  // Whole numbers everywhere but dollars: the server refuses 2.5 analyses.
  assert.equal(parseIpRule({ max_analyses_per_day: '2.5' }).ok, false);
  assert.equal(parseIpRule({ max_usd_per_day: '2.5' }).ok, true);
  assert.equal(parseIpRule({ max_usd_per_day: '1e3' }).ok, false);
});

test('ruleFormOf: an existing rule fills its boxes, and a stored 0 is shown as 0, not as empty', () => {
  const form = ruleFormOf({ max_tts_per_day: 0, max_usd_per_day: 1.5 });
  assert.equal(form.max_tts_per_day, '0');
  assert.equal(form.max_usd_per_day, '1.5');
  assert.equal(form.max_analyses_per_day, '');
  // Round trip: opening a rule and pressing Save changes nothing.
  assert.deepEqual(parseIpRule(form).limits, { max_tts_per_day: 0, max_usd_per_day: 1.5 });
  assert.deepEqual(Object.keys(ruleFormOf(null)).length, IP_RULE_KEYS.length);
});

test('looksLikeIp: one address, not a range, a host name or a typo', () => {
  assert.equal(looksLikeIp('203.0.113.7'), true);
  assert.equal(looksLikeIp(' 203.0.113.7 '), true);
  assert.equal(looksLikeIp('2001:db8::1'), true);
  assert.equal(looksLikeIp('::ffff:203.0.113.7'), true);
  assert.equal(looksLikeIp('203.0.113.0/24'), false);
  assert.equal(looksLikeIp('203.0.113'), false);
  assert.equal(looksLikeIp('203.0.113.700'), false);
  assert.equal(looksLikeIp('example.com'), false);
  assert.equal(looksLikeIp(''), false);
});

test('ruleStatus: blocked wins over own limits, and no rule is no chip', () => {
  assert.equal(ruleStatus(null), null);
  assert.equal(ruleStatus({ blocked: true, limits: { max_tts_per_day: 5 } }), 'blocked');
  assert.equal(ruleStatus({ blocked: false, limits: { max_tts_per_day: 5 } }), 'own');
  assert.equal(ruleStatus({ blocked: false, limits: {} }), null);
});

test('unblockVerb: unblocking an address with no limits of its own removes the rule', () => {
  // The server refuses a rule that neither blocks nor sets a limit, so a PUT here is a 400.
  assert.equal(unblockVerb({ limits: {} }), 'delete');
  // Its own limits survive the unblock.
  assert.equal(unblockVerb({ limits: { max_usd_per_day: 1 } }), 'put');
});

test('visitorsQuery: the search is trimmed, and a first page carries no offset', () => {
  assert.equal(
    visitorsQuery({ days: '30', q: '', sort: 'last_seen', dir: 'desc', limit: 50, offset: 0 }),
    '?days=30&sort=last_seen&dir=desc&limit=50');
  assert.equal(
    visitorsQuery({ days: '7', q: ' 2001:db8::1 ', sort: 'cost_usd', dir: 'asc', limit: 50, offset: 100 }),
    '?days=7&q=2001%3Adb8%3A%3A1&sort=cost_usd&dir=asc&limit=50&offset=100');
});

test('nextVisitorSort: the same column flips; a new one starts biggest first, the address in order', () => {
  const start = { key: 'last_seen', dir: 'desc' } as const;
  assert.deepEqual(nextVisitorSort(start, 'last_seen'), { key: 'last_seen', dir: 'asc' });
  assert.deepEqual(nextVisitorSort({ key: 'last_seen', dir: 'asc' }, 'last_seen'), { key: 'last_seen', dir: 'desc' });
  assert.deepEqual(nextVisitorSort(start, 'cost_usd'), { key: 'cost_usd', dir: 'desc' });
  assert.deepEqual(nextVisitorSort(start, 'ip'), { key: 'ip', dir: 'asc' });
});

test('pageSpan: the last page stops at the total, and an empty list is 0 to 0', () => {
  assert.deepEqual(pageSpan(0, 50, 312), { from: 1, to: 50 });
  assert.deepEqual(pageSpan(300, 50, 312), { from: 301, to: 312 });
  assert.deepEqual(pageSpan(0, 50, 0), { from: 0, to: 0 });
});

test('shortAgent: the browser that is really running, not every name its User-Agent lists', () => {
  const chrome = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36';
  assert.equal(shortAgent(chrome), 'Chrome 131, Windows');
  // Edge says "Chrome" and "Safari" too.
  assert.equal(shortAgent(`${chrome} Edg/131.0.0.0`), 'Edge 131, Windows');
  assert.equal(
    shortAgent('Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1'),
    'Safari 18, iOS');
  assert.equal(
    shortAgent('Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0'),
    'Firefox 133, Linux');
  assert.equal(
    shortAgent('Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36'),
    'Chrome 131, Android');
  // A script is shown as it calls itself; nothing is nothing.
  assert.equal(shortAgent('curl/8.5.0'), 'curl/8.5.0');
  assert.equal(shortAgent(''), '');
  assert.equal(shortAgent(null), '');
});

/* ------------------------------------------------------------------ speech limits */

test('wholeInput: junk, a minus and an empty box all read as 0, which means no limit', () => {
  assert.equal(wholeInput('500'), 500);
  assert.equal(wholeInput(' 30 '), 30);
  assert.equal(wholeInput('12.9'), 12);
  assert.equal(wholeInput('-5'), 0);
  assert.equal(wholeInput('abc'), 0);
  assert.equal(wholeInput(''), 0);
});

test('clipCharsLimit: the tighter of the character limit and the seconds limit, 0 when neither', () => {
  assert.equal(clipCharsLimit(0, 0, 16.7), 0);
  assert.equal(clipCharsLimit(500, 0, 16.7), 500);
  assert.equal(clipCharsLimit(0, 30, 16.7), 501);
  assert.equal(clipCharsLimit(500, 20, 16.7), 334);
  // With the server's unrounded rate (1000 characters a minute) 20 seconds is 333, which is
  // what the server enforces; a rate rounded to 16.7 would promise one character too many.
  assert.equal(clipCharsLimit(0, 20, 1000 / 60), 333);
  assert.equal(clipCharsLimit(200, 20, 16.7), 200);
  assert.equal(clipCharsLimit(0, 30, 0), 0);
});

test('the per-address rule may set the length of an uploaded recording, in whole minutes', () => {
  const entry = IP_RULE_KEYS.find(([k]) => k === 'max_audio_minutes');
  assert.deepEqual(entry, ['max_audio_minutes', 'adm.maxaudiominutes', 'int']);
  // It sits beside the MB limit: the two bound the same upload.
  const keys = IP_RULE_KEYS.map(([k]) => k);
  assert.equal(keys.indexOf('max_audio_minutes'), keys.indexOf('max_audio_mb') + 1);
  assert.deepEqual(parseIpRule({ ...ruleFormOf(null), max_audio_minutes: '15' }).limits, { max_audio_minutes: 15 });
  // An explicit 0 for the address = no limit for it; it is kept, not dropped.
  assert.deepEqual(parseIpRule({ ...ruleFormOf(null), max_audio_minutes: '0' }).limits, { max_audio_minutes: 0 });
});

test('the per-address rule may set the four speech limits', () => {
  const keys = IP_RULE_KEYS.map(([k]) => k);
  for (const k of ['max_tts_chars', 'max_tts_seconds', 'max_tts_chars_per_day', 'max_tts_minutes_per_day']) {
    assert.ok(keys.includes(k), k);
  }
});
