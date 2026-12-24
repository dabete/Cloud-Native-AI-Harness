import type { Ask, Task } from "./types.ts"

export type Tab = "first" | "changes"

/** What the user can answer now. A task that fails right after an answer still holds the old request. */
export function waitingFor(task: Task): Ask | null {
  return task.state === "needs you" ? task.ask : null
}

/** What the first tab is about. A task that needs nothing from the user has no first tab. */
export function firstTab(task: Task): "Question" | "Permission" | "Paused" | "Review" | "Failed" | null {
  if (task.state === "ready to review") return "Review"
  if (task.state === "failed") return "Failed"
  const ask = waitingFor(task)
  if (!ask) return null
  return ask.kind === "question" ? "Question" : ask.kind === "paused" ? "Paused" : "Permission"
}

/** `reading`: the user went to the changes themselves, so a new question must not take them away. */
export function openTab(task: Task, reading: boolean): Tab {
  return firstTab(task) === null || reading ? "changes" : "first"
}

export function hasDot(task: Task): boolean {
  return task.state === "needs you"
}
