import test from 'node:test';
import assert from 'node:assert/strict';
import { when } from '../reportTime.ts';

/* The embedded report shows every time in Tbilisi time. The intake rows arrive in UTC; showing
   them cut as text put GPI's 01:30 nightly send at 21:30 of the previous day. */

test('a UTC time is shown in Tbilisi time, the date included', () => {
  assert.equal(when('2026-12-08T21:30:12.345+00:00'), '2026-12-09 01:30');
  assert.equal(when('2026-12-08T21:30:00Z'), '2026-12-09 01:30');
});

test('a time already in Tbilisi time is unchanged', () => {
  assert.equal(when('2026-12-07T10:15:00+04:00'), '2026-12-07 10:15');
  assert.equal(when('2026-12-07T00:05:00+0400'), '2026-12-07 00:05');
});

test('a time without an offset is shown as written; nothing is an empty string', () => {
  assert.equal(when('2026-12-07T10:15:00'), '2026-12-07 10:15');
  assert.equal(when(''), '');
  assert.equal(when(null), '');
  assert.equal(when(undefined), '');
});

test('midnight is 00, not 24', () => {
  assert.equal(when('2026-12-08T20:00:00+00:00'), '2026-12-09 00:00');
});
