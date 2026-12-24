import assert from "node:assert/strict"
import { afterEach, test } from "node:test"
import { saveAISettings, testAISettings } from "../src/api.ts"
import { inUse, keyHint, toForm } from "../src/settings.ts"
import type { AISettings } from "../src/types.ts"

const none: AISettings = { set_up: false, address: null, model: null, message_tokens: null, has_key: false,
  tested: null, problem: null, paused_tasks: 0 }
const saved: AISettings = { ...none, set_up: true, address: "https://a.example/v1", model: "m", message_tokens: 9000,
  has_key: true }

const real = globalThis.fetch
afterEach(() => { globalThis.fetch = real })

test("the form starts with what is saved, and never with a key", () => {
  assert.deepEqual(toForm(saved), { address: "https://a.example/v1", key: "", noKey: false, model: "m", messageTokens: "9000" })
  assert.equal(toForm({ ...saved, has_key: false }).noKey, true)
  assert.deepEqual(toForm(none), { address: "", key: "", noKey: false, model: "", messageTokens: "6000" })
})

test("the hint says when the saved key stays and when it must be typed again", () => {
  const form = toForm(saved)
  assert.equal(keyHint(form, saved), "A key is saved. Leave empty to keep it.")
  assert.equal(keyHint({ ...form, address: " https://a.example/v1/ " }, saved), "A key is saved. Leave empty to keep it.")
  assert.equal(keyHint({ ...form, address: "https://b.example/v1" }, saved), "New address: type its key.")
  assert.equal(keyHint({ ...form, address: "https://b.example/v1", key: "x" }, saved), "")
  assert.equal(keyHint({ ...form, address: "https://b.example/v1", noKey: true }, saved), "")
  assert.equal(keyHint(toForm(none), none), "")
})

test("the line about what is in use never claims more than was tested", () => {
  assert.equal(inUse(none), "No AI is set up yet.")
  assert.equal(inUse(saved), "In use now: m at a.example. Not tested.")
  // an address the browser cannot read must not take the page down
  assert.equal(inUse({ ...saved, address: "http://xn--/v1" }), "In use now: m at http://xn--/v1. Not tested.")
  const at = "2026-12-24T13:05:00+00:00"
  const tested = { works: true, text: "Works: it answers and can use tools.", at }
  assert.equal(inUse({ ...saved, tested }),
    `In use now: m at a.example. Works: it answers and can use tools. Tested ${new Date(at).toLocaleString()}.`)
})

test("the key goes in the body, not in the address", async () => {
  const asked: { path: string; method?: string; body: unknown }[] = []
  globalThis.fetch = (async (path: string, options: RequestInit) => {
    asked.push({ path, method: options.method, body: JSON.parse(options.body as string) })
    return new Response("{}")
  }) as typeof fetch
  const form = { ...toForm(saved), key: "secret" }
  await saveAISettings(form)
  await testAISettings(form)
  const body = { address: "https://a.example/v1", key: "secret", no_key: false, model: "m", message_tokens: 9000 }
  assert.deepEqual(asked, [{ path: "/ai-settings", method: "PUT", body }, { path: "/ai-settings/test", method: "POST", body }])
})
