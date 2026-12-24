import { useEffect, useReducer } from "react"
import { isGone } from "./api.ts"
import type { ListedTask, Step, Task } from "./types.ts"

export type Live = { connected: boolean; tasks: ListedTask[]; task: Task | null; steps: Step[] }

export type Update =
  | { type: "step"; step: Step }
  | { type: "task"; task: Task }
  | { type: "tasks"; tasks: ListedTask[] }
  | { type: "connected"; value: boolean }
  | { type: "open" }  // another task was chosen

export const empty: Live = { connected: false, tasks: [], task: null, steps: [] }

export function join(live: Live, update: Update): Live {
  switch (update.type) {
    case "step": {
      const last = live.steps.at(-1)?.number ?? 0
      return update.step.number > last ? { ...live, steps: [...live.steps, update.step] } : live
    }
    case "task": return { ...live, task: update.task }
    case "tasks": return { ...live, tasks: update.tasks }
    case "connected": return { ...live, connected: update.value }
    case "open": return { ...live, task: null, steps: [] }
  }
}

const GROUPS: [string, string[]][] = [
  ["Needs you", ["needs you"]],
  ["Working", ["working"]],
  ["Ready to review", ["ready to review"]],
  ["Failed", ["failed"]],
  ["Finished", ["approved", "discarded"]],
]

export function groups(tasks: ListedTask[]): { name: string; tasks: ListedTask[] }[] {
  return GROUPS
    .map(([name, states]) => ({ name, tasks: tasks.filter(task => states.includes(task.state)) }))
    .filter(group => group.tasks.length > 0)
}

export function eventsAddress(taskId: number | null, steps: Step[]): string {
  return taskId === null ? "/events" : `/events?task=${taskId}&after=${steps.at(-1)?.number ?? 0}`
}

export function useLive(taskId: number | null): Live {
  const [live, update] = useReducer(join, empty)
  useEffect(() => {
    update({ type: "open" })
    const seen: Step[] = []
    let source: EventSource
    let again: ReturnType<typeof setTimeout>
    const read = (event: Event) => JSON.parse((event as MessageEvent).data)
    function connect() {
      source = new EventSource(eventsAddress(taskId, seen))
      source.onopen = () => update({ type: "connected", value: true })
      source.onerror = () => {
        update({ type: "connected", value: false })
        // the browser tries again by itself after a lost connection, but gives up after an error answer
        if (source.readyState !== EventSource.CLOSED) return
        again = setTimeout(connect, 3000)
        // an address can name a task that is not there, such as an old bookmark
        if (taskId !== null) void isGone(taskId).then(gone => { if (gone) location.hash = "" })
      }
      source.addEventListener("tasks", event => update({ type: "tasks", tasks: read(event) }))
      source.addEventListener("task", event => update({ type: "task", task: read(event) }))
      source.addEventListener("step", event => {
        seen.push(read(event))
        update({ type: "step", step: seen.at(-1)! })
      })
    }
    connect()
    return () => {
      clearTimeout(again)
      source.close()
    }
  }, [taskId])
  return live
}
