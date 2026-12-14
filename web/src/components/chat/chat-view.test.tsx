import { QueryClientProvider } from "@tanstack/react-query"
import { act, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import type { UIMessage } from "ai"
import { http, HttpResponse } from "msw"
import { afterEach, describe, expect, it, vi } from "vite-plus/test"
import { z } from "zod"
import { ChatView } from "@/components/chat/chat-view"
import { Toaster } from "@/components/ui/sonner"
import { forgetAllThreadChats, forgetThreadChat, threadChat } from "@/lib/thread-chat"
import { renderWithClient } from "@/test/render"
import { server } from "@/test/server"

const CHAT_URL = "*/api/households/h1/threads/:tid/chat"

const sse = (...chunks: Array<object>): Response => {
  const body = [...chunks.map((c) => `data: ${JSON.stringify(c)}\n\n`), "data: [DONE]\n\n"].join("")

  return new HttpResponse(body, {
    headers: { "content-type": "text/event-stream", "x-vercel-ai-ui-message-stream": "v1" },
  })
}

const reply = (text: string): Response =>
  sse(
    { type: "start" },
    { type: "text-start", id: text },
    { type: "text-delta", id: text, delta: text },
    { type: "text-end", id: text },
    { type: "finish" },
  )

const chatBody = z.object({ messages: z.tuple([z.object({ parts: z.tuple([z.object({ text: z.string() })]) })]) })

const sentText = async (request: Request): Promise<string> => {
  return chatBody.parse(await request.json()).messages[0].parts[0].text
}

const gate = () => {
  const target = new EventTarget()

  const opened = new Promise<Event>((resolve) => {
    target.addEventListener("open", resolve, { once: true })
  })

  return {
    opened,
    open: () => {
      target.dispatchEvent(new Event("open"))
    },
  }
}

const view = (messages: Array<UIMessage> = [], loadedAt = 0) => (
  <ChatView hid="h1" tid="t1" initialMessages={messages} loadedAt={loadedAt} />
)

const said = (id: string, role: UIMessage["role"], text: string): UIMessage => ({
  id,
  role,
  parts: [{ type: "text", text }],
})

const input = () => screen.getByPlaceholderText("Message the kitchen")

const startHeldReply = async (release: ReturnType<typeof gate>, text = "late") => {
  server.use(
    http.post(CHAT_URL, async () => {
      await release.opened

      return reply(text)
    }),
  )
  renderWithClient(view())
  await userEvent.type(input(), "first{Enter}")
  await screen.findByText("Working")
}

afterEach(() => {
  forgetAllThreadChats()
  vi.useRealTimers()
})

describe("ChatView", () => {
  it("posts the newest message with the CSRF header and renders the streamed reply", async () => {
    let request: { headers: Headers; body: unknown } | undefined
    server.use(
      http.post(CHAT_URL, async ({ request: r }) => {
        request = { headers: r.headers, body: await r.json() }

        return reply("Added rice.")
      }),
    )
    renderWithClient(view())
    await userEvent.type(input(), "add rice{Enter}")
    expect(await screen.findByText("Added rice.")).toBeInTheDocument()
    expect(request?.headers.get("x-requested-with")).toBe("linguini")
    expect(request?.body).toMatchObject({
      trigger: "submit-message",
      messages: [{ role: "user", parts: [{ type: "text", text: "add rice" }] }],
    })
  })

  it("lists the pages the reply used as sources that open in a new tab", async () => {
    const source = { type: "source-url", sourceId: "s1", url: "https://www.receptek.test/lecso", title: "Lecsó" }
    server.use(
      http.post(CHAT_URL, () =>
        sse(
          { type: "start" },
          { type: "text-start", id: "a" },
          { type: "text-delta", id: "a", delta: "Itt a recept." },
          { type: "text-end", id: "a" },
          source,
          { ...source, sourceId: "s2" },
          { type: "source-url", sourceId: "s3", url: "javascript:alert(1)", title: "Bad" },
          { type: "finish" },
        ),
      ),
    )
    renderWithClient(view())
    await userEvent.type(input(), "lecsó{Enter}")
    const sources = await screen.findByRole("region", { name: "Sources" })
    const links = within(sources).getAllByRole("link")
    expect(links).toHaveLength(1)
    expect(links[0]).toHaveAttribute("href", "https://www.receptek.test/lecso")
    expect(links[0]).toHaveAttribute("target", "_blank")
    expect(links[0]).toHaveAttribute("rel", "noopener noreferrer nofollow")
    expect(links[0]).toHaveTextContent("Lecsó")
    expect(links[0]).toHaveTextContent("receptek.test")
  })

  it("shows the server's reason when the thread is busy", async () => {
    server.use(
      http.post(CHAT_URL, () => HttpResponse.json({ detail: "This thread is already answering" }, { status: 409 })),
    )
    renderWithClient(
      <>
        {view()}
        <Toaster />
      </>,
    )
    await userEvent.type(input(), "hello{Enter}")
    await waitFor(() => expect(screen.getByText("This thread is already answering")).toBeInTheDocument())
  })

  it("ignores a blank message", async () => {
    const sent: Array<string> = []
    server.use(
      http.post(CHAT_URL, async ({ request }) => {
        sent.push(await sentText(request))

        return reply("never")
      }),
    )
    renderWithClient(view())
    await userEvent.type(input(), "   {Enter}")
    expect(screen.queryByText("Working")).not.toBeInTheDocument()
    expect(sent).toEqual([])
  })
})

describe("ChatView while a reply is running", () => {
  it("counts the elapsed seconds until the reply finishes", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true, toFake: ["setInterval", "clearInterval", "Date"] })
    const release = gate()
    await startHeldReply(release, "Done.")
    expect(screen.getByText("Working").parentElement).toHaveTextContent(/Working\s*0s/u)
    act(() => {
      vi.advanceTimersByTime(3000)
    })
    expect(screen.getByText("Working").parentElement).toHaveTextContent(/Working\s*3s/u)
    release.open()
    expect(await screen.findByText("Done.")).toBeInTheDocument()
    expect(screen.queryByText("Working")).not.toBeInTheDocument()
  })

  it("queues a message sent during a reply and sends it once the reply finishes", async () => {
    const release = gate()
    const sent: Array<string> = []
    server.use(
      http.post(
        CHAT_URL,
        async ({ request }) => {
          sent.push(await sentText(request))
          await release.opened

          return reply("re: first")
        },
        { once: true },
      ),
      http.post(CHAT_URL, async ({ request }) => {
        sent.push(await sentText(request))

        return reply("re: second")
      }),
    )
    renderWithClient(view())
    await userEvent.type(input(), "first{Enter}")
    await screen.findByText("Working")
    await userEvent.type(input(), "second{Enter}")
    expect(screen.getByText("second")).toBeInTheDocument()
    expect(screen.getByText("Queued")).toBeInTheDocument()
    expect(sent).toEqual(["first"])
    release.open()
    expect(await screen.findByText("re: second")).toBeInTheDocument()
    expect(sent).toEqual(["first", "second"])
    expect(screen.queryByText("Queued")).not.toBeInTheDocument()
  })

  it("never sends a queued message that was removed", async () => {
    const release = gate()
    const sent: Array<string> = []
    server.use(
      http.post(CHAT_URL, async ({ request }) => {
        sent.push(await sentText(request))
        await release.opened

        return reply("re: first")
      }),
    )
    renderWithClient(view())
    await userEvent.type(input(), "first{Enter}")
    await screen.findByText("Working")
    await userEvent.type(input(), "second{Enter}")
    await userEvent.click(screen.getByRole("button", { name: "Remove queued message" }))
    expect(screen.queryByText("second")).not.toBeInTheDocument()
    release.open()
    expect(await screen.findByText("re: first")).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByText("Working")).not.toBeInTheDocument())
    expect(sent).toEqual(["first"])
  })

  it("puts queued messages before the draft in the input when the reply is stopped", async () => {
    const release = gate()
    await startHeldReply(release)
    await userEvent.type(input(), "second{Enter}")
    await userEvent.type(input(), "draft")
    await userEvent.click(screen.getByRole("button", { name: "Stop" }))
    expect(input()).toHaveValue("second\n\ndraft")
    expect(screen.queryByText("Queued")).not.toBeInTheDocument()
    release.open()
    await waitFor(() => expect(screen.queryByText("Working")).not.toBeInTheDocument())
    expect(screen.queryByText("late")).not.toBeInTheDocument()
  })
})

describe("ChatView when a reply fails", () => {
  it("puts queued messages back into the input instead of sending them", async () => {
    const release = gate()
    const sent: Array<string> = []
    server.use(
      http.post(CHAT_URL, async ({ request }) => {
        sent.push(await sentText(request))
        await release.opened

        return HttpResponse.json({ detail: "The model failed" }, { status: 500 })
      }),
    )
    renderWithClient(view())
    await userEvent.type(input(), "first{Enter}")
    await screen.findByText("Working")
    await userEvent.type(input(), "second{Enter}")
    release.open()
    await waitFor(() => expect(input()).toHaveValue("second"))
    expect(screen.queryByText("Queued")).not.toBeInTheDocument()
    expect(sent).toEqual(["first"])
  })
})

describe("ChatView across visits", () => {
  it("keeps a pending message and its reply when the view is left and reopened", async () => {
    const release = gate()
    server.use(
      http.post(CHAT_URL, async () => {
        await release.opened

        return reply("Saved.")
      }),
    )
    const first = renderWithClient(view())
    await userEvent.type(input(), "save it{Enter}")
    await screen.findByText("Working")
    first.unmount()
    release.open()
    renderWithClient(view())
    expect(screen.getByText("save it")).toBeInTheDocument()
    expect(await screen.findByText("Saved.")).toBeInTheDocument()
  })

  it("shows messages others added once the server returns newer history", () => {
    const first = renderWithClient(view([said("m1", "user", "mine")], 1))
    first.unmount()
    const second = renderWithClient(view([said("m1", "user", "mine")], 1))
    expect(screen.getByText("mine")).toBeInTheDocument()
    second.rerender(
      <QueryClientProvider client={second.queryClient}>
        {view([said("m1", "user", "mine"), said("m2", "user", "from a housemate")], 2)}
      </QueryClientProvider>,
    )
    expect(screen.getByText("from a housemate")).toBeInTheDocument()
  })

  it("starts from the server's history after the chat is forgotten", () => {
    const first = renderWithClient(view([said("m1", "user", "old")], 5))
    first.unmount()
    forgetThreadChat("t1")
    renderWithClient(view([said("m2", "user", "fresh")], 1))
    expect(screen.getByText("fresh")).toBeInTheDocument()
    expect(screen.queryByText("old")).not.toBeInTheDocument()
  })
})

const rerenderWith = (rendered: ReturnType<typeof renderWithClient>, messages: Array<UIMessage>, loadedAt: number) => {
  rendered.rerender(<QueryClientProvider client={rendered.queryClient}>{view(messages, loadedAt)}</QueryClientProvider>)
}

describe("ChatView keeping local messages", () => {
  it("keeps a message the server rejected when newer history arrives", async () => {
    server.use(http.post(CHAT_URL, () => HttpResponse.json({ detail: "Too long" }, { status: 413 })))
    const rendered = renderWithClient(view())
    await userEvent.type(input(), "very long{Enter}")
    await waitFor(() => expect(screen.queryByText("Working")).not.toBeInTheDocument())
    rerenderWith(rendered, [], Date.now() + 1000)
    expect(screen.getByText("very long")).toBeInTheDocument()
  })

  it("keeps a stopped message when newer history arrives", async () => {
    const release = gate()
    server.use(
      http.post(CHAT_URL, async () => {
        await release.opened

        return reply("late")
      }),
    )
    const rendered = renderWithClient(view())
    await userEvent.type(input(), "stopped{Enter}")
    await screen.findByText("Working")
    await userEvent.click(screen.getByRole("button", { name: "Stop" }))

    await waitFor(() => {
      expect(screen.queryByText("Working")).not.toBeInTheDocument()
    })

    rerenderWith(rendered, [], Date.now() + 1000)
    expect(screen.getByText("stopped")).toBeInTheDocument()
    release.open()
  })

  it("keeps a running reply when newer history arrives mid-reply", async () => {
    const release = gate()
    server.use(
      http.post(CHAT_URL, async () => {
        await release.opened

        return reply("streamed")
      }),
    )
    const rendered = renderWithClient(view())
    await userEvent.type(input(), "first{Enter}")
    await screen.findByText("Working")
    rerenderWith(rendered, [said("m9", "user", "from a housemate")], Date.now() + 1000)
    expect(screen.getByText("first")).toBeInTheDocument()
    expect(screen.queryByText("from a housemate")).not.toBeInTheDocument()
    release.open()
    expect(await screen.findByText("streamed")).toBeInTheDocument()
  })

  it("ignores history loaded before the last reply finished", async () => {
    server.use(http.post(CHAT_URL, () => reply("fresh reply")))
    const rendered = renderWithClient(view([], 1))
    await userEvent.type(input(), "hi{Enter}")
    expect(await screen.findByText("fresh reply")).toBeInTheDocument()
    rerenderWith(rendered, [], 2)
    expect(screen.getByText("fresh reply")).toBeInTheDocument()
  })

  it("stays silent when a forgotten chat's reply fails", async () => {
    const release = gate()
    server.use(
      http.post(CHAT_URL, async () => {
        await release.opened

        return HttpResponse.json({ detail: "Thread not found" }, { status: 404 })
      }),
    )

    const rendered = renderWithClient(
      <>
        {view()}
        <Toaster />
      </>,
    )

    await userEvent.type(input(), "first{Enter}")
    await screen.findByText("Working")
    const { chat } = threadChat(rendered.queryClient, "h1", "t1", [], 0)

    forgetThreadChat("t1")
    release.open()

    await waitFor(() => {
      expect(chat.status).not.toBe("submitted")
    })
    expect(screen.queryByText("Thread not found")).not.toBeInTheDocument()
  })
})
