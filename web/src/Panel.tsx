import { useState } from "react"
import { Ask } from "./Ask.tsx"
import { firstTab, hasDot, openTab } from "./panel.ts"
import type { Task } from "./types.ts"

type Props = {
  task: Task; steps: number; connected: boolean
  drafts: Record<string, string>; setDraft: (name: string, text: string) => void
}

export function Panel({ task, steps, connected, drafts, setDraft }: Props) {
  const [reading, setReading] = useState(false)
  const first = firstTab(task)
  const open = openTab(task, reading)
  // names one question, so what was typed for it is never sent as the answer to another
  const ask = task.ask
  const question = `${task.id} ${first} ${!ask || ask.kind === "paused" ? steps : ask.kind === "internet" ? ask.id : ask.call_id}`
  return (
    <>
      <div className="tabs" role="tablist">
        {first && <button role="tab" aria-selected={open === "first"} className={hasDot(task) ? "needs-you" : undefined}
                          onClick={() => setReading(false)}>{first}</button>}
        <button role="tab" aria-selected={open === "changes"} onClick={() => setReading(true)}>
          {first === "Review" ? "Changes" : "Changes so far"}</button>
      </div>
      <div className="scroll" role="tabpanel">
        {open === "first" && first !== "Review" &&
          <Ask key={question} task={task} connected={connected} draft={drafts[question] ?? ""}
               setDraft={text => setDraft(question, text)} />}
      </div>
    </>
  )
}
