import assert from "node:assert/strict"
import { test } from "node:test"
import { toLines } from "../src/lines.ts"
import type { Step } from "../src/types.ts"

let number = 0
const said = (content: string | null, ...calls: [id: string, name: string, args: object | string][]): Step => ({
  number: ++number, kind: "model_reply", content: { role: "assistant", content, tool_calls: calls.map(([id, name, args]) => (
    { id, function: { name, arguments: typeof args === "string" ? args : JSON.stringify(args) } })) } })
const got = (id: string, content: string, kind = "tool_result"): Step => (
  { number: ++number, kind, content: { role: "tool", tool_call_id: id, content } })
const wrote = (kind: string, content: string): Step => ({ number: ++number, kind, content: { role: "user", content } })
const titles = (...steps: Step[]) => toLines("p", steps).slice(1).map(line => "title" in line ? line.title : line.text)

test("the prompt and the user's messages are yours, replies are the Coder's, the rest is the app's", () => {
  const lines = toLines("Fix it", [said("On it"), wrote("test_feedback", "t"), wrote("cut_off", "c"), wrote("clash", "x"),
    wrote("user_message", "More")])
  assert.deepEqual(lines.map(line => "who" in line && [line.who, line.text]),
    [["You", "Fix it"], ["Coder", "On it"], ["App", "t"], ["App", "c"], ["App", "x"], ["You", "More"]])
})

test("a reply's text comes before its tool calls, each with its own result", () => {
  const lines = toLines("p", [said("Looking", ["a", "read_file", { name: "cli.py" }], ["b", "read_file", { name: "b.py" }]),
    got("b", "bbb"), got("a", "aaa")])
  assert.deepEqual(lines.slice(1).map(({ key, ...line }) => line), [
    { who: "Coder", text: "Looking" },
    { title: "Read cli.py", input: "name: cli.py", result: "aaa" },
    { title: "Read b.py", input: "name: b.py", result: "bbb" }])
  assert.equal(new Set(lines.map(line => line.key)).size, lines.length)
})

test("each tool has its own words", () => {
  assert.deepEqual(titles(said(null,
    ["1", "list_files", {}], ["2", "search", { text: "x" }], ["3", "edit_file", { name: "a.py" }],
    ["4", "write_file", { name: "a.py" }], ["5", "delete_file", { name: "a.py" }], ["6", "run_command", { command: "pytest" }],
    ["7", "new_tool", {}])),
  ["Listed the files", 'Searched for "x"', "Edited a.py", "Wrote a.py", "Deleted a.py", "Ran pytest", "new_tool"])
})

test("a line does not claim something worked when it did not", () => {
  const steps = [said(null, ["1", "edit_file", { name: "a.py" }], ["2", "run_command", { command: "pytest" }],
    ["3", "run_command", { command: "ls" }], ["4", "write_file", { name: "b.py" }], ["5", "read_file", { name: "c.py" }]),
  got("1", "Error: old_text was not found"), got("2", "Failed (exit code 1)\n\nboom"), got("3", "Passed (exit code 0)\n\nok"),
  got("4", "Not run: budget exceeded"), got("5", "Failed is the first word of this file")]
  assert.deepEqual(titles(...steps),
    ["Edited a.py: failed", "Ran pytest: failed", "Ran ls: passed", "Wrote b.py: not run", "Read c.py"])
})

test("questions are short lines, open or answered", () => {
  const ask = said(null, ["q", "ask_user", { question: "A or b?" }])
  assert.deepEqual(titles(ask), ["Asked you a question."])
  assert.deepEqual(titles(ask, got("q", "Take\nb", "user_answer")), ["Asked a question. You answered: Take b"])
  assert.equal(titles(ask, got("q", "x".repeat(200), "user_answer"))[0], `Asked a question. You answered: ${"x".repeat(80)}...`)
})

test("permissions say what was decided", () => {
  const packages = said(null, ["p", "ask_for_packages", { reason: "r" }])
  const online = said(null, ["i", "run_with_internet", { command: "python fetch.py" }])
  assert.deepEqual([titles(packages), titles(online)], [["Asked for packages."], ["Asked to use the internet."]])
  assert.deepEqual(titles(packages, got("p", "The user allowed it and the packages are installed.", "user_answer")),
    ["Asked for packages. You allowed them."])
  assert.deepEqual(titles(packages, got("p", "The user did not allow the packages.", "user_answer")),
    ["Asked for packages. You refused."])
  assert.deepEqual(titles(online, got("i", "The user did not allow this command to use the internet.", "user_answer")),
    ["Asked to use the internet. You refused."])
  assert.deepEqual(titles(online, got("i", "Passed (exit code 0)\n\nok")), ["Ran python fetch.py with internet: passed"])
  assert.deepEqual(titles(packages, got("p", "Error: The package list has not changed")), ["Asked for packages: failed"])
})

test("input that is not valid JSON, or not what we expect, is shown as it is", () => {
  const lines = toLines("p", [said(null, ["1", "read_file", "{oops"], ["2", "run_command", "null"], ["3", "edit_file", "{}"])])
  assert.deepEqual(lines.slice(1).map(line => "title" in line && [line.title, line.input]),
    [["Read a file", "{oops"], ["Ran a command", "null"], ["Edited a file", ""]])
})

test("input that is not text is shown as it was sent, and never stops the page", () => {
  const odd = { toString: null, valueOf: null }
  const [, line] = toLines("p", [said(null, ["1", "read_file", { name: odd }])])
  assert.deepEqual("title" in line && [line.title, line.input],
    ['Read {"toString":null,"valueOf":null}', 'name: {"toString":null,"valueOf":null}'])
})

test("a call without a result yet has none", () => {
  const [, line] = toLines("p", [said(null, ["1", "read_file", { name: "a" }])])
  assert.equal("title" in line && line.result, null)
})
