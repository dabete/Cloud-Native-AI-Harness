import { useEffect, useState } from "react"
import { useAction } from "./action.ts"
import { startTask, stop } from "./api.ts"
import { Conversation } from "./Conversation.tsx"
import { Keys } from "./Keys.tsx"
import { useLive } from "./live.ts"
import { Trust } from "./Trust.tsx"
import { useNotifications } from "./notify.ts"
import { Panel } from "./Panel.tsx"
import { NeedsAI, Settings } from "./Settings.tsx"
import { TaskList } from "./TaskList.tsx"
import type { Task } from "./types.ts"

/** What is open is in the address, such as #7 or #new, so reloading and the Back button work. */
function usePlace(): string {
  const [place, setPlace] = useState(location.hash.slice(1))
  useEffect(() => {
    const read = () => setPlace(location.hash.slice(1))
    addEventListener("hashchange", read)
    return () => removeEventListener("hashchange", read)
  }, [])
  return place
}

export function App() {
  const place = usePlace()
  const taskId = /^\d+$/.test(place) ? Number(place) : null
  const live = useLive(taskId)
  const turnOn = useNotifications(live.tasks, taskId)
  const [wide, setWide] = useState(false)
  const [drafts, setDrafts] = useState<Record<string, string>>({})  // kept here, so opening another task loses nothing
  const prompt = drafts.new ?? ""
  const starting = useAction()  // kept here, so a refusal is still there after opening another task
  const start = () => void starting.run(async () => {
    const { id } = await startTask(prompt)
    setDrafts(all => all.new === prompt ? { ...all, new: "" } : all)
    if (location.hash === "#new") location.hash = `${id}`
  })
  return (
    <div className="room">
      {!live.connected && <p className="strip" role="status">Not connected. Trying again...</p>}
      <TaskList tasks={live.tasks} open={taskId} turnOn={turnOn} />
      <div className={wide ? "book wide" : "book"}>
        <main className="page">
          {place === "new" ? <><header><h1>New task</h1></header><Trust><NeedsAI><NewTask connected={live.connected} prompt={prompt} busy={starting.busy} refusal={starting.refusal} start={start}
                       setPrompt={text => setDrafts(all => ({ ...all, new: text }))} /></NeedsAI></Trust></>
            : place === "keys" ? <Keys />
            : place === "settings" ? <Settings />
            : taskId === null ? <div className="scroll"><p>Choose a task, or start a new one.</p></div>
            : live.task && <>
                <header><h1 title={live.task.prompt}>{live.task.prompt}</h1><span className="state">{live.task.state}</span>
                  <Stop task={live.task} connected={live.connected} /></header>
                <Conversation key={taskId} task={live.task} steps={live.steps} />
              </>}
        </main>
        <section className="page" aria-label="Details">
          {live.task && <Panel key={live.task.id} task={live.task} steps={live.steps.length} connected={live.connected}
                               wide={wide} setWide={setWide} drafts={drafts} setDraft={(name, text) => setDrafts(all => ({ ...all, [name]: text }))} />}
        </section>
      </div>
    </div>
  )
}

function Stop({ task, connected }: { task: Task; connected: boolean }) {
  const { busy, refusal, run } = useAction()
  if (!task.can.includes("stop")) return null
  return <button disabled={busy || !connected || task.stopping} title={refusal || "It finishes the step it is on, then waits for you"}
                 onClick={() => void run(() => stop(task.id))}>{task.stopping ? "Stopping..." : "Stop"}</button>
}

function NewTask({ connected, prompt, setPrompt, busy, refusal, start }: {
  connected: boolean; prompt: string; setPrompt: (text: string) => void; busy: boolean; refusal: string; start: () => void
}) {
  return (
      <form className="scroll" onSubmit={event => { event.preventDefault(); start() }}>
        <label htmlFor="prompt">What should the Coder do? It works in a copy of your project.</label>
        <textarea id="prompt" rows={8} maxLength={4000} required autoFocus value={prompt}
                  onChange={event => setPrompt(event.target.value)} />
        <div className="row">
          <button className="go" disabled={busy || !connected || !prompt.trim()}>{busy ? "Copying your project..." : "Start task"}</button>
        </div>
        {refusal && <p className="refusal" role="alert">{refusal}</p>}
      </form>
  )
}
