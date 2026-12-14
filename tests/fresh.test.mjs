// Node 22.18+ strips the type-only import. No Claude account or model needed.
import assert from 'node:assert/strict'
import test from 'node:test'
import { register } from '../extras/fresh/hooks/register.ts'

function setup() {
  const hooks = {}
  const status = []
  register((name, ...args) => {
    if (name === 'session.compact') assert.deepEqual(args[0], { trigger: 'plugin' })
    hooks[name] = args.at(-1)
  })
  const runtime = { ui: { status: text => status.push(text) }, session: {} }
  const finish = event => hooks['turn.complete'](runtime, event, async () => 'done')
  const compact = () => hooks['session.compact'](runtime, {}, () => 'normal')
  return { status, runtime, finish, compact }
}

test('only an answered main turn uses the empty replacement, once', async () => {
  const { runtime, finish, compact, status } = setup()
  const answer = { reason: 'answer' }
  assert.equal(await compact(), 'normal')
  for (const event of [{ reason: 'error' }, { reason: 'refusal' }, { ...answer, agentId: 'child' }]) {
    assert.equal(await finish(event), 'done')
  }
  assert.deepEqual(status, [])
  runtime.session.compact = async () => {
    assert.deepEqual(await compact(), { messages: [{ role: 'user', text: 'Context cleared.', toolUses: [] }] })
    assert.equal(await finish(answer), 'done') // re-entry must not clear twice
    return {}
  }
  assert.equal(await finish(answer), 'done')
  assert.equal(await compact(), 'normal')
  assert.deepEqual(status, ['Optimus: context cleared'])
})

test('a failed or skipped clear leaves the answer and normal compaction intact', async () => {
  const { runtime, finish, compact, status } = setup()
  runtime.session.compact = async () => { throw new Error('headless') }
  assert.equal(await finish({ reason: 'answer' }), 'done')
  assert.match(status[0], /failed: Error: headless/)
  runtime.session.compact = async () => ({ skip: 'busy' })
  assert.equal(await finish({ reason: 'answer' }), 'done')
  assert.match(status[1], /skipped: busy/)
  assert.equal(await compact(), 'normal')
})
