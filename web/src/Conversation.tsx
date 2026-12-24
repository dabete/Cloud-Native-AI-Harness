import { useLayoutEffect, useRef } from "react"
import { toLines } from "./lines.ts"
import type { Step, Task } from "./types.ts"

export function Conversation({ task, steps }: { task: Task; steps: Step[] }) {
  const box = useRef<HTMLDivElement>(null)
  const atEnd = useRef(true)
  useLayoutEffect(() => {  // follow new lines, but only for someone who was reading the newest ones
    if (atEnd.current && box.current) box.current.scrollTop = box.current.scrollHeight
  }, [steps])
  return (
    <div className="scroll" ref={box} tabIndex={0} aria-label="Conversation" role="region"
         onScroll={({ currentTarget: e }) => { atEnd.current = e.scrollHeight - e.scrollTop - e.clientHeight < 40 }}>
      {toLines(task.prompt, steps).map(line => "who" in line
        ? <div key={line.key} className={`said ${line.who.toLowerCase()}`}><b>{line.who}</b><p>{line.text}</p></div>
        : <details key={line.key} className="did">
            <summary>{line.title}</summary>
            {line.input && <pre>{line.input}</pre>}
            <pre>{line.result ?? "No result yet."}</pre>
          </details>)}
    </div>
  )
}
