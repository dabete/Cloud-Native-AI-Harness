import { useEffect, useState } from "react"
import { Ask } from "./Ask.tsx"
import { Changes, useChanges } from "./Changes.tsx"
import { firstTab, hasDot, openTab, waitingFor } from "./panel.ts"
import { Decide, Review } from "./Review.tsx"
import type { Task } from "./types.ts"

type Props = {
  task: Task; steps: number; connected: boolean
  drafts: Record<string, string>; setDraft: (name: string, text: string) => void
  wide: boolean; setWide: (wide: boolean) => void
}

export function Panel({ task, steps, connected, drafts, setDraft, wide, setWide }: Props) {
  const [reading, setReading] = useState(false)
  const [notice, setNotice] = useState("")  // what approving did
  const loaded = useChanges(task, connected)
  const first = firstTab(task)
  const open = openTab(task, reading)
  const ask = waitingFor(task)
  useEffect(() => { if (first) setNotice("") }, [first])  // it was about the work before this
  // names one question, so what was typed for it is never sent as the answer to another
  const question = `${task.id} ${first} ${!ask || ask.kind === "paused" ? steps : ask.kind === "internet" ? ask.id : ask.call_id}`
  const shared = {
    task, connected, changes: loaded.changes, done: setNotice,
    draft: drafts[question] ?? "", setDraft: (text: string) => setDraft(question, text),
  }
  return (
    <>
      <div className="tabs" role="tablist">
        {first && <button role="tab" aria-selected={open === "first"} className={hasDot(task) ? "needs-you" : undefined}
                          onClick={() => setReading(false)}>{first}</button>}
        <button role="tab" aria-selected={open === "changes"} onClick={() => setReading(true)}>
          {first === "Review" ? "Changes" : "Changes so far"}</button>
        <button className="wider" onClick={() => setWide(!wide)}>{wide ? "Narrower" : "Wider"}</button>
      </div>
      <div className="scroll" role="tabpanel" key={open} onScroll={open === "changes" ? () => setReading(true) : undefined}>
        {!first && notice && <p className="notice" role="status">{notice}</p>}
        {open === "changes" ? <Changes {...loaded} />
          : first === "Review" ? <Review task={task} {...loaded} />
          : <Ask key={question} {...shared} />}
      </div>
      {first === "Review" && <Decide key={question} {...shared} />}
    </>
  )
}
