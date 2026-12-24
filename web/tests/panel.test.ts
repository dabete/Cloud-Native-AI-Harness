import assert from "node:assert/strict"
import { afterEach, test } from "node:test"
import { answerInternet, answerPackages, saveKey } from "../src/api.ts"
import { firstTab, hasDot, openTab, waitingFor } from "../src/panel.ts"
import type { Ask, Internet, Packages, Task } from "../src/types.ts"

const task = (state: string, ask: Partial<Ask> | null = null) => ({ id: 7, state, ask }) as Task
const asking = task("needs you", { kind: "question" })

test("the first tab follows what the task needs", () => {
  assert.deepEqual([asking, task("needs you", { kind: "packages" }), task("needs you", { kind: "internet" }),
    task("needs you", { kind: "paused" }), task("ready to review"), task("failed"), task("working"), task("approved"),
    task("discarded")].map(firstTab),
  ["Question", "Permission", "Permission", "Paused", "Review", "Failed", null, null, null])
})

test("a request left over from before a failure is no longer waiting", () => {
  assert.equal(waitingFor(asking), asking.ask)
  assert.equal(waitingFor(task("failed", { kind: "packages" })), null)
  assert.equal(waitingFor(task("working", { kind: "internet" })), null)
})

test("a new question opens its tab, but does not move someone reading the changes", () => {
  assert.equal(openTab(asking, false), "first")
  assert.equal(openTab(asking, true), "changes")
  assert.equal(hasDot(asking), true)
})

test("a task with nothing to ask has only the changes", () => {
  assert.equal(openTab(task("working"), false), "changes")
  assert.equal(hasDot(task("working")), false)
  assert.equal(hasDot(task("ready to review")), false)
})

const real = globalThis.fetch
afterEach(() => { globalThis.fetch = real })
function sent() {
  const requests: [string, unknown][] = []
  globalThis.fetch = (async (path: string, options: RequestInit) => {
    requests.push([`${options.method} ${path}`, JSON.parse(options.body as string)])
    return new Response("null")
  }) as typeof fetch
  return requests
}

test("allowing the internet names the request, its key, and a second run", async () => {
  const requests = sent()
  const ask = { kind: "internet", id: "ab" } as Internet
  await answerInternet(7, ask, true)
  await answerInternet(7, { ...ask, key: "A_KEY", cut_off: true }, true)
  await answerInternet(7, ask, false, "No")
  assert.deepEqual(requests, [
    ["POST /coder-tasks/7/internet", { allow: true, reason: "", ask_id: "ab", key_name: "", again: false }],
    ["POST /coder-tasks/7/internet", { allow: true, reason: "", ask_id: "ab", key_name: "A_KEY", again: true }],
    ["POST /coder-tasks/7/internet", { allow: false, reason: "No", ask_id: "ab", key_name: "", again: false }]])
})

test("allowing packages names the list that was shown", async () => {
  const requests = sent()
  await answerPackages(7, { kind: "packages", digest: "d1" } as Packages, true)
  assert.deepEqual(requests, [["POST /coder-tasks/7/packages", { allow: true, reason: "", digest: "d1" }]])
})

test("a key's value is only in the body, and its websites can be written any way", async () => {
  const requests = sent()
  await saveKey("A_KEY", "secret-value", " api.a.com, b.com\nc.com ")
  assert.deepEqual(requests, [["PUT /keys/A_KEY", { value: "secret-value", websites: ["api.a.com", "b.com", "c.com"] }]])
})
