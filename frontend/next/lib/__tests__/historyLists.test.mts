import test from 'node:test';
import assert from 'node:assert/strict';
import {
  EXCERPT_CHARS, asRows, callCount, excerpt, listState, ranKeys, recordingName, sourceKey, statusPill,
} from '../../components/history/logic.ts';

/* The Recordings and Summaries lists (`components/history/logic.ts`), which a workspace's
   History and an account's History both draw. Each rule here was once written twice, and the
   two copies had stopped agreeing. */

test('asRows: a body that is not a list is a FAILED read, never an empty history', () => {
  assert.deepEqual(asRows([{ id: 'a' }]), [{ id: 'a' }]);
  assert.deepEqual(asRows([]), []);
  // An error object or an expired-token payload that arrived with a 200. One of the two old
  // copies read these as "nothing here yet".
  assert.equal(asRows({ detail: 'Not authenticated' }), null);
  assert.equal(asRows(null), null);
  assert.equal(asRows(undefined), null);
  assert.equal(asRows('[]'), null);
});

test('listState: three values in, and "none" only when the server said so', () => {
  assert.equal(listState(undefined), 'reading');       // nothing true to say yet: draw nothing
  assert.equal(listState(null), 'failed');             // say it could not be loaded
  assert.equal(listState([]), 'none');                 // the caller genuinely has none
  assert.equal(listState([{ id: 'a' }]), 'rows');
});

test('ranKeys: a chip per analyser that ran, in the workbench\'s order', () => {
  assert.deepEqual(ranKeys({ factcheck: true, score: true, semantic: true, crm: true }),
    ['wb.tab.factcheck', 'wb.tab.score', 'wb.tab.semantic', 'crm.tab']);
  // The order is the list's, not the object's.
  assert.deepEqual(ranKeys({ crm: true, semantic: true, factcheck: false }), ['wb.tab.semantic', 'crm.tab']);
  assert.deepEqual(ranKeys({ score: true }), ['wb.tab.score']);
  assert.deepEqual(ranKeys({}), []);
  // Rows older than the field, and anything that is not an object.
  assert.deepEqual(ranKeys(undefined), []);
  assert.deepEqual(ranKeys(null), []);
  assert.deepEqual(ranKeys('score'), []);
  // An analyser this list does not know is not invented a name.
  assert.deepEqual(ranKeys({ summary: true }), []);
});

test('statusPill: finished, failed, or still on its way', () => {
  assert.equal(statusPill('done'), 'ready');
  assert.equal(statusPill('ready'), 'ready');
  assert.equal(statusPill('error'), 'error');
  assert.equal(statusPill('transcribing'), 'processing');
  assert.equal(statusPill('waiting'), 'processing');   // a bulk file in an Economy run
  assert.equal(statusPill(null), 'processing');
  assert.equal(statusPill(undefined), 'processing');
});

test('sourceKey: a pasted text or the audio', () => {
  assert.equal(sourceKey('text'), 'tn.src.text');
  assert.equal(sourceKey('audio'), 'tn.src.audio');
  assert.equal(sourceKey('upload'), 'tn.src.audio');
  assert.equal(sourceKey(null), 'tn.src.audio');
});

test('recordingName: the file name, else "pasted" only for a pasted transcript', () => {
  assert.deepEqual(recordingName({ filename: 'call-0412.mp3', source: 'audio' }), { text: 'call-0412.mp3' });
  assert.deepEqual(recordingName({ filename: 'notes.txt', source: 'text' }), { text: 'notes.txt' });
  assert.deepEqual(recordingName({ filename: null, source: 'text' }), { key: 'wb.src.text' });
  assert.deepEqual(recordingName({ filename: '', source: 'text' }), { key: 'wb.src.text' });
  // An uploaded recording whose name was not kept is NOT a pasted transcript. One of the two
  // old copies said it was.
  assert.equal(recordingName({ filename: null, source: 'audio' }), null);
  assert.equal(recordingName({ filename: null, source: null }), null);
  assert.equal(recordingName({}), null);
});

test('excerpt: the start of a summary, and an empty string when there is none', () => {
  const long = 'x'.repeat(400);
  assert.equal(excerpt(long).length, EXCERPT_CHARS);
  assert.equal(EXCERPT_CHARS, 160);
  assert.equal(excerpt('Short.'), 'Short.');
  assert.equal(excerpt(null), '');
  assert.equal(excerpt(undefined), '');
  assert.equal(excerpt(long, 10), 'xxxxxxxxxx');
});

test('callCount: a number in the cell whatever the row carried', () => {
  assert.equal(callCount(3), 3);
  assert.equal(callCount('4'), 4);
  assert.equal(callCount(null), 0);
  assert.equal(callCount(undefined), 0);
  assert.equal(callCount('many'), 0);
});
