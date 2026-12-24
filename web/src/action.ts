import { useRef, useState } from "react"
import { Refusal } from "./api.ts"

/** Runs one request at a time, so a second click does nothing, and keeps the reason when the app refuses.
 *  `settle`: after a success the buttons stay off this long, until the live update has replaced them. */
export function useAction(settle = 1500) {
  const running = useRef(false)
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState("")
  async function run(action: () => Promise<unknown>) {
    if (running.current) return
    running.current = true
    setBusy(true)
    setRefusal("")
    try {
      await action()
      await new Promise(done => setTimeout(done, settle))
    } catch (error) {
      if (!(error instanceof Refusal)) throw error
      setRefusal(error.message)
    } finally {
      running.current = false
      setBusy(false)
    }
  }
  return { busy, refusal, run }
}
