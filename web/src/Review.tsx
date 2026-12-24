import { useState } from "react"
import { useAction } from "./action.ts"
import { approve, write, type Changes } from "./api.ts"
import { Discard } from "./Ask.tsx"
import { label, readDiff, testsText } from "./diff.ts"
import type { Task } from "./types.ts"

export function Tests({ task }: { task: Task }) {
  const output = task.tests.after?.output
  return (
    <div className="tests">
      <h2>Tests</h2>
      {testsText(task).map((line, i) => <p key={i} className="words">{line}</p>)}
      {output && <details><summary>Output</summary><pre>{output}</pre></details>}
    </div>
  )
}

export function Review({ task, changes, problem }: { task: Task; changes: Changes | null; problem: string }) {
  const names = changes ? readDiff(changes.diff).map(label) : []
  return (
    <>
      <h2>Summary</h2>
      <p className="words">{task.summary ?? "The Coder wrote no summary."}</p>
      <Tests task={task} />
      <h2>Changes</h2>
      <p className="words">{changes ? names.length === 0 ? "None." : `${names.length === 1 ? "1 file" : `${names.length} files`}: ${names.join(", ")}` : problem || "Loading the changes..."}</p>
    </>
  )
}

/** Approves exactly the changes that were loaded and shown, and says what happened to the user's files. */
export function useApprove(task: Task, changes: Changes | null, done: (notice: string) => void) {
  return async () => {
    const { changed, clash, note } = await approve(task.id, changes!.savePoint)
    done(clash
      ? `You both changed ${clash.join(", ")}. Nothing was applied, and the Coder is fitting its changes around yours.`
      : `Approved. These files changed in your project: ${changed!.join(", ")}.${note ? `\n${note}` : ""}`)
  }
}

/** Below both tabs of a finished task. */
export function Decide({ task, changes, connected, draft, setDraft, done }: {
  task: Task; changes: Changes | null; connected: boolean; draft: string; setDraft: (text: string) => void
  done: (notice: string) => void
}) {
  const [asking, setAsking] = useState(false)
  const { busy, refusal, run } = useAction()
  const approveIt = useApprove(task, changes, done)
  const off = busy || !connected
  return (
    <div className="decide">
      {asking && <label>What should change?
        <textarea rows={3} maxLength={4000} autoFocus value={draft} onChange={event => setDraft(event.target.value)} /></label>}
      <div className="row">
        {asking
          ? <>
              <button className="go" disabled={off || !draft.trim()}
                      onClick={() => void run(async () => { await write(task.id, draft); setDraft("") })}>Send</button>
              <button className="quiet" onClick={() => setAsking(false)}>Back</button>
            </>
          : <>
              <button className="go" disabled={off || !changes} onClick={() => void run(approveIt)}>Approve</button>
              <button disabled={off} onClick={() => setAsking(true)}>Ask for changes</button>
              <Discard task={task} off={off} act={action => void run(action)} />
            </>}
      </div>
      {refusal && <p className="refusal" role="alert">{refusal}</p>}
    </div>
  )
}
