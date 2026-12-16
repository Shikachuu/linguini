import { useChat } from "@ai-sdk/react"
import { useQueryClient } from "@tanstack/react-query"
import { isToolUIPart } from "ai"
import type { UIMessage } from "ai"
import { XIcon } from "lucide-react"
import { useEffect, useRef, useState, useSyncExternalStore } from "react"
import type { StickToBottomContext } from "use-stick-to-bottom"
import {
  Conversation,
  ConversationContent,
  ConversationEmptyState,
  ConversationScrollButton,
} from "@/components/ai-elements/conversation"
import { Message, MessageContent, MessageResponse } from "@/components/ai-elements/message"
import {
  PromptInput,
  PromptInputBody,
  PromptInputFooter,
  PromptInputProvider,
  PromptInputSubmit,
  PromptInputTextarea,
  usePromptInputController,
} from "@/components/ai-elements/prompt-input"
import { AskUserPart } from "@/components/chat/ask-user-part"
import { Sources } from "@/components/chat/sources"
import { ToolPart } from "@/components/chat/tool-part"
import { Button } from "@/components/ui/button"
import { Spinner } from "@/components/ui/spinner"
import { isAskPart, waitingAskIds } from "@/lib/ask"
import { formatElapsed, keyedParts, sourcesOf } from "@/lib/chat"
import { threadChat } from "@/lib/thread-chat"
import type { ThreadChat } from "@/lib/thread-chat"

type ChatViewProps = {
  hid: string
  tid: string
  initialMessages: Array<UIMessage>
  loadedAt: number
}

const Elapsed = ({ since }: { since: number }) => {
  const [now, setNow] = useState(Date.now)

  useEffect(() => {
    const timer = setInterval(() => {
      setNow(Date.now())
    }, 1000)

    return () => {
      clearInterval(timer)
    }
  }, [])

  return <span className="tabular-nums">{formatElapsed(now - since)}</span>
}

const Working = ({ startedAt }: { startedAt: number | null }) => {
  return (
    <output className="flex items-center gap-2 text-sm text-muted-foreground">
      <Spinner aria-hidden />
      <span className="animate-pulse">Working</span>
      {startedAt !== null && <Elapsed since={startedAt} />}
    </output>
  )
}

const Composer = ({ session, onSend }: { session: ThreadChat; onSend: () => void }) => {
  const { status } = useChat({ chat: session.chat })
  const { returned } = useSyncExternalStore(session.subscribe, session.getState)
  const { textInput } = usePromptInputController()

  useEffect(() => {
    if (returned === null) {
      return
    }

    const draft = textInput.value.trim()
    textInput.setInput(draft ? `${returned}\n\n${draft}` : returned)
    session.takeReturned()
  }, [returned, session, textInput])

  return (
    <PromptInput
      onSubmit={({ text }) => {
        const message = text.trim()

        if (!message) {
          return
        }

        session.submit(message)
        onSend()
      }}
    >
      <PromptInputBody>
        <PromptInputTextarea placeholder="Message the kitchen" />
      </PromptInputBody>
      <PromptInputFooter className="justify-end">
        <PromptInputSubmit
          status={status}
          onStop={() => {
            session.stop()
          }}
        />
      </PromptInputFooter>
    </PromptInput>
  )
}

export const ChatView = ({ hid, tid, initialMessages, loadedAt }: ChatViewProps) => {
  const queryClient = useQueryClient()
  const [session] = useState(() => threadChat(queryClient, hid, tid, initialMessages, loadedAt))
  const { messages, status } = useChat({ chat: session.chat })
  const { queued, startedAt } = useSyncExternalStore(session.subscribe, session.getState)
  const scroll = useRef<StickToBottomContext>(null)
  const busy = status === "submitted" || status === "streaming"
  const waiting = waitingAskIds(messages)

  useEffect(() => {
    session.sync(initialMessages, loadedAt)
  }, [session, initialMessages, loadedAt])

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <Conversation contextRef={scroll}>
        <ConversationContent className="mx-auto w-full max-w-3xl gap-4">
          {messages.length === 0 && queued.length === 0 ? (
            <ConversationEmptyState
              title="What's cooking?"
              description="Tell me what you bought or used, ask what to cook, or ask me to check Kifli."
            />
          ) : (
            messages.map((message) => (
              <Message key={message.id} from={message.role}>
                <MessageContent>
                  {keyedParts(message).map(({ key, part }) => {
                    if (part.type === "text") {
                      return message.role === "assistant" ? (
                        <MessageResponse key={key}>{part.text}</MessageResponse>
                      ) : (
                        <p key={key} className="whitespace-pre-wrap">
                          {part.text}
                        </p>
                      )
                    }

                    if (isAskPart(part)) {
                      return (
                        <AskUserPart
                          key={key}
                          part={part}
                          waiting={!busy && waiting.has(part.toolCallId)}
                          onAnswer={(output) => {
                            session.answer(part.toolCallId, output)
                          }}
                        />
                      )
                    }

                    if (isToolUIPart(part)) {
                      return <ToolPart key={key} hid={hid} part={part} />
                    }

                    return null
                  })}
                  {message.role === "assistant" && <Sources sources={sourcesOf(message)} />}
                </MessageContent>
              </Message>
            ))
          )}
          {busy && <Working startedAt={startedAt} />}
          {queued.map(({ id, text }) => (
            <Message key={id} from="user" className="opacity-60">
              <MessageContent>
                <p className="whitespace-pre-wrap">{text}</p>
              </MessageContent>
              <div className="flex items-center gap-1 self-end text-xs text-muted-foreground">
                Queued
                <Button
                  variant="ghost"
                  size="icon-xs"
                  aria-label="Remove queued message"
                  onClick={() => {
                    session.unqueue(id)
                  }}
                >
                  <XIcon />
                </Button>
              </div>
            </Message>
          ))}
        </ConversationContent>
        <ConversationScrollButton />
      </Conversation>
      <div className="mx-auto w-full max-w-3xl p-3">
        <PromptInputProvider>
          <Composer
            session={session}
            onSend={() => {
              void scroll.current?.scrollToBottom()
            }}
          />
        </PromptInputProvider>
      </div>
    </div>
  )
}
