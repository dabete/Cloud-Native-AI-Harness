import assert from "node:assert/strict"
import { test } from "node:test"
import { news, over, pageTitle } from "../src/notify.ts"
import type { ListedTask } from "../src/types.ts"

const listed = (id: number, state: string): ListedTask => ({ id, prompt: `task ${id}`, state })
const ids = (tasks: ListedTask[]) => tasks.map(task => task.id)

test("nothing is news when the page opens", () => {
  assert.deepEqual(news(null, [listed(1, "needs you")], null), [])
})

test("a task that starts to need you, is ready or failed is news, and other changes are not", () => {
  const working = [1, 2, 3, 4, 5].map(id => listed(id, "working"))
  const now = [listed(1, "needs you"), listed(2, "ready to review"), listed(3, "failed"), listed(4, "working"), listed(5, "approved")]
  assert.deepEqual(ids(news(working, now, null)), [1, 2, 3])
})

test("the task being looked at is not news", () => {
  const before = [listed(1, "working"), listed(2, "working")]
  assert.deepEqual(ids(news(before, [listed(1, "needs you"), listed(2, "needs you")], 1)), [2])
})

test("a task that stays in its state is not news again, but one that asks again after working is", () => {
  const waiting = [listed(1, "needs you")]
  assert.deepEqual(news(waiting, waiting, null), [])
  assert.deepEqual(ids(news([listed(1, "working")], waiting, null)), [1])
  assert.deepEqual(ids(news([listed(1, "ready to review")], waiting, null)), [1])
})

test("a task that finished before the page heard of it is news", () => {
  assert.deepEqual(ids(news([], [listed(1, "failed")], null)), [1])
})

test("a notification is over when its task leaves that state, so the next question can show a new one", () => {
  const shown = new Map([[1, { state: "needs you" }], [2, { state: "needs you" }], [3, { state: "failed" }]])
  assert.deepEqual(over(shown, [listed(1, "working"), listed(2, "needs you"), listed(3, "failed")]), [1])
  assert.deepEqual(over(shown, []), [1, 2, 3])
})

test("the tab's title counts the tasks that need you", () => {
  assert.equal(pageTitle([listed(1, "needs you"), listed(2, "needs you"), listed(3, "failed")]), "(2) Needs you")
  assert.equal(pageTitle([listed(3, "working")]), "Coder")
})
