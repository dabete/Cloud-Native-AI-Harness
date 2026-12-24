import { useEffect, useState } from "react"
import { getChanges, Refusal, type Changes as Loaded } from "./api.ts"
import { readDiff, type FileChange } from "./diff.ts"
import type { Task } from "./types.ts"

/** Loads the changes again whenever the task has a new save point. */
export function useChanges(task: Task, connected: boolean): { changes: Loaded | null; problem: string } {
  const [state, setState] = useState<{ changes: Loaded | null; problem: string }>({ changes: null, problem: "" })
  const gone = task.state === "discarded"
  useEffect(() => {
    if (gone || !connected) return
    let old = false  // a later request, or another task, has taken over
    getChanges(task.id).then(
      changes => { if (!old) setState({ changes, problem: "" }) },
      error => {
        if (!(error instanceof Refusal)) throw error
        if (!old) setState({ changes: null, problem: error.message })
      })
    return () => { old = true }
  }, [task.id, task.save_point, gone, connected])
  return gone ? { changes: null, problem: "The copy and its changes were deleted when you discarded the task." } : state
}

export function Changes({ changes, problem }: { changes: Loaded | null; problem: string }) {
  if (!changes) return <p>{problem || "Loading the changes..."}</p>
  const files = readDiff(changes.diff)
  if (files.length === 0) return <p>No changes yet.</p>
  return files.map(file => <File key={file.name} file={file} />)
}

function File({ file }: { file: FileChange }) {
  const [open, setOpen] = useState(file.lines.length <= 400)  // so that one huge file does not bury the others
  return (
    <details className="file" open={open} onToggle={event => setOpen(event.currentTarget.open)}>
      <summary><code>{file.name}</code>{file.note && ` (${file.note})`}{!open && file.lines.length > 0 && `, ${file.lines.length} lines`}</summary>
      {open && (file.lines.length > 0
        ? <pre tabIndex={0}>{file.lines.map((line, i) => <span key={i} className={line.type}>{line.text}{"\n"}</span>)}</pre>
        : <p>No lines to show.</p>)}
    </details>
  )
}
