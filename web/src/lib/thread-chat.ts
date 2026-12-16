import { Chat } from "@ai-sdk/react"
import type { QueryClient } from "@tanstack/react-query"
import { DefaultChatTransport } from "ai"
import type { UIMessage } from "ai"
import { nanoid } from "nanoid"
import { toast } from "sonner"
import { apiHeaders } from "@/api/fetcher"
import { getGetThreadQueryKey, getListThreadsQueryKey } from "@/api/gen/endpoints/chat/chat"
import { ASK_TOOL, answersReady, reopenAsks } from "@/lib/ask"
import type { AskOutput } from "@/lib/ask"
import { chatErrorMessage, chatRequestBody } from "@/lib/chat"
import { invalidatePantry } from "@/lib/pantry"
import { invalidateRecipes } from "@/lib/recipes"

export type QueuedMessage = {
  id: string
  text: string
}

export type ThreadChatState = {
  queued: ReadonlyArray<QueuedMessage>
  startedAt: number | null
  returned: string | null
}

const chatTransport = (hid: string, tid: string, takeAnswered: () => ReadonlySet<string>) => {
  return new DefaultChatTransport({
    api: `/api/households/${hid}/threads/${tid}/chat`,
    headers: () => Object.fromEntries(apiHeaders("POST")),
    credentials: "same-origin",
    prepareSendMessagesRequest: ({ id, messages }) => ({ body: chatRequestBody(id, messages, takeAnswered()) }),
  })
}

export class ThreadChat {
  readonly hid: string
  readonly chat: Chat<UIMessage>
  #state: ThreadChatState = { queued: [], startedAt: null, returned: null }
  #syncedAt: number
  #forgotten = false
  #interrupted = false
  #answered = new Set<string>()
  #sentAnswers: ReadonlySet<string> = new Set()
  readonly #listeners = new Set<() => void>()

  constructor(queryClient: QueryClient, hid: string, tid: string, messages: Array<UIMessage>, loadedAt: number) {
    this.hid = hid
    this.#syncedAt = loadedAt
    this.chat = new Chat({
      id: tid,
      messages,
      transport: chatTransport(hid, tid, () => {
        const answered = this.#answered
        this.#answered = new Set()
        this.#sentAnswers = answered

        return answered
      }),
      sendAutomaticallyWhen: ({ messages: current }) => answersReady(current, this.#answered),
      onFinish: ({ isAbort, isError }) => {
        if (this.#forgotten) {
          return
        }

        this.#setState({ ...this.#state, startedAt: null })
        void Promise.all([
          queryClient.invalidateQueries({ queryKey: getListThreadsQueryKey(hid) }),
          queryClient.invalidateQueries({ queryKey: getGetThreadQueryKey(hid, tid) }),
          invalidatePantry(queryClient, hid),
          invalidateRecipes(queryClient, hid),
        ])

        const sentAnswers = this.#sentAnswers
        this.#sentAnswers = new Set()

        if (isError || isAbort) {
          this.#returnQueued()

          if (isError && sentAnswers.size > 0) {
            this.#interrupted = false
            this.chat.messages = reopenAsks(this.chat.messages, sentAnswers)

            return
          }

          this.#interrupted = true

          return
        }

        this.#interrupted = false
        this.#syncedAt = Date.now()
        queueMicrotask(() => {
          this.#sendNext()
        })
      },
      onError: (error) => {
        if (!this.#forgotten) {
          toast.error(chatErrorMessage(error))
        }
      },
    })
  }

  readonly subscribe = (listener: () => void) => {
    this.#listeners.add(listener)

    return () => {
      this.#listeners.delete(listener)
    }
  }

  readonly getState = () => this.#state

  get busy() {
    return this.chat.status === "submitted" || this.chat.status === "streaming"
  }

  submit(text: string) {
    if (this.#forgotten) {
      return
    }

    if (this.busy) {
      this.#setState({ ...this.#state, queued: [...this.#state.queued, { id: nanoid(), text }] })
    } else {
      this.#send(text)
    }
  }

  answer(toolCallId: string, output: AskOutput) {
    if (this.#forgotten || this.busy) {
      return
    }

    this.#answered = new Set([...this.#answered, toolCallId])
    this.#setState({ ...this.#state, startedAt: Date.now() })
    void this.chat.addToolOutput({ tool: ASK_TOOL, toolCallId, output })
  }

  unqueue(id: string) {
    this.#setState({ ...this.#state, queued: this.#state.queued.filter((message) => message.id !== id) })
  }

  stop() {
    this.#returnQueued()
    void this.chat.stop()
  }

  takeReturned(): string | null {
    const { returned } = this.#state

    if (returned !== null) {
      this.#setState({ ...this.#state, returned: null })
    }

    return returned
  }

  sync(messages: Array<UIMessage>, loadedAt: number) {
    if (this.#interrupted || this.busy || this.#state.queued.length > 0 || loadedAt <= this.#syncedAt) {
      return
    }

    this.#syncedAt = loadedAt
    this.#answered = new Set()
    this.chat.messages = messages
  }

  forget() {
    this.#forgotten = true
    void this.chat.stop()
  }

  #send(text: string) {
    if (this.#answered.size > 0) {
      this.chat.messages = reopenAsks(this.chat.messages, this.#answered)
      this.#answered = new Set()
    }

    this.#setState({ ...this.#state, startedAt: Date.now() })
    void this.chat.sendMessage({ text })
  }

  #sendNext() {
    const [next, ...rest] = this.#state.queued

    if (next === undefined || this.busy) {
      return
    }

    this.#setState({ ...this.#state, queued: rest })
    this.#send(next.text)
  }

  #returnQueued() {
    if (this.#state.queued.length === 0) {
      return
    }

    const texts = [this.#state.returned, ...this.#state.queued.map((message) => message.text)]
    const returned = texts.filter((text) => text !== null).join("\n\n")
    this.#setState({ ...this.#state, queued: [], returned })
  }

  #setState(state: ThreadChatState) {
    this.#state = state

    for (const listener of this.#listeners) {
      listener()
    }
  }
}

const threadChats = new Map<string, ThreadChat>()

export const threadChat = (
  queryClient: QueryClient,
  hid: string,
  tid: string,
  messages: Array<UIMessage>,
  loadedAt: number,
): ThreadChat => {
  const existing = threadChats.get(tid)

  if (existing) {
    return existing
  }

  const created = new ThreadChat(queryClient, hid, tid, messages, loadedAt)
  threadChats.set(tid, created)

  return created
}

export const forgetThreadChat = (tid: string) => {
  threadChats.get(tid)?.forget()
  threadChats.delete(tid)
}

export const forgetHouseholdChats = (hid: string) => {
  for (const [tid, session] of threadChats) {
    if (session.hid === hid) {
      forgetThreadChat(tid)
    }
  }
}

export const forgetAllThreadChats = () => {
  for (const tid of threadChats.keys()) {
    forgetThreadChat(tid)
  }
}
