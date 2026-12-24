import { useEffect, useRef, useState } from "react"
import { short } from "./lines.ts"
import { empty } from "./live.ts"
import type { ListedTask } from "./types.ts"

const TITLES: Record<string, string> = {
  "needs you": "The Coder needs you", "ready to review": "Ready to review", failed: "A task failed",
}

/** The tasks that have just begun to need the user. `before` is null when the page has only just opened, and
 *  `looking` is the task the user is looking at now. */
export function news(before: ListedTask[] | null, now: ListedTask[], looking: number | null): ListedTask[] {
  if (before === null) return []
  const states = new Map(before.map(task => [task.id, task.state]))
  return now.filter(task => task.state in TITLES && states.get(task.id) !== task.state && task.id !== looking)
}

/** The tasks whose notification no longer says how they are. */
export function over(shown: Map<number, { state: string }>, now: ListedTask[]): number[] {
  const states = new Map(now.map(task => [task.id, task.state]))
  return [...shown].filter(([id, { state }]) => states.get(id) !== state).map(([id]) => id)
}

export function pageTitle(tasks: ListedTask[]): string {
  const count = tasks.filter(task => task.state === "needs you").length
  return count > 0 ? `(${count}) Needs you` : "Coder"
}

/** Returns what turns notifications on, or null when the browser has none or the user has already answered. */
export function useNotifications(tasks: ListedTask[], open: number | null): (() => void) | null {
  const supported = "Notification" in window
  const [asked, setAsked] = useState(!supported || Notification.permission !== "default")
  const showing = useRef(new Map<number, { state: string; close: () => void }>())
  const before = useRef<ListedTask[] | null>(null)
  useEffect(() => {
    if (tasks === empty.tasks) return  // the list has not arrived yet
    document.title = pageTitle(tasks)
    // closed, because a second question replacing an open notification would appear without a pop-up
    for (const id of over(showing.current, tasks)) {
      showing.current.get(id)?.close()
      showing.current.delete(id)
    }
    const looking = document.visibilityState === "visible" && document.hasFocus() ? open : null
    for (const task of news(before.current, tasks, looking)) {
      if (!supported || Notification.permission !== "granted") break
      // two open tabs use the same tag, so the user gets one notification
      const shown = new Notification(TITLES[task.state], { body: short(task.prompt), tag: `${task.id} ${task.state}` })
      showing.current.set(task.id, { state: task.state, close: () => shown.close() })
      shown.onclick = () => {
        window.focus()
        location.hash = `${task.id}`
        shown.close()
      }
    }
    before.current = tasks
  }, [tasks])
  return asked ? null : () => void Notification.requestPermission().then(() => setAsked(true))
}
