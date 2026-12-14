import { isToolUIPart } from "ai"
import type { ToolUIPart, UIMessage } from "ai"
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

export type AskAnswer = { header: string; selected: Array<string> } | { header: string; custom_answer: string }

export type AskOutput = { answers: Array<AskAnswer> } | { cancelled: true }

export const isAskPart = (part: UIMessage["parts"][number]): part is ToolUIPart =>
  isToolUIPart(part) && part.type === ASK_PART

const closedLabel = (text: string): string => {
  if (text.startsWith("The user declined")) {
    return "Declined"
  }

  if (text.startsWith("The user did not answer")) {
    return "Skipped"
  }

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

const askParts = (messages: Array<UIMessage>): Array<ToolUIPart> => {
  const last = messages.at(-1)

  return last?.role === "assistant" ? last.parts.filter((part) => isAskPart(part)) : []
}

export const waitingAskIds = (messages: Array<UIMessage>): Set<string> =>
  new Set(askParts(messages).flatMap((part) => (part.state === "input-available" ? [part.toolCallId] : [])))

export const answersReady = (messages: Array<UIMessage>, answered: ReadonlySet<string>): boolean => {
  const asks = askParts(messages)

  return (
    asks.some((part) => answered.has(part.toolCallId) && part.state === "output-available") &&
    asks.every((part) => part.state !== "input-available")
  )
}

export const reopenAsks = (messages: Array<UIMessage>, ids: ReadonlySet<string>): Array<UIMessage> =>
  messages.map((message) => ({
    ...message,
    parts: message.parts.map((part): UIMessage["parts"][number] =>
      isAskPart(part) && ids.has(part.toolCallId) && part.state === "output-available"
        ? { type: part.type, toolCallId: part.toolCallId, state: "input-available", input: part.input }
        : part,
    ),
  }))
