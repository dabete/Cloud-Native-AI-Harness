import assert from "node:assert/strict"
import { afterEach, test } from "node:test"
import { isGone, Refusal, startTask } from "../src/api.ts"

const real = globalThis.fetch
afterEach(() => { globalThis.fetch = real })

function answer(status: number, body: string) {
  const asked: { path: string; method?: string; body?: unknown }[] = []
  globalThis.fetch = (async (path: string, options: RequestInit = {}) => {
    asked.push({ path, method: options.method, body: options.body && JSON.parse(options.body as string) })
    return new Response(body, { status })
  }) as typeof fetch
  return asked
}

test("what the user writes goes in the body, not in the address", async () => {
  const asked = answer(200, '{"id": 7, "copy_id": "x"}')
  assert.equal((await startTask("Fix it")).id, 7)
  assert.deepEqual(asked, [{ path: "/coder-tasks", method: "POST", body: { prompt: "Fix it" } }])
})

test("a refusal carries the app's own words", async () => {
  answer(409, '{"detail": "Stop it first."}')
  await assert.rejects(startTask("x"), new Refusal("Stop it first."))
  answer(422, '{"detail": [{"loc": ["body", "prompt"], "msg": "Too long", "type": "x"}]}')
  await assert.rejects(startTask("x"), new Refusal("Too long"))
})

test("only a task the app does not know is gone", async () => {
  answer(404, "{}")
  assert.equal(await isGone(7), true)
  answer(500, "")
  assert.equal(await isGone(7), false)
  globalThis.fetch = async () => { throw new TypeError("fetch failed") }
  assert.equal(await isGone(7), false)
})

test("a broken answer or none is explained too", async () => {
  answer(500, "Internal Server Error")
  await assert.rejects(startTask("x"), new Refusal("The app could not do this (error 500)."))
  globalThis.fetch = async () => { throw new TypeError("fetch failed") }
  await assert.rejects(startTask("x"), new Refusal("The app did not answer."))
})
