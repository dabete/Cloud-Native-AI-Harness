import { useEffect, useReducer } from "react"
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

export function useLive(taskId: number | null): Live {
  const [live, update] = useReducer(join, empty)
  useEffect(() => {
    update({ type: "open" })
    const source = new EventSource(taskId === null ? "/events" : `/events?task=${taskId}`)
    const read = (event: Event) => JSON.parse((event as MessageEvent).data)
    source.onopen = () => update({ type: "connected", value: true })
    source.onerror = () => update({ type: "connected", value: false })
    source.addEventListener("tasks", event => update({ type: "tasks", tasks: read(event) }))
    source.addEventListener("task", event => update({ type: "task", task: read(event) }))
    source.addEventListener("step", event => update({ type: "step", step: read(event) }))
    return () => source.close()
  }, [taskId])
  return live
}
