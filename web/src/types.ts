// What the API sends. The Python side is task_view in api.py, and the questions are made in coder.py.
export type ToolCall = { id: string; function: { name: string; arguments: string } }

export type Content = {
  role: string
  content?: string | null
  tool_calls?: ToolCall[] | null
  tool_call_id?: string
}

export type Step = { number: number; kind: string; content: Content }

export type ListedTask = { id: number; prompt: string; state: string }

export type TestRun = { status: "passed" | "failed" | "not tested"; reason: string; passed: number; failing: string[]; output: string }

export type Question = { kind: "question"; question: string; call_id: string }
export type Packages = { kind: "packages"; reason: string; added: string[]; removed: string[]; digest: string; call_id: string }
export type Internet = {
  kind: "internet"; id: string; call_id: string; command: string; reason: string; warning: string
  changed: string[]; ignored_by_git?: string[]; key?: string; websites?: string[]; cut_off?: boolean
}
export type Paused = { kind: "paused"; reason: string }
export type Ask = Question | Packages | Internet | Paused

export type Task = {
  id: number
  prompt: string
  state: string
  ask: Ask | null
  can: string[]
  stopping: boolean
  reason: string | null
  summary: string | null
  tests: { before: TestRun | null; after: TestRun | null; now_passing: string[] }
  save_point: string | null
}

export type Tested = { works: boolean; text: string; at: string }

/** The key itself is never sent, only whether there is one. */
export type AISettings = {
  set_up: boolean
  address: string | null
  model: string | null
  message_tokens: number | null
  has_key: boolean
  tested: Tested | null
  problem: string | null
  paused_tasks: number
}
