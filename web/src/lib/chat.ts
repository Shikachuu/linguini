import { isToolUIPart, validateUIMessages } from "ai"
import type { SourceUrlUIPart, UIMessage } from "ai"
import { z } from "zod"
import { detailOf } from "@/api/fetcher"
import type { ThreadDetail } from "@/api/gen/model"
import { isAskPart } from "@/lib/ask"

const changeLine = z.object({
  ok: z.boolean(),
  message: z.string(),
  event_id: z
    .string()
    .nullish()
    .transform((id) => id ?? null),
  memory_id: z
    .string()
    .nullish()
    .transform((id) => id ?? null),
  action: z
    .enum(["add", "update", "remove", "restore"])
    .nullish()
    .transform((action) => action ?? null),
})

export type ChangeLine = z.infer<typeof changeLine>

export const changeLines = z
  .union([
    changeLine.transform((line) => [line]),
    z
      .object({ results: z.array(z.unknown()) })
      .transform(({ results }) => results.flatMap((result) => changeLine.safeParse(result).data ?? [])),
  ])
  .refine((lines) => lines.length > 0)

const TOOL_TITLES = new Map([
  ["list_items", "Checked the pantry"],
  ["search_items", "Searched the pantry"],
  ["add_items", "Added to the pantry"],
  ["consume_items", "Used from the pantry"],
  ["set_item", "Updated the pantry"],
  ["remove_item", "Removed from the pantry"],
  ["undo", "Undid changes"],
  ["list_recipes", "Looked up recipes"],
  ["get_recipe", "Read a recipe"],
  ["save_recipe", "Saved a recipe"],
  ["cook_recipe", "Cooked a recipe"],
  ["recipe_search", "Searched the web"],
  ["fetch_page", "Read a web page"],
  ["write_memory", "Updated the household profile"],
  ["read_memory", "Read the household profile"],
  ["forget_restriction", "Removed from the household profile"],
])

export const toolTitle = (name: string): string => {
  return TOOL_TITLES.get(name) ?? name.replaceAll("_", " ")
}

type RequestPart =
  | { type: "text"; text: string }
  | { type: string; toolCallId: string; state: "output-available"; input: Record<string, never>; output: unknown }

export const chatRequestBody = (id: string, messages: Array<UIMessage>, answered: ReadonlySet<string> = new Set()) => {
  const last = messages.at(-1)

  const parts = (last?.parts ?? []).flatMap((part): Array<RequestPart> => {
    if (part.type === "text" && last?.role === "user") {
      return [{ type: "text", text: part.text }]
    }

    if (
      last?.role === "assistant" &&
      isAskPart(part) &&
      part.state === "output-available" &&
      answered.has(part.toolCallId)
    ) {
      return [{ type: part.type, toolCallId: part.toolCallId, state: part.state, input: {}, output: part.output }]
    }

    return []
  })

  return {
    id,
    trigger: "submit-message",
    messages: last ? [{ id: last.id, role: last.role, parts }] : [],
  }
}

export const mergeAssistantMessages = (messages: Array<UIMessage>): Array<UIMessage> => {
  const merged: Array<UIMessage> = []

  for (const message of messages) {
    const previous = merged.at(-1)

    if (previous?.role === "assistant" && message.role === "assistant") {
      merged[merged.length - 1] = { ...previous, parts: [...previous.parts, ...message.parts] }
    } else {
      merged.push(message)
    }
  }

  return merged
}

export const chatErrorMessage = (error: Error): string => {
  return detailOf(error.message) ?? (error.message || "The reply failed.")
}

export const keyedParts = (message: UIMessage) => {
  return message.parts.map((part, position) => ({
    key: isToolUIPart(part) ? part.toolCallId : `${message.id}:${position}`,
    part,
  }))
}

export const threadMessages = async (messages: ThreadDetail["messages"]): Promise<Array<UIMessage>> => {
  if (messages.length === 0) {
    return []
  }

  return mergeAssistantMessages(await validateUIMessages({ messages }))
}

export const formatElapsed = (ms: number): string => {
  const seconds = Math.max(0, Math.floor(ms / 1000))

  if (seconds < 60) {
    return `${seconds}s`
  }

  return `${Math.floor(seconds / 60)}m ${String(seconds % 60).padStart(2, "0")}s`
}

export const sourcesOf = (message: UIMessage): Array<SourceUrlUIPart> => {
  const seen = new Set<string>()

  return message.parts.flatMap((part) => {
    if (part.type !== "source-url" || seen.has(part.url) || !isWebUrl(part.url)) {
      return []
    }

    seen.add(part.url)

    return [part]
  })
}

const isWebUrl = (url: string): boolean => {
  try {
    const { protocol } = new URL(url)

    return protocol === "https:" || protocol === "http:"
  } catch {
    return false
  }
}
