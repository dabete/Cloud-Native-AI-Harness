// Every request the page makes. What the user writes always goes in the body: addresses end up in the server's log.
import type { Form } from "./settings.ts"
import type { AISettings, Internet, Packages } from "./types.ts"

/** The app said no, or did not answer. The message is shown to the user as it is. */
export class Refusal extends Error {}

async function request(method: string, path: string, body?: unknown): Promise<Response> {
  let answer: Response
  try {
    answer = await fetch(path, {
      method,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new Refusal("The app did not answer.")
  }
  if (!answer.ok) throw new Refusal(await reason(answer))
  return answer
}

async function reason(answer: Response): Promise<string> {
  try {
    const { detail } = await answer.json()
    if (typeof detail === "string") return detail
    return detail.map((problem: { msg: string }) => problem.msg).join(". ")
  } catch {
    return `The app could not do this (error ${answer.status}).`
  }
}

/** True only when the app answers that there is no such task, not when it does not answer. */
export async function isGone(id: number): Promise<boolean> {
  try {
    return (await fetch(`/coder-tasks/${id}`)).status === 404
  } catch {
    return false
  }
}

export type Project = { folder: string; trusted: boolean }

export async function getProject(): Promise<Project> {
  return (await request("GET", "/project")).json()
}
export const trustProject = (folder: string) => request("POST", "/project/trust", { folder })

export async function startTask(prompt: string): Promise<{ id: number }> {
  return (await request("POST", "/coder-tasks", { prompt })).json()
}

const act = (id: number, action: string, body: object = {}) => request("POST", `/coder-tasks/${id}/${action}`, body)

export const write = (id: number, text: string) => act(id, "write", { text })
export const stop = (id: number) => act(id, "stop")
export const carryOn = (id: number) => act(id, "continue")
export const discard = (id: number) => act(id, "discard")

// These name exactly what the user was shown, so the app can refuse if it has become something else.
export const answerPackages = (id: number, ask: Packages, allow: boolean, reason = "") =>
  act(id, "packages", { allow, reason, digest: ask.digest })
export const answerInternet = (id: number, ask: Internet, allow: boolean, reason = "") =>
  act(id, "internet", { allow, reason, ask_id: ask.id, key_name: ask.key ?? "", again: ask.cut_off ?? false })

/** Key names and the websites each works with. The app never gives a value back. */
export async function listKeys(): Promise<Record<string, string[]>> {
  return (await request("GET", "/keys")).json()
}
export const saveKey = (name: string, value: string, websites: string) =>
  request("PUT", `/keys/${encodeURIComponent(name)}`, { value, websites: websites.split(/[\s,]+/).filter(Boolean) })
export const removeKey = (name: string) => request("DELETE", `/keys/${encodeURIComponent(name)}`)

const typed = (form: Form) => ({
  address: form.address, key: form.key, no_key: form.noKey, model: form.model, message_tokens: Number(form.messageTokens),
})

export async function getAISettings(): Promise<AISettings> {
  return (await request("GET", "/ai-settings")).json()
}
export async function saveAISettings(form: Form): Promise<AISettings> {
  return (await request("PUT", "/ai-settings", typed(form))).json()
}
/** Tries what is in the form, without saving it. */
export async function testAISettings(form: Form): Promise<{ works: boolean; text: string }> {
  return (await request("POST", "/ai-settings/test", typed(form))).json()
}

export type Changes = { diff: string; savePoint: string | null }

/** The changes, with the save point they belong to: approving has to name it. */
export async function getChanges(id: number): Promise<Changes> {
  const answer = await request("GET", `/coder-tasks/${id}/changes`)
  return { diff: await answer.text(), savePoint: answer.headers.get("X-Save-Point") || null }
}

export async function approve(id: number, savePoint: string | null): Promise<{ changed?: string[]; clash?: string[]; note?: string | null }> {
  return (await act(id, "approve", { save_point: savePoint })).json()
}
