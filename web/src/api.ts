// Every request the page makes. What the user writes always goes in the body: addresses end up in the server's log.

/** The app said no, or did not answer. The message is shown to the user as it is. */
export class Refusal extends Error {}

async function request(method: string, path: string, body?: unknown): Promise<Response> {
  let answer: Response
  try {
    answer = await fetch(path, {
      method,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new Refusal("The app did not answer.")
  }
  if (!answer.ok) throw new Refusal(await reason(answer))
  return answer
}

async function reason(answer: Response): Promise<string> {
  try {
    const { detail } = await answer.json()
    if (typeof detail === "string") return detail
    return detail.map((problem: { msg: string }) => problem.msg).join(". ")
  } catch {
    return `The app could not do this (error ${answer.status}).`
  }
}

/** True only when the app answers that there is no such task, not when it does not answer. */
export async function isGone(id: number): Promise<boolean> {
  try {
    return (await fetch(`/coder-tasks/${id}`)).status === 404
  } catch {
    return false
  }
}

export async function startTask(prompt: string): Promise<{ id: number }> {
  return (await request("POST", "/coder-tasks", { prompt })).json()
}
