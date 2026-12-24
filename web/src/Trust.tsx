import { useEffect, useState, type ReactNode } from "react"
import { useAction } from "./action.ts"
import { getProject, trustProject, type Project } from "./api.ts"

/** Asks once for each project whether the user trusts it, before showing what is inside. */
export function Trust({ children }: { children: ReactNode }) {
  const [project, setProject] = useState<Project | null>(null)
  const { busy, refusal, run } = useAction(0)
  const read = async () => setProject(await getProject())
  useEffect(() => void run(read), [])
  if (project?.trusted) return children
  return (
    <div className="scroll">
      {project && <>
        <h2>Do you trust this project?</h2>
        <pre>{project.folder}</pre>
        <p>The Coder will run its code in a sandbox, and its text will be sent to your AI.</p>
        <div className="row">
          <button className="go" disabled={busy}
                  onClick={() => void run(async () => { await trustProject(project.folder); await read() })}>Yes, I trust it</button>
          <a className="button" href="#">Not now</a>
        </div>
      </>}
      {refusal && <p className="refusal" role="alert">{refusal}</p>}
    </div>
  )
}
