import type { Task } from "./types.ts"

export type DiffLine = { type: "added" | "removed" | "same" | "place"; text: string }
export type FileChange = { name: string; note: string | null; lines: DiffLine[] }

/** Reads what `git diff` wrote. The counts in each @@ line say where its lines end, so a changed line that looks
 *  like a heading is not taken for one. */
export function readDiff(diff: string): FileChange[] {
  const files: FileChange[] = []
  let [old, new_] = [0, 0]  // lines still to come at this place in the file
  for (const line of diff.split("\n").map(line => line.replace(/\r$/, ""))) {
    const file = files.at(-1)
    if (file && (old > 0 || new_ > 0)) {
      const type = line[0] === "+" ? "added" : line[0] === "-" ? "removed" : line[0] === "\\" ? "place" : "same"
      if (type === "removed" || type === "same") old--
      if (type === "added" || type === "same") new_--
      file.lines.push({ type, text: line })
    } else if (line.startsWith("diff --git ")) {
      files.push({ name: bothNames(line.slice(11)), note: null, lines: [] })
    } else if (!file) {
      continue
    } else if (line.startsWith("@@ ")) {
      const [, a, b] = /^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@/.exec(line) ?? []
      old = Number(a ?? 1)
      new_ = Number(b ?? 1)
      file.lines.push({ type: "place", text: line })
    } else if (line.startsWith("\\")) {
      file.lines.push({ type: "place", text: line })
    } else if (line.startsWith("new file")) {
      file.note = "new"
    } else if (line.startsWith("deleted file")) {
      file.note = "deleted"
    } else if (line.startsWith("rename from ")) {
      file.name = readName(line.slice(12))
    } else if (line.startsWith("rename to ")) {
      file.note = `renamed from ${file.name}`
      file.name = readName(line.slice(10))
    } else if (line.startsWith("Binary files ")) {
      file.note = file.note ? `${file.note}, binary` : "binary"
    }
  }
  return files
}

/** The name, and what happened to the file besides changed lines, so that no deletion goes unseen. */
export function label(file: FileChange): string {
  return file.note ? `${file.name} (${file.note})` : file.name
}

/** `a/NAME b/NAME`: except in a rename, which names both again, the halves are equal. */
function bothNames(text: string): string {
  const half = text.slice((text.length + 1) / 2)
  return readName(half).replace(/^b\//, "")
}

/** Git puts unusual names in quotes and writes their bytes as octal numbers. */
function readName(name: string): string {
  if (!name.startsWith('"')) return name
  const bytes: number[] = []
  for (const [, octal, sign, plain] of name.slice(1, -1).matchAll(/\\([0-7]{3})|\\(.)|([^\\]+)/g)) {
    if (octal) bytes.push(parseInt(octal, 8))
    else bytes.push(...new TextEncoder().encode(plain ?? { n: "\n", t: "\t" }[sign] ?? sign))
  }
  return new TextDecoder().decode(new Uint8Array(bytes))
}

/** The app's own test results, in words, one line each. */
export function testsText({ tests: { before, after, now_passing } }: Task): string[] {
  if (!after) return ["The tests have not run on this work."]
  const lines = after.status === "passed" ? [`${after.passed} passed, none failed.`]
    : after.status === "not tested" ? [`Not tested: ${after.reason}`]
    : after.failing.length === 0 ? ["The tests failed without naming one. Their output says more."]
    : [`${after.passed} passed, ${after.failing.length} failed:`,
       ...after.failing.map(name => before?.failing.includes(name) ? `${name} (failed before the task too)` : name)]
  if (now_passing.length === 0) return lines
  return [...lines, "These failed before and no longer do. Check that they were fixed, not removed:", ...now_passing]
}
