import assert from 'node:assert/strict';
import { test } from 'node:test';
import { applyChatProgress, savedChatProgress, stepDuration } from '../src/utils/chatProgress.ts';
import { stepsOf } from '../src/utils/studioChat.ts';

test('live progress preserves parallel steps and uses server duration on completion', () => {
  let steps = [];
  const add = (id, status, elapsed_ms, depth = 0) => {
    steps = applyChatProgress(steps, { id, label: '执行子代理', status, elapsed_ms, depth }, 5000);
  };
  add('a', 'running', 0, 1);
  add('b', 'running', 0, 1);
  assert.equal(steps.length, 2);
  assert.equal(stepDuration(steps[0], 6250), '1.3 s');
  add('a', 'completed', 1242, 1);
  add('b', 'failed', 180, 1);
  assert.deepEqual(steps.map(s => s.state), ['done', 'failed']);
  assert.equal(stepDuration(steps[0], 99999), '1.2 s');
  assert.equal(stepDuration(steps[1], 99999), '180 ms');
  assert.deepEqual(savedChatProgress([{ id: 'bad', status: 'unknown' }]), []);
  assert.equal(applyChatProgress(steps, null), steps);
});

test('plan events show concurrent agents and measured summary duration', () => {
  const point = (node, kind, phase, extra = {}) => ({
    node, kind, status: 'running', at: '2026-12-31T08:00:00Z', snapshot: { frame: { phase, ...extra } },
  });
  const events = [
    point('device', 'agent.start', 'running'),
    point('account', 'agent.start', 'running'),
    point('device', 'agent.end', 'completed', { ms: 2450 }),
    point('summary', 'summary.start', 'running'),
  ];
  const steps = stepsOf(events, true);
  assert.deepEqual(steps.map(s => s.state), ['done', 'active', 'active']);
  assert.equal(steps[0].elapsedMs, 2450);
  events.push(point('account', 'agent.error', 'failed', { ms: 100 }));
  events.push(point('summary', 'plan.end', 'partial', { summary_ms: 2.5 }));
  const finished = stepsOf(events, false);
  assert.deepEqual(finished.map(s => s.state), ['done', 'failed', 'partial']);
  assert.equal(finished[2].elapsedMs, 2.5);
  const offline = point('device', 'agent.start', 'running');
  offline.snapshot.live = false;
  assert.match(stepsOf([offline], true)[0].label, /离线演练/);
});

test('timeline preserves parent and server offsets on updates and legacy records', () => {
  let steps = applyChatProgress([], { id:'a', label:'业务', stage:'business', status:'running', elapsed_ms:0, start_ms:12 });
  steps = applyChatProgress(steps, { id:'b', label:'子代理', stage:'subagent', parent_id:'a', start_ms:23, status:'running', elapsed_ms:0 });
  steps = applyChatProgress(steps, { id:'b', label:'子代理', stage:'subagent', parent_id:'a', start_ms:23, status:'completed', elapsed_ms:40 });
  assert.equal(steps[1].parentId, 'a');
  assert.equal(steps[1].offsetMs, 23);
  assert.equal(steps[1].stage, 'subagent');
  assert.equal(savedChatProgress([{id:'old', label:'旧记录', status:'completed', elapsed_ms:5}])[0].offsetMs, undefined);
});
