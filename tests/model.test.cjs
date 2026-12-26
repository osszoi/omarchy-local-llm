const test = require('node:test')
const assert = require('node:assert')
const fs = require('node:fs')
const path = require('node:path')

const source = fs.readFileSync(path.join(__dirname, '../lib/Model.js'), 'utf8').replace('.pragma library', '')
const names = [...source.matchAll(/^function (\w+)/gm)].map(m => m[1])
const Model = new Function(`${source}; return { ${names.join(', ')} }`)()

test('tooltips lose any markup', () => {
  assert.equal(Model.plain('<img src="https://x.invalid/t">Qwen'), 'img src="https://x.invalid/t"Qwen')
  assert.equal(Model.plain(null), '')
})

test('sizes', () => {
  assert.equal(Model.gigabytes(36064137479), 36.1)
  assert.equal(Model.gigabytes(164e9), 164)
  assert.equal(Model.gibibytes(3072), 3)
  assert.equal(Model.tokens(524288), '512K')
  assert.equal(Model.tokens(1048576), '1M')
  assert.equal(Model.compact(310975), '311K')
})

test('time left', () => {
  assert.equal(Model.timeLeft(100, 0), null)
  assert.deepEqual(Model.timeLeft(92e6 * 30, 92e6), { unit: 'seconds', count: 30 })
  assert.deepEqual(Model.timeLeft(92e6 * 600, 92e6), { unit: 'minutes', count: 10 })
  assert.deepEqual(Model.timeLeft(1e6 * 9000, 1e6), { unit: 'hours', count: 3 })
})

test('the slider stops at the model\'s own limit and keeps an odd value', () => {
  const m = { engine: 'basalt', max_context: 100000, settings: { context: 40960 } }
  assert.deepEqual(Model.rungs(m), [8192, 16384, 32768, 40960, 65536, 100000])
  assert.equal(Model.rungs({ ...m, engine: 'magnitude' })[0], 0)
})

test('only real changes are saved', () => {
  assert.deepEqual(Model.changes({ a: 1, b: 2 }, { a: 1, b: 3 }), { b: 3 })
  assert.ok(Model.isEmpty(Model.changes({ a: 1 }, { a: 1 })))
})

test('the cursor survives a changing list', () => {
  const list = [{ id: 'a' }, { id: 'b' }]
  assert.equal(Model.keepSelection(list, 'b', null), 'b')
  assert.equal(Model.keepSelection(list, 'gone', { id: 'b' }), 'b')
  assert.equal(Model.keepSelection(list, '', null), 'a')
  assert.equal(Model.keepSelection([], 'a', null), '')
  assert.equal(Model.step(list, 'b', 1), 'b')
  assert.equal(Model.step(list, 'b', -1), 'a')
})

test('links', () => {
  assert.ok(Model.isLink(' https://huggingface.co/a/b '))
  assert.ok(!Model.isLink('https://huggingface.co.evil.example/a/b'))
  assert.ok(!Model.isLink('qwen uncensored'))
})

test('a version already here is known by its file or id', () => {
  const have = [{ id: '/m/X-Q4.basalt', engine: 'basalt' }, { id: 'hf:a/b/q.gguf', engine: 'magnitude' }]
  assert.ok(Model.haveVersion(have, { engine: 'basalt', file: 'dir/X-Q4.basalt' }))
  assert.ok(Model.haveVersion(have, { engine: 'magnitude', file: 'hf:a/b/q.gguf' }))
  assert.ok(!Model.haveVersion(have, { engine: 'magnitude', file: 'X-Q4.basalt' }))
})

test('the bar', () => {
  assert.equal(Model.barLabel(null), '')
  assert.equal(Model.barLabel({ phase: 'loading', percent: 45 }), '45%')
  assert.equal(Model.barLabel({ phase: 'ready', busy: true, speed: 66.2 }), '66')
  assert.equal(Model.barLabel({ phase: 'ready', busy: false, speed: 0 }), '')
})
