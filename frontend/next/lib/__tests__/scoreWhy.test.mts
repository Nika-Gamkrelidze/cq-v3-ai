import test from 'node:test';
import assert from 'node:assert/strict';
import { scoreNotRun, scoreWhy, WHY_CODES } from '../scoreWhy.ts';
import * as scoring from '../i18n/features/scoring.ts';

/* The measured rubric rows explain themselves with a code the server stores
   (backend scoring.system_scores). A code without words in one language would show the raw
   key to that reader; a fallback that drops the stored rationale would show nothing. */

const DICTS = { en: scoring.en, ka: scoring.ka, ru: scoring.ru };

function translator(dict: Record<string, string>) {
  return (key: string, vars: Record<string, string | number> = {}) =>
    (dict[key] ?? key).replace(/\{(\w+)\}/g, (_, k) => String(vars[k] ?? `{${k}}`));
}

test('every reason code has words in every language, with the same placeholders', () => {
  for (const code of WHY_CODES) {
    const en = scoring.en[`sc.why.${code}`];
    assert.ok(en, `en sc.why.${code}`);
    for (const [lang, dict] of Object.entries(DICTS)) {
      const text = dict[`sc.why.${code}`];
      assert.ok(text, `${lang} sc.why.${code}`);
      assert.deepEqual(text.match(/\{\w+\}/g)?.sort() ?? [], en.match(/\{\w+\}/g)?.sort() ?? [],
        `${lang} sc.why.${code} placeholders`);
    }
  }
});

test('a measured row says why in the reader’s language, with its numbers', () => {
  const t = translator(scoring.ka);
  const row = { why: { code: 'fc_measured', n: 4 }, score: 75, rationale: 'English text' };
  assert.equal(scoreWhy(row, t), 'ამ ზარის 4 შესამოწმებელი მტკიცებიდან ცოდნის ბაზა ადასტურებს 75%-ს.');
  assert.match(scoreWhy({ why: { code: 'fc_not_run' }, score: null }, t), /არ ჩატარებულა/);
});

test('without a known code the stored rationale is kept (ordinary rows, older scorecards)', () => {
  const t = translator(scoring.en);
  assert.equal(scoreWhy({ rationale: ' Warm greeting. ' }, t), 'Warm greeting.');
  assert.equal(scoreWhy({ why: { code: 'from_the_future' }, rationale: 'Kept.' }, t), 'Kept.');
  assert.equal(scoreWhy({}, t), '');
});

test('"not run" is told apart from "ran and found nothing"', () => {
  assert.equal(scoreNotRun({ why: { code: 'fc_not_run' } }), true);
  assert.equal(scoreNotRun({ why: { code: 'tone_not_run' } }), true);
  assert.equal(scoreNotRun({ why: { code: 'fc_no_claims' } }), false);
  assert.equal(scoreNotRun({ why: null }), false);
});
