import type { Register } from 'claude-code'

// Opt-in companion only. Never replace a manual, automatic or unrelated clear.
export const register: Register = on => {
  let clearing = false
  on('session.compact', { trigger: 'plugin' }, (_, event, next) => {
    if (!clearing) return next(event)
    return { messages: [{ role: 'user', text: 'Context cleared.', toolUses: [] }] }
  })

  on('turn.complete', async ($, event, next) => {
    const done = await next(event)
    if (event.agentId !== undefined || event.reason !== 'answer' || clearing) return done
    clearing = true
    try {
      const { skip } = await $.session.compact()
      $.ui.status(skip ? `Optimus: clear skipped: ${skip}` : 'Optimus: context cleared')
    } catch (err) {
      $.ui.status(`Optimus: clear failed: ${String(err).slice(0, 400)}`)
    } finally {
      clearing = false
    }
    return done
  })
}
