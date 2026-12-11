import test from 'node:test';
import assert from 'node:assert/strict';
import {
  blankDim, canEdit, canReset, draftDims, draftOf, payloadOf, problemKey, rescaled, resetStep,
  trimmedPayload, weightOf, weighted, type DraftDim,
} from '../../components/rubric/logic.ts';
import { normalizeWeights, validateRubric, weightTotal, weightsBalanced } from '../rubricMath.ts';

/* The one rubric editor's decisions (`components/rubric/logic.ts`). Three pages mount that
   editor, and each rule below was once written three times, slightly differently. The
   arithmetic itself is `rubricMath.test.mts`'s; this file is about what the editor hands it,
   what it sends to the server, and who is offered which button. */

const dim = (part: Partial<DraftDim> = {}): DraftDim => ({
  name: 'Greeting', weight: '50', description: '', guidance: '', ...part,
});

test('weightOf: the text of the weight box as a number, 0 while it is empty or half typed', () => {
  assert.equal(weightOf('12.5'), 12.5);
  assert.equal(weightOf('1.'), 1);          // someone is on their way to "1.5"
  assert.equal(weightOf(''), 0);
  assert.equal(weightOf('abc'), 0);
  assert.equal(weightOf('30'), 30);
});

test('the weight box keeps what was typed: a draft holds text, not a parsed number', () => {
  // Parsing on every keystroke is what turned "1." into "1" under the caret in two of the
  // three old editors. The draft keeps the string and the arithmetic parses its own copy.
  const rows = [dim({ weight: '1.' }), dim({ weight: '99' })];
  assert.equal(rows[0].weight, '1.');
  assert.deepEqual(weighted(rows), [{ name: 'Greeting', weight: 1 }, { name: 'Greeting', weight: 99 }]);
  assert.equal(weightTotal(weighted(rows)), 100);
  assert.equal(weightsBalanced(weighted(rows)), true);
});

test('blankDim: a new row has no key and no source, and is a new object every time', () => {
  assert.deepEqual(blankDim(), { name: '', weight: '0', description: '', guidance: '' });
  assert.notEqual(blankDim(), blankDim());
});

test('draftDims: a body that is not a list is no rows, and never reaches .map', () => {
  assert.deepEqual(draftDims(undefined), []);
  assert.deepEqual(draftDims(null), []);
  assert.deepEqual(draftDims({ detail: 'Not authenticated' }), []);
  assert.deepEqual(draftDims('dimensions'), []);
});

test('draftDims: every field is read defensively', () => {
  const rows = draftDims([
    { key: 'greeting', name: 'Greeting', weight: 15, description: 'Says hello', guidance: 'Warm' },
    null,                                              // an entry that is not an object is skipped
    'junk',
    { name: null, weight: '30', description: undefined, guidance: 7 },
    { key: 12, name: 'Odd', weight: 'not a number', source: '' },
    { key: 'kb_factcheck', name: 'Correct information', weight: 30, source: 'factcheck' },
  ]);
  assert.deepEqual(rows, [
    { key: 'greeting', name: 'Greeting', weight: '15', description: 'Says hello', guidance: 'Warm', source: undefined },
    { key: undefined, name: '', weight: '30', description: '', guidance: '7', source: undefined },
    { key: undefined, name: 'Odd', weight: '0', description: '', guidance: '', source: undefined },
    { key: 'kb_factcheck', name: 'Correct information', weight: '30', description: '', guidance: '', source: 'factcheck' },
  ]);
});

test('draftOf: the default is recognised by either of its two markers', () => {
  // `is_default` is the server's word; `version 0` says the same thing. Two of the three old
  // editors read only one of them.
  assert.equal(draftOf({ dimensions: [], version: 0, is_default: true }).isDefault, true);
  assert.equal(draftOf({ dimensions: [], is_default: true }).isDefault, true);
  assert.equal(draftOf({ dimensions: [], version: 0 }).isDefault, true);
  assert.equal(draftOf({ dimensions: [], version: 3 }).isDefault, false);
  assert.equal(draftOf({ dimensions: [], version: 3, is_default: false }).isDefault, false);
});

test('draftOf: version, guidance and a body that is not an object', () => {
  const d = draftOf({ dimensions: [{ name: 'A', weight: 100 }], rubric: 'Score fairly.', version: 4 });
  assert.equal(d.version, 4);
  assert.equal(d.rubric, 'Score fairly.');
  assert.equal(d.dims.length, 1);
  // The default has no version of its own to show.
  assert.equal(draftOf({ version: 0, is_default: true }).version, null);
  assert.equal(draftOf({ version: null }).version, null);
  // A save that answered with nothing leaves an empty form, not a crash.
  assert.deepEqual(draftOf(null), { dims: [], rubric: '', version: null, isDefault: false });
  assert.deepEqual(draftOf(undefined), { dims: [], rubric: '', version: null, isDefault: false });
});

test('weighted + validateRubric: the save guard sees the same numbers the total shows', () => {
  assert.deepEqual(validateRubric(weighted([])), { ok: false, problem: 'no-dimensions', total: 0 });
  assert.equal(validateRubric(weighted([dim({ name: '  ', weight: '100' })])).problem, 'unnamed-dimension');
  const off = validateRubric(weighted([dim({ weight: '60' }), dim({ weight: '30' })]));
  assert.deepEqual(off, { ok: false, problem: 'weights', total: 90 });
  assert.equal(validateRubric(weighted([dim({ weight: '60' }), dim({ weight: '40' })])).ok, true);
});

test('rescaled: Normalize is rubricMath.normalizeWeights, on text in and text out', () => {
  const out = rescaled([dim({ weight: '1' }), dim({ weight: '1' }), dim({ weight: '1.' })], normalizeWeights);
  // 33 / 33 / 34: integers, with the drift on the last one. That rule is rubricMath's.
  assert.deepEqual(out.map(d => d.weight), ['33', '33', '34']);
  assert.equal(weightTotal(weighted(out)), 100);
  // Everything that is not the weight comes through untouched, the measured marker included.
  const kept = rescaled([dim({ key: 'kb_factcheck', source: 'factcheck', weight: '0', guidance: 'g' }), dim()], normalizeWeights);
  assert.deepEqual(kept[0], { key: 'kb_factcheck', source: 'factcheck', name: 'Greeting', weight: '0', description: '', guidance: 'g' });
  assert.equal(kept[1].weight, '100');
  // An all-zero rubric is split evenly, not divided by zero.
  assert.deepEqual(rescaled([dim({ weight: '' }), dim({ weight: '0' })], normalizeWeights).map(d => d.weight), ['50', '50']);
  assert.deepEqual(rescaled([], normalizeWeights), []);
});

test('problemKey: which sentence says why Save refused', () => {
  assert.equal(problemKey('no-dimensions'), 'sc.needone');
  assert.equal(problemKey('unnamed-dimension'), 'sc.needname');
  assert.equal(problemKey('weights'), 'sc.mustbe100');
});

test('payloadOf: the body the workspace and the console have always sent', () => {
  const rows = [
    dim({ key: 'greeting', name: ' Greeting ', weight: '70', description: ' as typed ', guidance: 'g ' }),
    dim({ key: 'kb_factcheck', name: 'Correct information', weight: '30', source: 'factcheck' }),
    blankDim(),
  ];
  // Compared as JSON, because that is what goes on the wire: an absent key or source is left
  // out, exactly as a row without them has always been sent.
  assert.equal(JSON.stringify(payloadOf(rows, ' Overall. ')), JSON.stringify({
    dimensions: [
      { key: 'greeting', name: ' Greeting ', weight: 70, description: ' as typed ', guidance: 'g ' },
      { key: 'kb_factcheck', name: 'Correct information', weight: 30, description: '', guidance: '', source: 'factcheck' },
      { name: '', weight: 0, description: '', guidance: '' },
    ],
    rubric: ' Overall. ',
  }));
});

test('payloadOf: the measured marker round-trips', () => {
  // A save that dropped `source` made the store append a fresh system dimension beside the
  // row, and the rubric grew by two rows on every press of Save.
  const sent = payloadOf(draftDims([{ key: 'agent_courtesy', name: 'Courtesy', weight: 15, source: 'sentiment' }]), '');
  assert.equal(sent.dimensions[0].source, 'sentiment');
  assert.equal(sent.dimensions[0].key, 'agent_courtesy');
});

test('trimmedPayload: the account trims the three text fields and nothing else', () => {
  const sent = trimmedPayload(payloadOf([
    dim({ key: 'greeting', name: ' Greeting ', weight: '100', description: ' d ', guidance: '\n g \n' }),
  ], ' Overall. '));
  assert.equal(JSON.stringify(sent), JSON.stringify({
    dimensions: [{ key: 'greeting', name: 'Greeting', weight: 100, description: 'd', guidance: 'g' }],
    rubric: ' Overall. ',                  // the overall guidance was never trimmed here
  }));
});

test('canEdit: nothing to press before a rubric has loaded, and never for a member', () => {
  assert.equal(canEdit(true, false), true);
  // Save sends whatever is on screen. A form that failed to load is empty, and offering Save
  // over it would let one press replace a real rubric with nothing.
  assert.equal(canEdit(false, false), false);
  assert.equal(canEdit(true, true), false);           // a workspace member looks, and does not change
  assert.equal(canEdit(false, true), false);
});

test('canReset: only with a way to send it, on a rubric of the caller\'s own', () => {
  const owner = { loaded: true, readOnly: false, resettable: true, isDefault: false };
  assert.equal(canReset(owner), true);
  // An operator acting on a workspace has no password of their own for the server to check,
  // so that mount hands the editor no reset: no button, whatever else is true.
  assert.equal(canReset({ ...owner, resettable: false }), false);
  // There is nothing to reset to while the default is what is on screen.
  assert.equal(canReset({ ...owner, isDefault: true }), false);
  assert.equal(canReset({ ...owner, readOnly: true }), false);
  assert.equal(canReset({ ...owner, loaded: false }), false);
});

test('resetStep: what the password dialog does with each answer', () => {
  assert.equal(resetStep({ state: 'ok' }), 'done');
  assert.equal(resetStep({ state: 'ok', config: { version: 2 } }), 'done');
  // 403 is the password, not the session: say so beside the field and let them retype it.
  assert.equal(resetStep({ state: 'failed', status: 403, message: 'Password does not match' }), 'wrong');
  // 401 has already sent the page to its sign-in screen: a dialog left open over it would ask
  // for a password that nothing can check.
  assert.equal(resetStep({ state: 'failed', status: 401, message: 'Session expired' }), 'leave');
  assert.equal(resetStep({ state: 'dropped' }), 'leave');
  assert.equal(resetStep({ state: 'failed', status: 500, message: 'Server error' }), 'failed');
  assert.equal(resetStep({ state: 'failed', status: 0, message: 'Network' }), 'failed');
});
