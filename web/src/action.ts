import { useRef, useState } from "react"
import { Refusal } from "./api.ts"

/** Runs one request at a time, so a second click does nothing, and keeps the reason when the app refuses. */
export function useAction() {
  const running = useRef(false)
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState("")
  async function run(action: () => Promise<void>) {
    if (running.current) return
    running.current = true
    setBusy(true)
    setRefusal("")
    try {
      await action()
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
