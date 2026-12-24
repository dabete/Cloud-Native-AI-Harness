import { useEffect, useState, type FormEvent, type ReactNode } from "react"
import { useAction } from "./action.ts"
import { getAISettings, saveAISettings, testAISettings } from "./api.ts"
import { inUse, keyHint, toForm, type Form } from "./settings.ts"
import type { AISettings } from "./types.ts"

export function Settings() {
  const [saved, setSaved] = useState<AISettings | null>(null)
  const { busy, refusal, run } = useAction(0)
  const read = async () => setSaved(await getAISettings())
  useEffect(() => void run(read), [])
  return (
    <>
      <header><h1>Settings: your AI</h1></header>
      <div className="scroll">
        {saved
          ? <AIForm saved={saved} setSaved={setSaved} />
          : <>
              {refusal && <p className="refusal" role="alert">{refusal}</p>}
              {refusal && <div className="row"><button disabled={busy} onClick={() => void run(read)}>Try again</button></div>}
            </>}
      </div>
    </>
  )
}

function AIForm({ saved, setSaved }: { saved: AISettings; setSaved: (saved: AISettings) => void }) {
  const [form, setForm] = useState<Form>(() => toForm(saved))
  const [result, setResult] = useState<{ form: Form; text: string } | null>(null)
  const [testing, setTesting] = useState(false)
  const { busy, refusal, run } = useAction(0)
  const change = (part: Partial<Form>) => setForm(form => ({ ...form, ...part }))
  function save(event: FormEvent) {
    event.preventDefault()
    setResult(null)
    void run(async () => {
      const now = await saveAISettings(form)
      const next = toForm(now)  // the page keeps no key
      setSaved(now)
      setForm(next)
      setResult({ form: next, text: "Saved." })
    })
  }
  function test(button: HTMLButtonElement) {
    if (!button.form?.reportValidity()) return
    setResult(null)
    setTesting(true)
    void run(async () => {
      setResult({ form, text: (await testAISettings(form)).text })
      setSaved(await getAISettings())
    }).finally(() => setTesting(false))
  }
  return (
    <>
      {saved.problem && <p className="refusal" role="alert">Your .env file was changed but not used. {saved.problem}</p>}
      <p>{inUse(saved)}</p>
      {saved.paused_tasks > 0 && <p>{saved.paused_tasks === 1 ? "1 paused task" : `${saved.paused_tasks} paused tasks`} will
        carry on with the AI you save here. That AI then receives the whole conversation, including code in it.</p>}
      <form className="fields" onSubmit={save} autoComplete="off">
        <label>Address, such as https://api.groq.com/openai/v1
          <input required value={form.address} onChange={event => change({ address: event.target.value })} /></label>
        <label>Key
          <input type="password" autoComplete="off" disabled={form.noKey} value={form.key} aria-describedby="key-hint"
                 onChange={event => change({ key: event.target.value })} />
          <small id="key-hint">{keyHint(form, saved)}</small></label>
        <label className="tick">
          <input type="checkbox" checked={form.noKey} onChange={event => change({ noKey: event.target.checked, key: "" })} />
          This AI needs no key</label>
        <label>Model
          <input required maxLength={200} value={form.model} onChange={event => change({ model: event.target.value })} /></label>
        <label>Message size: the most tokens sent to the AI at once
          <input type="number" required min={4000} max={1000000} value={form.messageTokens} aria-describedby="size-hint"
                 onChange={event => change({ messageTokens: event.target.value })} />
          <small id="size-hint">Raise it if your AI can read more. A task may then use more tokens before it pauses, which
            can cost more.</small></label>
        {refusal && <p className="refusal" role="alert">{refusal}</p>}
        <div className="row">
          <button type="button" disabled={busy} onClick={event => test(event.currentTarget)}>{testing ? "Testing..." : "Test"}</button>
          <button className="go" disabled={busy}>Save</button>
          {/* a result is about one form, so it goes away when the form changes */}
          <p role="status">{testing ? "Asking the AI. This can take a minute." : result?.form === form && result.text}</p>
        </div>
      </form>
    </>
  )
}

/** Shows what is inside once an AI is set up, and until then where to do that. */
export function NeedsAI({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState<boolean | null>(null)
  const { refusal, run } = useAction(0)
  useEffect(() => void run(async () => setReady((await getAISettings()).set_up)), [])
  if (ready) return children
  return (
    <div className="scroll">
      {ready === false && <>
        <h2>Set up your AI first</h2>
        <p>The Coder needs an AI to work with.</p>
        <div className="row"><a className="button go" href="#settings">Open Settings</a></div>
      </>}
      {refusal && <p className="refusal" role="alert">{refusal}</p>}
    </div>
  )
}
