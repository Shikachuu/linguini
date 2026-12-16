import type { UIMessage } from "ai"
import { describe, expect, it } from "vite-plus/test"
import { answersReady, askResult, reopenAsks, waitingAskIds } from "./ask"

const QUESTIONS = {
  questions: [{ header: "Diet", question: "Any diet?", options: [{ label: "Vegan" }, { label: "None" }] }],
}

type Part = UIMessage["parts"][number]

const pending = (id: string): Part => ({
  type: "tool-ask_user_question",
  toolCallId: id,
  state: "input-available",
  input: QUESTIONS,
})

const answered = (id: string): Part => ({
  type: "tool-ask_user_question",
  toolCallId: id,
  state: "output-available",
  input: QUESTIONS,
  output: { Diet: ["Vegan"] },
})

const text = (value: string): Part => ({ type: "text", text: value, state: "done" })

const thread = (...parts: Array<Part>): Array<UIMessage> => [
  { id: "u1", role: "user", parts: [{ type: "text", text: "dinner?" }] },
  { id: "a1", role: "assistant", parts: [{ type: "step-start" }, ...parts] },
]

describe("waitingAskIds", () => {
  it("lists unanswered questions of the newest assistant message", () => {
    expect([...waitingAskIds(thread(text("First:"), pending("c1")))]).toEqual(["c1"])
    expect([...waitingAskIds(thread(answered("c1"), text("Then:"), pending("c2")))]).toEqual(["c2"])
    expect([
      ...waitingAskIds(
        thread(pending("c1"), {
          type: "tool-list_items",
          toolCallId: "c9",
          state: "output-available",
          input: {},
          output: [],
        }),
      ),
    ]).toEqual(["c1"])
  })

  it("lists nothing once the user wrote after the question", () => {
    const later: UIMessage = { id: "u2", role: "user", parts: [{ type: "text", text: "never mind" }] }
    expect([...waitingAskIds([...thread(pending("c1")), later])]).toEqual([])
  })
})

describe("answersReady", () => {
  it("sends once every waiting question has a local answer", () => {
    expect(answersReady(thread(pending("c1")), new Set())).toBe(false)
    expect(answersReady(thread(answered("c1")), new Set(["c1"]))).toBe(true)
    expect(answersReady(thread(answered("c1"), pending("c2")), new Set(["c1"]))).toBe(false)
  })

  it("sends a second question in the same message and never an answer the server already has", () => {
    const second = thread(answered("c1"), text("Thanks. One more:"), answered("c2"))
    expect(answersReady(second, new Set(["c2"]))).toBe(true)
    expect(answersReady(second, new Set())).toBe(false)
  })
})

describe("askResult", () => {
  it("reads server answers, client answers and closing notices", () => {
    expect(askResult.parse({ Diet: ["Vegan", "None"] })).toEqual({
      kind: "answers",
      rows: [{ header: "Diet", answer: "Vegan, None" }],
    })
    expect(askResult.parse({ answers: [{ header: "Diet", custom_answer: "Pescatarian" }] })).toEqual({
      kind: "answers",
      rows: [{ header: "Diet", answer: "Pescatarian" }],
    })
    expect(askResult.parse({ cancelled: true })).toEqual({ kind: "closed", label: "Declined" })
    expect(askResult.parse("The user declined to answer. Continue.")).toEqual({ kind: "closed", label: "Declined" })
    expect(askResult.parse("The user did not answer these questions and wrote")).toEqual({
      kind: "closed",
      label: "Skipped",
    })
  })
})

describe("reopenAsks", () => {
  it("turns the named answered questions back into waiting ones", () => {
    const reopened = reopenAsks(thread(answered("c1"), answered("c2")), new Set(["c2"]))
    expect([...waitingAskIds(reopened)]).toEqual(["c2"])
  })
})
