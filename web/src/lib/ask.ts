import { isToolUIPart, type ToolUIPart, type UIMessage } from "ai"
import { z } from "zod"

export const ASK_TOOL = "ask_user_question"

export const ASK_PART = `tool-${ASK_TOOL}`

export const MAX_ANSWER_CHARS = 4000

const option = z.object({ label: z.string(), description: z.string().nullish() })

const question = z.object({
  header: z.string(),
  question: z.string(),
  options: z.array(option),
  multi_select: z.boolean().optional().default(false),
})

export const askInput = z.object({ questions: z.array(question) })

export type AskQuestion = z.infer<typeof question>

export type AskAnswer = { header: string; selected: string[] } | { header: string; custom_answer: string }

export type AskOutput = { answers: AskAnswer[] } | { cancelled: true }

export const isAskPart = (part: UIMessage["parts"][number]): part is ToolUIPart =>
  isToolUIPart(part) && part.type === ASK_PART

const closedLabel = (text: string): string => {
  if (text.startsWith("The user declined")) return "Declined"

  if (text.startsWith("The user did not answer")) return "Skipped"

  return "Not answered"
}

const clientAnswer = z.union([
  z
    .object({ header: z.string(), custom_answer: z.string() })
    .transform((a) => ({ header: a.header, answer: a.custom_answer })),
  z
    .object({ header: z.string(), selected: z.array(z.string()) })
    .transform((a) => ({ header: a.header, answer: a.selected.join(", ") })),
])

export const askResult = z.union([
  z
    .object({ answers: z.array(clientAnswer) })
    .transform(({ answers }) => ({ kind: "answers" as const, rows: answers })),
  z.object({ cancelled: z.literal(true) }).transform(() => ({ kind: "closed" as const, label: "Declined" })),
  z.record(z.string(), z.array(z.string())).transform((record) => ({
    kind: "answers" as const,
    rows: Object.entries(record).map(([header, labels]) => ({ header, answer: labels.join(", ") })),
  })),
  z.string().transform((text) => ({ kind: "closed" as const, label: closedLabel(text) })),
])

const meaningfulParts = (message: UIMessage) => message.parts.filter((part) => part.type !== "step-start")

/** The newest assistant message ends with questions that all have answers the server has not seen yet. */
export const askAnswered = ({ messages }: { messages: UIMessage[] }): boolean => {
  const last = messages.at(-1)

  if (last?.role !== "assistant") return false
  const parts = meaningfulParts(last)
  const firstAsk = parts.findIndex((part) => isAskPart(part))

  if (firstAsk === -1) return false
  const trailing = parts.slice(firstAsk)

  return trailing.every((part) => isAskPart(part) && part.state === "output-available")
}

/** Ask parts that wait for the user: unanswered, and at the end of the newest message. */
export const waitingAsks = (messages: UIMessage[]): Set<string> => {
  const last = messages.at(-1)

  if (last?.role !== "assistant") return new Set()
  const parts = meaningfulParts(last)
  const firstAsk = parts.findIndex((part) => isAskPart(part))

  if (firstAsk === -1) return new Set()

  const ids = parts
    .slice(firstAsk)
    .flatMap((part) => (isAskPart(part) && part.state === "input-available" ? [part.toolCallId] : []))

  return new Set(ids)
}
