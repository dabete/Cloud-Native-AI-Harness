import type { Step, ToolCall } from "./types.ts"

export type Said = { key: string; who: "You" | "Coder" | "App"; text: string }
export type Did = { key: string; title: string; input: string; result: string | null }
export type Line = Said | Did

/** The conversation as the user reads it: what was said in full, and one line for each thing the Coder did. */
export function toLines(prompt: string, steps: Step[]): Line[] {
  const results = new Map(steps.filter(step => step.content.tool_call_id).map(step => [step.content.tool_call_id, step]))
  const lines: Line[] = [{ key: "prompt", who: "You", text: prompt }]
  for (const { number, kind, content } of steps) {
    if (content.tool_call_id) continue  // shown with its call
    if (content.content) {
      const who = kind === "model_reply" ? "Coder" : kind === "user_message" ? "You" : "App"
      lines.push({ key: `${number}`, who, text: content.content })
    }
    content.tool_calls?.forEach((call, i) => lines.push({ key: `${number}.${i}`, ...did(call, results.get(call.id)) }))
  }
  return lines
}

function did(call: ToolCall, step: Step | undefined): Omit<Did, "key"> {
  const text = call.function.arguments
  const args = read(text)
  const result = step ? step.content.content ?? "" : null
  return {
    title: title(call.function.name, args ?? {}, result, step?.kind === "user_answer"),
    input: args ? Object.entries(args).map(([name, value]) => `${name}: ${asText(value)}`).join("\n") : text,
    result,
  }
}

/** Not `${value}`: an object can lack toString, and that error would stop the whole page. */
function asText(value: unknown): string {
  return typeof value === "string" ? value : JSON.stringify(value)
}

/** The AI writes these arguments, so they can be anything. */
function read(text: string): Record<string, unknown> | null {
  try {
    const args = JSON.parse(text)
    return args && typeof args === "object" ? args : null
  } catch {
    return null
  }
}

function title(tool: string, args: Record<string, unknown>, result: string | null, answered: boolean): string {
  const file = asText(args.name ?? "a file")
  const command = asText(args.command ?? "a command")
  const refused = result?.includes("The user did not allow")
  const ended = result === null ? "" : outcome(result, tool === "run_command" || tool === "run_with_internet")
  switch (tool) {
    case "list_files": return `Listed the files${ended}`
    case "search": return `Searched for "${asText(args.text ?? "")}"${ended}`
    case "read_file": return `Read ${file}${ended}`
    case "edit_file": return `Edited ${file}${ended}`
    case "write_file": return `Wrote ${file}${ended}`
    case "delete_file": return `Deleted ${file}${ended}`
    case "run_command": return `Ran ${command}${ended}`
    case "ask_user":
      if (result === null) return "Asked you a question."
      return answered ? `Asked a question. You answered: ${short(result)}` : `Asked a question${ended}`
    case "ask_for_packages":
      if (result === null) return "Asked for packages."
      return answered ? `Asked for packages. You ${refused ? "refused" : "allowed them"}.` : `Asked for packages${ended}`
    case "run_with_internet":
      if (result === null) return "Asked to use the internet."
      return answered ? "Asked to use the internet. You refused." : `Ran ${command} with internet${ended}`
    default: return `${tool}${ended}`
  }
}

/** So that "Edited cli.py" is never said of an edit that failed. Only a command's result starts with Passed or Failed. */
function outcome(result: string, isCommand: boolean): string {
  if (result.startsWith("Not run")) return ": not run"
  if (result.startsWith("Error:") || (isCommand && result.startsWith("Failed"))) return ": failed"
  return isCommand && result.startsWith("Passed") ? ": passed" : ""
}

export function short(text: string): string {
  const line = text.replace(/\s+/g, " ").trim()
  return line.length > 80 ? `${line.slice(0, 80)}...` : line
}
