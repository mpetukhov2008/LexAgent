const fs = require('node:fs');
const vm = require('node:vm');
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {derive} = require('../app/static/progress.js');
const event = (stage, kind = 'stage_start') => ({kind, detail: {stage}});
const run = (status, search = true, result = null) => ({status, payload: {search_enabled: search}, result});

test('queue does not pretend that an agent has already started', () => {
  const view = derive(run('queued'));
  assert.equal(view.active, null);
  assert.equal(view.done, 0);
  assert.ok(Object.values(view.states).every(s => s === 'waiting'));
});
test('actual events select the current agent and completed steps', () => {
  const view = derive(run('running'), [event('intake', 'stage_done'), event('search')]);
  assert.equal(view.active, 'search');
  assert.equal(view.states.intake, 'done');
  assert.equal(view.states.search, 'running');
  assert.equal(view.states.report, 'waiting');
  assert.equal(view.done, 1);
});
test('intake-only completion does not claim that all six agents ran', () => {
  const view = derive(run('completed', false, {}), [event('intake', 'stage_done')]);
  assert.equal(view.total, 1);
  assert.equal(view.done, 1);
  assert.equal(view.states.search, 'skipped');
  assert.equal(view.states.report, 'skipped');
});
test('clarification, cancellation and failure stay visible', () => {
  assert.equal(derive(run('needs_clarification')).states.intake, 'attention');
  const paused = derive(run('needs_clarification'), [event('research')]);
  assert.ok(Object.values(paused.states).every(state => state !== 'running'));
  const stopped = derive(run('cancelled'), [event('search')]);
  assert.equal(stopped.states.search, 'stopped');
  assert.equal(stopped.states.report, 'waiting');
  const failed = derive(run('failed'), [event('research')]);
  assert.equal(failed.states.research, 'error');
  assert.equal(failed.states.report, 'waiting');
});
test('a critic can return to comparison without fictitious report completion', () => {
  const view = derive(run('running'), [event('intake', 'stage_done'), event('search', 'stage_done'),
    event('research', 'stage_done'), event('comparison', 'stage_done'), event('critique', 'stage_done'),
    event('comparison', 'revision_requested')]);
  assert.equal(view.active, 'comparison');
  assert.equal(view.states.comparison, 'running');
  assert.equal(view.states.report, 'waiting');
});
test('empty source result leaves unexecuted stages skipped', () => {
  const view = derive(run('completed', true, {search: {warnings: ['Источник недоступен'],
    coverage: {remote_failed: true}}}), [event('intake', 'stage_done'), event('search')]);
  assert.equal(view.states.search, 'attention');
  assert.equal(view.states.research, 'skipped');
  assert.equal(view.states.report, 'skipped');
  assert.equal(view.done, 2);
});


const searchSource = fs.readFileSync(require.resolve('../app/static/search.js'), 'utf8')
  .split('async function refreshLibrary()')[0];
function searchHarness() {
  const makeNode = (tag, text, classes) => ({
    tag, text, classes, children: [], value: '',
    append(...children) { this.children.push(...children.filter(Boolean)); },
    replaceChildren(...children) { this.children = children; },
    setAttribute() {},
  });
  const window = {};
  vm.runInNewContext(searchSource, {window, el: makeNode, URL});
  return (search) => {
    const root = makeNode('main');
    window.renderSearch(root, search);
    return root.children[0];
  };
}
const allText = (node) => [node.text, ...node.children.flatMap(allText)].filter(Boolean);
const act = id => ({id, number: 'А27-2054/2022', pages: [{page: 1, text: 'текст акта'}]});
const evidenceRow = (id, act_id) => ({id, act_id, text_verified: true, page: 1, quote: 'Цитата'});

test('results precede consolidated review and incomplete comparison reasons are concrete', () => {
  const result = searchHarness()({
    cases: [act('a'), act('b'), act('c'), {...act('d'), read_error: 'Текст недоступен'}],
    evidence: [evidenceRow('e1', 'a'), evidenceRow('e3', 'c')],
    comparisons: [
      {case_id: 'a', findings: [{text: 'Сопоставление (refs: 1; 2)', evidence_ids: ['e1']}]},
      {case_id: 'c', findings: []},
    ],
    report: {summary: 'Итог готов', conclusions: [{text: 'Вывод (ref: 1, 2)', evidence_ids: ['e1']}]},
    coverage: {history_complete: false, comparison_incomplete: true, unassessed_act_ids: ['b']},
    critique: {
      concerns: [
        'history_incomplete: история дела не завершена',
        'comparison_incomplete: сопоставление не завершено',
        'Полнота истории обжалования не подтверждена; окончательность акта неизвестна.',
        'Смысловая проверка моделью выполнена; результат должен подтвердить юрист.',
        'Особенность области применения.',
      ],
      issues: [{blocking: true, message: 'Отдельное блокирующее замечание.'}],
    },
    warnings: ['Ограничение источника.'],
  });
  const flattened = allText(result);
  assert.ok(flattened.indexOf('Предварительные выводы') <
    flattened.indexOf('Проверка и ограничения'));
  assert.ok(flattened.includes('Вывод'));
  assert.ok(flattened.includes('Сопоставление'));
  assert.ok(!flattened.some(t => /\(refs?\b/i.test(t)));
  assert.ok(flattened.includes('Источник · с. 1'));
  assert.equal(flattened.filter(t => t.includes('Полнота истории обжалования')).length, 1);
  assert.ok(flattened.includes('Сопоставления с цитатами: 1 из 4 актов.'));
  assert.ok(flattened.includes('текст акта не получен — 1; нет сверенных цитат — 1; ' +
    'сопоставление с цитатой не сохранено — 1.'));
  assert.ok(!flattened.some(t => /history_incomplete|comparison_incomplete/.test(t)));
  assert.ok(flattened.includes('Отдельное блокирующее замечание.'));
  assert.ok(flattened.includes('Ограничение источника.'));
});

test('bibliographic-only result does not invent a conclusion or comparison', () => {
  const result = searchHarness()({
    cases: [act('a')], evidence: [evidenceRow('e1', 'a')],
    report: {summary: 'Записка', conclusions: [], source_notes: ['e1']},
    coverage: {history_complete: true},
  });
  const flattened = allText(result);
  assert.ok(flattened.includes('Дословные фрагменты со страницами · 1'));
  assert.ok(!flattened.some(t => /Предварительные выводы|Сопоставления с цитатами|Полнота истории/.test(t)));
});
