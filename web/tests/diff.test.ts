import assert from "node:assert/strict"
import { afterEach, test } from "node:test"
import { approve, getChanges } from "../src/api.ts"
import { label, readDiff, testsText } from "../src/diff.ts"
import type { Task, TestRun } from "../src/types.ts"

const brief = (diff: string) => readDiff(diff).map(file => [file.name, file.note, file.lines.length])

test("reads changed, new, deleted, renamed and binary files", () => {
  assert.deepEqual(brief(`diff --git a/cli.py b/cli.py
index 1..2 100644
--- a/cli.py
+++ b/cli.py
@@ -1,2 +1,2 @@ def main():
 same
-old
+new
diff --git a/n.txt b/n.txt
new file mode 100644
index 0..1
--- /dev/null
+++ b/n.txt
@@ -0,0 +1 @@
+hello
\\ No newline at end of file
diff --git a/gone.py b/gone.py
deleted file mode 100644
--- a/gone.py
+++ /dev/null
@@ -1 +0,0 @@
-x
diff --git a/a.py b/b.py
similarity index 100%
rename from a.py
rename to b.py
diff --git a/pic.png b/pic.png
new file mode 100644
Binary files /dev/null and b/pic.png differ
diff --git a/logo.png b/logo.png
deleted file mode 100644
Binary files a/logo.png and /dev/null differ
diff --git a/empty.txt b/empty.txt
new file mode 100644
index 0..1
`), [["cli.py", null, 4], ["n.txt", "new", 3], ["gone.py", "deleted", 2], ["b.py", "renamed from a.py", 0], ["pic.png", "new, binary", 0],
    ["logo.png", "deleted, binary", 0],
    ["empty.txt", "new", 0]])
  assert.deepEqual(readDiff(""), [])
})

test("a file's label says that it was deleted or had another name", () => {
  assert.equal(label({ name: "logo.png", note: "deleted, binary", lines: [] }), "logo.png (deleted, binary)")
  assert.equal(label({ name: "cli.py", note: null, lines: [] }), "cli.py")
})

test("lines keep their kind and text", () => {
  const [file] = readDiff("diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1,2 +1,2 @@\n a\n-b\r\n+c\n")
  assert.deepEqual(file.lines, [{ type: "place", text: "@@ -1,2 +1,2 @@" }, { type: "same", text: " a" },
    { type: "removed", text: "-b" }, { type: "added", text: "+c" }])
})

test("a changed line that looks like a heading is still a line", () => {
  const [file, ...rest] = readDiff(`diff --git a/x.sql b/x.sql
--- a/x.sql
+++ b/x.sql
@@ -1,2 +1,2 @@
--- a comment
-diff --git a/y b/y
+++ b/evil
+diff --git a/y b/y
`)
  assert.equal(rest.length, 0)
  assert.deepEqual([file.name, file.lines.map(line => line.type)], ["x.sql", ["place", "removed", "removed", "added", "added"]])
})

test("names with spaces, quotes and other letters are read", () => {
  assert.deepEqual(brief(`diff --git a/a b.py b/a b.py
--- a/a b.py\t
+++ b/a b.py\t
@@ -1 +1 @@
-x
+y
diff --git "a/caf\\303\\251 \\"q\\".py" "b/caf\\303\\251 \\"q\\".py"
new file mode 100644
index 0..1
`), [["a b.py", null, 3], ['café "q".py', "new", 0]])
})

const run = (more: Partial<TestRun>): TestRun => ({ status: "passed", reason: "", passed: 16, failing: [], output: "", ...more })
const tests = (after: TestRun | null, before: TestRun | null = run({}), now_passing: string[] = []) =>
  testsText({ tests: { before, after, now_passing } } as unknown as Task)

test("tests are described with their real result", () => {
  assert.deepEqual(tests(run({})), ["16 passed, none failed."])
  assert.deepEqual(tests(null), ["The tests have not run on this work."])
  assert.deepEqual(tests(run({ status: "failed", passed: 3, failing: ["t::a", "t::b"] }), run({ status: "failed", failing: ["t::a"] })),
    ["3 passed, 2 failed:", "t::a (failed before the task too)", "t::b"])
  assert.deepEqual(tests(run({ status: "failed", passed: 0 })), ["The tests failed without naming one. Their output says more."])
  assert.deepEqual(tests(run({ status: "not tested", passed: 0, reason: "there are no tests" })), ["Not tested: there are no tests"])
})

test("tests that no longer fail are named, because the Coder may have removed them", () => {
  assert.deepEqual(tests(run({}), run({ status: "failed", failing: ["t::a"] }), ["t::a"]),
    ["16 passed, none failed.", "These failed before and no longer do. Check that they were fixed, not removed:", "t::a"])
})

const real = globalThis.fetch
afterEach(() => { globalThis.fetch = real })

test("changes come with the save point they belong to, and approving names it", async () => {
  const bodies: unknown[] = []
  globalThis.fetch = (async (_: string, options: RequestInit) => {
    if (options.body) bodies.push(JSON.parse(options.body as string))
    return options.body ? new Response('{"changed": ["a"], "note": null}') : new Response("diff", { headers: { "X-Save-Point": "ab12" } })
  }) as typeof fetch
  assert.deepEqual(await getChanges(7), { diff: "diff", savePoint: "ab12" })
  await approve(7, "ab12")
  globalThis.fetch = async () => new Response("", { headers: { "X-Save-Point": "" } })
  assert.equal((await getChanges(7)).savePoint, null)
  assert.deepEqual(bodies, [{ save_point: "ab12" }])
})
