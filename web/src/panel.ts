import type { Task } from "./types.ts"

export type Tab = "first" | "changes"

/** What the first tab is about. A task that needs nothing from the user has no first tab. */
export function firstTab(task: Task): "Question" | "Permission" | "Paused" | "Review" | "Failed" | null {
  if (task.state === "ready to review") return "Review"
  if (task.state === "failed") return "Failed"
  if (task.state !== "needs you" || !task.ask) return null
  return task.ask.kind === "question" ? "Question" : task.ask.kind === "paused" ? "Paused" : "Permission"
}

/** `reading`: the user went to the changes themselves, so a new question must not take them away. */
export function openTab(task: Task, reading: boolean): Tab {
  return firstTab(task) === null || reading ? "changes" : "first"
}

export function hasDot(task: Task): boolean {
  return task.state === "needs you"
}
