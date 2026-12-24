import type { AISettings } from "./types.ts"

export type Form = { address: string; key: string; noKey: boolean; model: string; messageTokens: string }

export function toForm(saved: AISettings): Form {
  return { address: saved.address ?? "", key: "", noKey: saved.set_up && !saved.has_key, model: saved.model ?? "",
    messageTokens: String(saved.message_tokens ?? 6000) }
}

/** The app checks this too: a key never goes to an address it was not given for. */
export function keyHint(form: Form, saved: AISettings): string {
  if (!saved.set_up || form.noKey || form.key) return ""
  if (form.address.trim().replace(/\/+$/, "") !== saved.address) return "New address: type its key."
  return saved.has_key ? "A key is saved. Leave empty to keep it." : ""
}

function host(address: string): string {
  try {
    return new URL(address).host
  } catch {
    return address
  }
}

export function inUse(saved: AISettings): string {
  if (!saved.address) return "No AI is set up yet."
  const tested = saved.tested ? `${saved.tested.text} Tested ${new Date(saved.tested.at).toLocaleString()}.` : "Not tested."
  return `In use now: ${saved.model} at ${host(saved.address)}. ${tested}`
}
