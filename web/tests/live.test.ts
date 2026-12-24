import assert from "node:assert/strict"
import { test } from "node:test"
import { empty, eventsAddress, groups, join, type Live } from "../src/live.ts"
import type { ListedTask, Step, Task } from "../src/types.ts"

const step = (number: number): Step => ({ number, kind: "model_reply", content: { role: "assistant", content: `step ${number}` } })
const listed = (id: number, state: string): ListedTask => ({ id, prompt: `task ${id}`, state })

test("steps are added in order and one already shown is ignored", () => {
  const live = [1, 2, 3, 3, 2].reduce<Live>((now, n) => join(now, { type: "step", step: step(n) }), empty)
  assert.deepEqual(live.steps.map(s => s.number), [1, 2, 3])
})

test("opening another task clears its steps and state but keeps the list", () => {
  const live: Live = { connected: true, tasks: [listed(1, "working")], task: { id: 1 } as Task, steps: [step(1)] }
  assert.deepEqual(join(live, { type: "open" }), { ...live, task: null, steps: [] })
})

test("the newest list, state and connection replace the old ones", () => {
  let live = join(empty, { type: "tasks", tasks: [listed(1, "working")] })
  live = join(live, { type: "tasks", tasks: [listed(2, "failed")] })
  live = join(live, { type: "task", task: { id: 2 } as Task })
  live = join(live, { type: "connected", value: true })
  assert.deepEqual(live, { connected: true, tasks: [listed(2, "failed")], task: { id: 2 }, steps: [] })
})

test("groups come in order, empty ones are left out, and Finished holds approved and discarded", () => {
  const tasks = [listed(1, "discarded"), listed(2, "working"), listed(3, "needs you"), listed(4, "approved"), listed(5, "failed")]
  assert.deepEqual(groups(tasks).map(g => [g.name, g.tasks.map(t => t.id)]),
    [["Needs you", [3]], ["Working", [2]], ["Failed", [5]], ["Finished", [1, 4]]])
  assert.deepEqual(groups([listed(1, "ready to review")])[0].name, "Ready to review")
})

test("connecting again asks for what follows the last step", () => {
  assert.equal(eventsAddress(7, [step(1), step(2)]), "/events?task=7&after=2")
  assert.equal(eventsAddress(7, []), "/events?task=7&after=0")
  assert.equal(eventsAddress(null, []), "/events")
})
