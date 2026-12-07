import type { UIMessage } from "ai"
import { describe, expect, it } from "vite-plus/test"
import { askAnswered, askResult, waitingAsks } from "./ask"

const QUESTIONS = {
  questions: [{ header: "Diet", question: "Any diet?", options: [{ label: "Vegan" }, { label: "None" }] }],
}

const asking = (state: "input-available" | "output-available", after: UIMessage["parts"] = []): UIMessage[] => [
  { id: "u1", role: "user", parts: [{ type: "text", text: "dinner?" }] },
  {
    id: "a1",
    role: "assistant",
    parts: [
      { type: "step-start" },
      { type: "text", text: "First:", state: "done" },
      state === "input-available"
        ? { type: "tool-ask_user_question", toolCallId: "c1", state, input: QUESTIONS }
        : { type: "tool-ask_user_question", toolCallId: "c1", state, input: QUESTIONS, output: { Diet: ["Vegan"] } },
      ...after,
    ],
  },
]

describe("askAnswered", () => {
  it("sends once every trailing question has an answer", () => {
    expect(askAnswered({ messages: asking("input-available") })).toBe(false)
    expect(askAnswered({ messages: asking("output-available") })).toBe(true)
  })

  it("does not send again once the resumed reply follows the answers", () => {
    const resumed = asking("output-available", [{ type: "step-start" }, { type: "text", text: "Great", state: "done" }])
    expect(askAnswered({ messages: resumed })).toBe(false)
    expect(askAnswered({ messages: [asking("output-available")[0]] })).toBe(false)
  })
})

describe("waitingAsks", () => {
  it("lists only unanswered questions at the end of the newest message", () => {
    expect([...waitingAsks(asking("input-available"))]).toEqual(["c1"])
    expect([...waitingAsks(asking("output-available"))]).toEqual([])
    const later: UIMessage = { id: "u2", role: "user", parts: [{ type: "text", text: "never mind" }] }
    expect([...waitingAsks([...asking("input-available"), later])]).toEqual([])
  })
})

describe("askResult", () => {
  it("reads answers and closing notices", () => {
    expect(askResult.parse({ Diet: ["Vegan", "None"] })).toEqual({
      kind: "answers",
      rows: [{ header: "Diet", answer: "Vegan, None" }],
    })
    expect(askResult.parse("The user declined to answer. Continue.")).toEqual({ kind: "closed", label: "Declined" })
    expect(askResult.parse("The user did not answer these questions and wrote")).toEqual({
      kind: "closed",
      label: "Skipped",
    })
  })
})
