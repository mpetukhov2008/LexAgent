"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const RunPoller = require("../app/static/polling.js");

const flush = () => new Promise(resolve => setImmediate(resolve));
function harness(refresh) {
  const timers = [], errors = [], recovered = [];
  const poller = new RunPoller({
    refresh,
    setTimer: (fn, delay) => { const timer = {fn, delay}; timers.push(timer); return timer; },
    clearTimer: timer => { const index = timers.indexOf(timer); if (index >= 0) timers.splice(index, 1); },
    onError: (error, state) => errors.push({error, state}),
    onRecovered: () => recovered.push(true)
  });
  return {poller, timers, errors, recovered};
}
test("temporary failures back off and polling recovers without restarting a run", async () => {
  let calls = 0;
  const h = harness(async () => { if (++calls <= 2) throw new Error("offline"); return true; });
  await h.poller.start("run");
  assert.equal(h.timers[0].delay, 1400);
  h.timers.shift().fn(); await flush();
  assert.equal(h.timers[0].delay, 2800);
  h.timers.shift().fn(); await flush();
  assert.equal(h.timers[0].delay, 700);
  assert.equal(h.recovered.length, 1);
  assert.equal(h.errors.length, 2);
});
test("terminal status stops automatic polling", async () => {
  const h = harness(async () => false);
  await h.poller.start("run");
  assert.equal(h.timers.length, 0);
});
test("an unknown run does not retry forever", async () => {
  const h = harness(async () => { throw Object.assign(new Error("not found"), {status: 404}); });
  await h.poller.start("missing");
  assert.equal(h.timers.length, 0);
  assert.equal(h.errors[0].state.retrying, false);
});
test("rate limits and temporary server failures are retried", async () => {
  for (const status of [408, 429, 500, 503]) {
    const h = harness(async () => { throw Object.assign(new Error("temporary"), {status}); });
    await h.poller.start("run");
    assert.equal(h.errors[0].state.retrying, true);
    assert.equal(h.timers.length, 1);
  }
});
test("switching situations invalidates an outstanding response", async () => {
  let release;
  const rendered = [];
  const h = harness(async (id, isCurrent) => {
    if (id === "old") await new Promise(resolve => { release = resolve; });
    if (isCurrent()) rendered.push(id);
    return true;
  });
  const old = h.poller.start("old");
  await h.poller.start("new");
  release(); await old;
  assert.deepEqual(rendered, ["new"]);
  assert.equal(h.timers.length, 1);
});
test("stopping cancels the next timer and ignores a late failure", async () => {
  let reject;
  const h = harness(() => new Promise((resolve, fail) => { reject = fail; }));
  const pending = h.poller.start("run");
  h.poller.stop();
  reject(new Error("late")); await pending;
  assert.equal(h.errors.length, 0);
  assert.equal(h.timers.length, 0);
});
test("retry delay has a fixed upper bound", async () => {
  const h = harness(async () => { throw new Error("offline"); });
  await h.poller.start("run");
  for (let i = 0; i < 10; i++) { h.timers.shift().fn(); await flush(); }
  assert.equal(h.timers[0].delay, 10000);
});
