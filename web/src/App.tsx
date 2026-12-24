import { useEffect, useState, type FormEvent } from "react"
import { useAction } from "./action.ts"
import { startTask } from "./api.ts"
import { Conversation } from "./Conversation.tsx"
import { useLive } from "./live.ts"
import { TaskList } from "./TaskList.tsx"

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
  return (
    <div className="room">
      {!live.connected && <p className="strip" role="status">Not connected. Trying again...</p>}
      <TaskList tasks={live.tasks} open={taskId} />
      <div className="book">
        <main className="page">
          {place === "new" ? <NewTask connected={live.connected} />
            : taskId === null ? <div className="scroll"><p>Choose a task, or start a new one.</p></div>
            : live.task && <>
                <header><h1 title={live.task.prompt}>{live.task.prompt}</h1><span className="state">{live.task.state}</span></header>
                <Conversation key={taskId} task={live.task} steps={live.steps} />
              </>}
        </main>
        <section className="page" aria-label="Details" />
      </div>
    </div>
  )
}

function NewTask({ connected }: { connected: boolean }) {
  const [prompt, setPrompt] = useState("")
  const { busy, refusal, run } = useAction()
  function start(event: FormEvent) {
    event.preventDefault()
    void run(async () => { location.hash = String((await startTask(prompt)).id) })
  }
  return (
    <>
      <header><h1>New task</h1></header>
      <form className="scroll" onSubmit={start}>
        <label htmlFor="prompt">What should the Coder do? It works in a copy of your project.</label>
        <textarea id="prompt" rows={8} maxLength={4000} required autoFocus value={prompt}
                  onChange={event => setPrompt(event.target.value)} />
        <div className="row">
          <button className="go" disabled={busy || !connected || !prompt.trim()}>{busy ? "Copying your project..." : "Start task"}</button>
        </div>
        {refusal && <p className="refusal" role="alert">{refusal}</p>}
      </form>
    </>
  )
}
