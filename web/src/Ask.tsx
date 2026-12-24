import { useEffect, useRef, useState, type ReactNode } from "react"
import { useAction } from "./action.ts"
import { answerInternet, answerPackages, carryOn, discard, listKeys, write, type Changes } from "./api.ts"
import { SaveKey } from "./Keys.tsx"
import { Tests, useApprove } from "./Review.tsx"
import { waitingFor } from "./panel.ts"
import type { Internet, Packages, Task } from "./types.ts"

type Props = {
  task: Task; connected: boolean; draft: string; setDraft: (text: string) => void
  changes: Changes | null; done: (notice: string) => void
}

/** Everything the user can answer. The API's `can` decides which buttons exist. */
export function Ask({ task, connected, draft, setDraft, changes, done }: Props) {
  const ask = waitingFor(task)
  const { busy, refusal, run } = useAction()
  const off = busy || !connected
  const approveIt = useApprove(task, changes, done)
  const act = (action: () => Promise<unknown>) => void run(async () => { await action(); setDraft("") })
  const box = (label: string, optional = false) => (
    <label>{label}<textarea rows={3} maxLength={4000} required={!optional} value={draft}
                            onChange={event => setDraft(event.target.value)} /></label>
  )
  const send = (label: string) => (
    <button className="go" disabled={off || !draft.trim()} onClick={() => act(() => write(task.id, draft))}>{label}</button>
  )
  const last = <Discard task={task} off={off} act={act} />
  let body: ReactNode
  if (ask?.kind === "question") {
    body = <>
      <h2>The Coder has a question</h2>
      <p className="words">{ask.question}</p>
      {box("Your answer")}
      <div className="row">{send("Send answer")}{last}</div>
    </>
  } else if (ask?.kind === "packages") {
    body = <Permission {...{ task, off, act, box, send, last, draft }} allowLabel="Allow"
                       answer={(allow, reason) => answerPackages(task.id, ask, allow, reason)}>
      <PackageList ask={ask} />
    </Permission>
  } else if (ask?.kind === "internet") {
    body = <InternetRequest {...{ task, ask, off, act, box, send, last, draft }} />
  } else {
    const failed = task.state === "failed"
    const typed = draft.trim() !== ""  // continuing or approving would drop these words
    body = <>
      <h2>{failed ? "The task failed" : "The Coder paused"}</h2>
      <p className="words">{failed ? task.reason : ask?.reason}</p>
      {!failed && <Tests task={task} />}
      {box("Tell the Coder what to do next, or let it continue", true)}
      <div className="row">
        {send("Send")}
        {task.can.includes("continue") && <button disabled={off || typed} onClick={() => act(() => carryOn(task.id))}>Continue</button>}
        {task.can.includes("approve") && <button disabled={off || typed || !changes} onClick={() => act(approveIt)}>Approve the work so far</button>}
        {last}
      </div>
      {typed && <p>Send your message, or clear it to use the other buttons.</p>}
    </>
  }
  return <>{body}{refusal && <p className="refusal" role="alert">{refusal}</p>}</>
}

type Shared = {
  task: Task; off: boolean; draft: string; act: (action: () => Promise<unknown>) => void
  box: (label: string, optional?: boolean) => ReactNode; send: (label: string) => ReactNode; last: ReactNode
}

/** Allow, refuse, or write something else. */
function Permission({ children, allowLabel, allowOff = false, answer, off, draft, act, box, send, last }: Shared & {
  children: ReactNode; allowLabel: string; allowOff?: boolean; answer: (allow: boolean, reason?: string) => Promise<unknown>
}) {
  const [writing, setWriting] = useState<"refuse" | "write" | null>(null)
  return (
    <>
      {children}
      {writing === null
        ? <div className="row">
            <button className="go" disabled={off || allowOff} onClick={() => act(() => answer(true))}>{allowLabel}</button>
            <button disabled={off} onClick={() => setWriting("refuse")}>Refuse</button>
            <button disabled={off} onClick={() => setWriting("write")}>Write to the Coder</button>
            {last}
          </div>
        : <>
            {writing === "refuse" ? box("Why not? The Coder reads this, but you can leave it empty.", true)
              : box("Your message. Sending it also refuses the request.")}
            <div className="row">
              {writing === "refuse"
                ? <button className="go" disabled={off} onClick={() => act(() => answer(false, draft.trim()))}>Refuse</button>
                : send("Send")}
              <button className="quiet" onClick={() => setWriting(null)}>Back</button>
            </div>
          </>}
    </>
  )
}

function PackageList({ ask }: { ask: Packages }) {
  return (
    <>
      <h2>Allow these packages?</h2>
      <p className="words"><b>Why:</b> {ask.reason}</p>
      <Names title="Added" names={ask.added} />
      <Names title="Removed" names={ask.removed} />
    </>
  )
}

function InternetRequest({ ask, ...shared }: Shared & { ask: Internet }) {
  const unsaved = ask.key !== undefined && !ask.websites?.length
  const [websites, setWebsites] = useState(ask.websites ?? [])
  const check = () => void listKeys().then(keys => setWebsites(keys[ask.key!] ?? []), () => {})
  useEffect(() => { if (unsaved) check() }, [ask.id])  // the key may have been saved after the Coder asked
  const missing = ask.key !== undefined && websites.length === 0
  return (
    <Permission {...shared} allowOff={missing} answer={(allow, reason) => answerInternet(shared.task.id, ask, allow, reason)}
                allowLabel={ask.cut_off ? "Run it again" : ask.key ? `Allow once with ${ask.key}` : "Allow once"}>
      <h2>Allow one command to use the internet{ask.key && " and a key"}?</h2>
      <pre className="command">{ask.command}</pre>
      <p className="words"><b>Why:</b> {ask.reason}</p>
      {ask.key && !missing && <p><b>Key:</b> {ask.key}, which works only with {websites.join(", ")}</p>}
      {/* the warning was written when the Coder asked, and the key may have been saved since */}
      <p className="words">{ask.warning.replace("This key is not saved yet. Save it before you allow this. ", "")}</p>
      <Names title="Changed by the Coder so far" names={ask.changed} />
      <Names title="Not in the changes, because git ignores them" names={ask.ignored_by_git ?? []} />
      {missing && <div className="missing"><h2>{ask.key} is not saved yet</h2><SaveKey name={ask.key} saved={check} /></div>}
    </Permission>
  )
}

function Names({ title, names }: { title: string; names: string[] }) {
  return names.length > 0 && <><p><b>{title}:</b></p><ul className="names">{names.map(name => <li key={name}><code>{name}</code></li>)}</ul></>
}

export function Discard({ task, off, act }: { task: Task; off: boolean; act: (action: () => Promise<unknown>) => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  if (!task.can.includes("discard")) return null
  return (
    <>
      <button className="danger" disabled={off} onClick={() => dialog.current?.showModal()}>Discard task</button>
      <dialog ref={dialog} aria-labelledby="discard-title">
        <h2 id="discard-title">Discard this task?</h2>
        <p>Its copy and changes are deleted. The conversation stays.</p>
        <div className="row">
          <button autoFocus onClick={() => dialog.current?.close()}>Keep it</button>
          <button className="danger" disabled={off} onClick={() => { dialog.current?.close(); act(() => discard(task.id)) }}>Discard</button>
        </div>
      </dialog>
    </>
  )
}
