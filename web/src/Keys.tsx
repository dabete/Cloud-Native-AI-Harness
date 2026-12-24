import { useEffect, useState, type FormEvent } from "react"
import { useAction } from "./action.ts"
import { listKeys, removeKey, saveKey } from "./api.ts"

/** `name` is fixed when the Coder asked for that key. */
export function SaveKey({ name: fixed, saved }: { name?: string; saved: () => void }) {
  const [name, setName] = useState("")
  const [value, setValue] = useState("")
  const [websites, setWebsites] = useState("")
  const { busy, refusal, run } = useAction(0)
  function save(event: FormEvent) {
    event.preventDefault()
    void run(async () => {
      await saveKey(fixed ?? name, value, websites)
      setName("")
      setValue("")  // the page keeps no key
      setWebsites("")
      saved()
    })
  }
  return (
    <form className="fields" onSubmit={save} autoComplete="off">
      {!fixed && <label>Name, such as WEATHER_KEY
        <input required value={name} onChange={event => setName(event.target.value)} /></label>}
      <label>{fixed ? `Value of ${fixed}` : "Value"}
        <input type="password" autoComplete="off" required value={value} onChange={event => setValue(event.target.value)} /></label>
      <label>Websites it is for, such as api.weather.com
        <input required value={websites} onChange={event => setWebsites(event.target.value)} /></label>
      <div className="row"><button className="go" disabled={busy}>Save key</button></div>
      {refusal && <p className="refusal" role="alert">{refusal}</p>}
    </form>
  )
}

export function Keys() {
  const [keys, setKeys] = useState<Record<string, string[]>>({})
  const { busy, refusal, run } = useAction(0)
  const read = () => void run(async () => setKeys(await listKeys()))
  useEffect(read, [])
  return (
    <>
      <header><h1>Keys</h1></header>
      <div className="scroll">
        <p>The Coder can ask to use a key for one command. It sees only the name, never the value, and neither can you
          once it is saved.</p>
        <ul className="keys">
          {Object.entries(keys).map(([name, websites]) => (
            <li key={name}>
              <span><b>{name}</b><br />{websites.join(", ")}</span>
              <button disabled={busy} onClick={() => void run(async () => { await removeKey(name); setKeys(await listKeys()) })}
                      aria-label={`Remove ${name}`}>Remove</button>
            </li>
          ))}
        </ul>
        {refusal && <p className="refusal" role="alert">{refusal}</p>}
        <h2>Add a key</h2>
        <p>Saving a name again replaces its key.</p>
        <SaveKey saved={read} />
      </div>
    </>
  )
}
