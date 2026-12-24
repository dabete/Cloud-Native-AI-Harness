import { Bookshelf } from "./Bookshelf.tsx"
import { Icon } from "./Icon.tsx"
import { groups } from "./live.ts"
import type { ListedTask } from "./types.ts"

function Tasks({ tasks, open }: { tasks: ListedTask[]; open: number | null }) {
  return (
    <ul>
      {tasks.map(task => (
        <li key={task.id}>
          <a href={`#${task.id}`} className={task.state === "needs you" ? "task needs-you" : "task"}
             aria-current={task.id === open ? "page" : undefined} title={task.prompt}>{task.prompt}</a>
        </li>
      ))}
    </ul>
  )
}

export function TaskList({ tasks, open, turnOn }: { tasks: ListedTask[]; open: number | null; turnOn: (() => void) | null }) {
  return (
    <nav className="list" aria-label="Tasks">
      <Bookshelf />
      <a className="button new" href="#new">New task</a>
      {groups(tasks).map(group => group.name === "Finished"
        ? <details key={group.name}><summary>Finished ({group.tasks.length})</summary><Tasks tasks={group.tasks} open={open} /></details>
        : <section key={group.name}><h2>{group.name}</h2><Tasks tasks={group.tasks} open={open} /></section>)}
      <div className="foot">
        {turnOn && <button className="plaque" onClick={turnOn}><Icon name="bell" />Turn on notifications</button>}
        <a className="button plaque" href="#keys" aria-current={location.hash === "#keys" ? "page" : undefined}><Icon name="key" />Keys</a>
        <a className="button plaque" href="#settings" aria-current={location.hash === "#settings" ? "page" : undefined}><Icon name="gear" />Settings</a>
      </div>
    </nav>
  )
}
