import { QueryClient } from "@tanstack/react-query"
import { act, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import type { UIMessage } from "ai"
import { http, HttpResponse } from "msw"
import { afterEach, describe, expect, it } from "vite-plus/test"
import { ChatView } from "@/components/chat/chat-view"
import { forgetAllThreadChats, threadChat } from "@/lib/thread-chat"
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

const DIET = {
  header: "Diet",
  question: "Any diet?",
  options: [{ label: "Vegan", description: "No animal products" }, { label: "None" }],
}

const DISH = {
  header: "Dish",
  question: "Which dishes?",
  options: [{ label: "Soup" }, { label: "Stew" }],
  multi_select: true,
}

const ask = (questions: Array<object>): Response =>
  sse(
    { type: "start" },
    { type: "tool-input-available", toolCallId: "c1", toolName: "ask_user_question", input: { questions } },
    { type: "finish" },
  )

const scripted = (...responses: Array<() => Response>) => {
  const bodies: Array<unknown> = []
  server.use(
    http.post(CHAT_URL, async ({ request }) => {
      bodies.push(await request.json())

      return (responses.shift() ?? (() => reply("unexpected")))()
    }),
  )

  return bodies
}

const view = (messages: Array<UIMessage> = []) => <ChatView hid="h1" tid="t1" initialMessages={messages} loadedAt={0} />

const input = () => screen.getByPlaceholderText("Message the kitchen")

const asked = (part: UIMessage["parts"][number]): Array<UIMessage> => [
  { id: "u1", role: "user", parts: [{ type: "text", text: "dinner?" }] },
  { id: "a1", role: "assistant", parts: [part] },
]

afterEach(() => {
  forgetAllThreadChats()
})

describe("AskUserPart", () => {
  it("asks questions with a form and resumes the reply with the answers", async () => {
    const bodies = scripted(
      () => ask([DIET, DISH]),
      () => reply("Vegan soup it is."),
    )

    renderWithClient(view())
    await userEvent.type(input(), "dinner?{Enter}")
    const form = await screen.findByRole("region", { name: "Questions from the assistant" })
    const send = within(form).getByRole("button", { name: "Send answers" })
    expect(send).toBeDisabled()
    await userEvent.click(within(form).getByRole("radio", { name: /Vegan/u }))
    await userEvent.click(within(form).getByRole("checkbox", { name: "Soup" }))
    await userEvent.type(within(form).getByRole("textbox", { name: "Other answer for Dish" }), "Lecsó")
    await userEvent.click(send)

    expect(await screen.findByText("Vegan soup it is.")).toBeInTheDocument()
    expect(bodies).toHaveLength(2)
    expect(bodies[1]).toMatchObject({
      trigger: "submit-message",
      messages: [
        {
          role: "assistant",
          parts: [
            {
              type: "tool-ask_user_question",
              toolCallId: "c1",
              state: "output-available",
              output: {
                answers: [
                  { header: "Diet", selected: ["Vegan"] },
                  { header: "Dish", custom_answer: "Lecsó" },
                ],
              },
            },
          ],
        },
      ],
    })
    expect(within(form).queryByRole("button", { name: "Send answers" })).not.toBeInTheDocument()
    expect(within(form).getByText("Lecsó")).toBeInTheDocument()
  })

  it("answers a second question that arrives in the same assistant message", async () => {
    const bodies = scripted(
      () => ask([DIET]),
      () =>
        sse(
          { type: "start" },
          { type: "text-start", id: "t" },
          { type: "text-delta", id: "t", delta: "One more:" },
          { type: "text-end", id: "t" },
          {
            type: "tool-input-available",
            toolCallId: "c2",
            toolName: "ask_user_question",
            input: { questions: [DISH] },
          },
          { type: "finish" },
        ),
      () => reply("Soup it is."),
    )

    renderWithClient(view())
    await userEvent.type(input(), "dinner?{Enter}")
    await userEvent.click(await screen.findByRole("radio", { name: /Vegan/u }))
    await userEvent.click(screen.getByRole("button", { name: "Send answers" }))
    await userEvent.click(await screen.findByRole("checkbox", { name: "Soup" }))
    await userEvent.click(screen.getByRole("button", { name: "Send answers" }))

    expect(await screen.findByText("Soup it is.")).toBeInTheDocument()
    expect(bodies).toHaveLength(3)
    expect(bodies[2]).toMatchObject({
      messages: [{ parts: [{ toolCallId: "c2", output: { answers: [{ header: "Dish", selected: ["Soup"] }] } }] }],
    })
    expect(bodies[2]).not.toMatchObject({ messages: [{ parts: [{ toolCallId: "c1" }] }] })
  })
})

describe("AskUserPart closing", () => {
  it("reopens the form when the server rejects the answer", async () => {
    const bodies = scripted(
      () => ask([DIET]),
      () => HttpResponse.json({ detail: "The answer is not in the expected shape" }, { status: 422 }),
    )

    renderWithClient(view())
    await userEvent.type(input(), "dinner?{Enter}")
    await userEvent.click(await screen.findByRole("radio", { name: /Vegan/u }))
    await userEvent.click(screen.getByRole("button", { name: "Send answers" }))
    expect(await screen.findByRole("button", { name: "Send answers" })).toBeInTheDocument()
    expect(bodies).toHaveLength(2)
  })

  it("lets the user skip the questions", async () => {
    const bodies = scripted(
      () => ask([DIET]),
      () => reply("I'll pick something."),
    )

    renderWithClient(view())
    await userEvent.type(input(), "dinner?{Enter}")
    await userEvent.click(await screen.findByRole("button", { name: "Skip" }))
    expect(await screen.findByText("I'll pick something.")).toBeInTheDocument()
    expect(bodies[1]).toMatchObject({ messages: [{ parts: [{ output: { cancelled: true } }] }] })
    expect(screen.getByText("Declined")).toBeInTheDocument()
  })

  it("shows a reloaded pending question as a form", () => {
    renderWithClient(
      view(
        asked({
          type: "tool-ask_user_question",
          toolCallId: "c1",
          state: "input-available",
          input: { questions: [DIET] },
        }),
      ),
    )
    expect(screen.getByRole("button", { name: "Send answers" })).toBeInTheDocument()
  })

  it("shows a question closed by a typed message as skipped", () => {
    renderWithClient(
      view(
        asked({
          type: "tool-ask_user_question",
          toolCallId: "c1",
          state: "output-available",
          input: { questions: [DIET] },
          output: "The user did not answer these questions and wrote a new message instead.",
        }),
      ),
    )
    expect(screen.getByText("Skipped")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Send answers" })).not.toBeInTheDocument()
  })
})

describe("AskUserPart after a failed answer", () => {
  it("lets the server's thread replace the form when the question was already answered", async () => {
    const pending = asked({
      type: "tool-ask_user_question",
      toolCallId: "c1",
      state: "input-available",
      input: { questions: [DIET] },
    })

    scripted(() => HttpResponse.json({ detail: "No question is waiting for an answer" }, { status: 409 }))
    renderWithClient(view(pending))
    await userEvent.click(screen.getByRole("radio", { name: /Vegan/u }))
    await userEvent.click(screen.getByRole("button", { name: "Send answers" }))
    expect(await screen.findByRole("button", { name: "Send answers" })).toBeInTheDocument()

    const answeredElsewhere = asked({
      type: "tool-ask_user_question",
      toolCallId: "c1",
      state: "output-available",
      input: { questions: [DIET] },
      output: { Diet: ["None"] },
    })

    act(() => {
      threadChat(new QueryClient(), "h1", "t1", [], 0).sync(answeredElsewhere, Date.now())
    })
    expect(await screen.findByText("None")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Send answers" })).not.toBeInTheDocument()
  })
})

describe("AskUserPart form", () => {
  it("accepts an Other answer alone and drops it when an option is ticked", async () => {
    renderWithClient(
      view(
        asked({
          type: "tool-ask_user_question",
          toolCallId: "c1",
          state: "input-available",
          input: { questions: [DISH] },
        }),
      ),
    )
    const other = screen.getByRole("textbox", { name: "Other answer for Dish" })
    await userEvent.type(other, "Lecsó")
    expect(screen.getByRole("button", { name: "Send answers" })).toBeEnabled()
    await userEvent.click(screen.getByRole("checkbox", { name: "Soup" }))
    expect(other).toHaveValue("")
    expect(screen.getByRole("checkbox", { name: "Soup" })).toHaveProperty("checked", true)
  })

  it("reopens a locally answered question when the user types a message instead", async () => {
    const twoCalls: Array<UIMessage> = [
      { id: "u1", role: "user", parts: [{ type: "text", text: "dinner?" }] },
      {
        id: "a1",
        role: "assistant",
        parts: [
          { type: "tool-ask_user_question", toolCallId: "c1", state: "input-available", input: { questions: [DIET] } },
          { type: "tool-ask_user_question", toolCallId: "c2", state: "input-available", input: { questions: [DISH] } },
        ],
      },
    ]

    const bodies = scripted(() => reply("Fine."))
    renderWithClient(view(twoCalls))
    const [first] = screen.getAllByRole("region", { name: "Questions from the assistant" })
    await userEvent.click(within(first).getByRole("radio", { name: /Vegan/u }))
    await userEvent.click(within(first).getByRole("button", { name: "Send answers" }))
    expect(bodies).toHaveLength(0)
    await userEvent.type(input(), "just pick{Enter}")
    expect(await screen.findByText("Fine.")).toBeInTheDocument()
    expect(bodies[0]).toMatchObject({ messages: [{ role: "user", parts: [{ type: "text", text: "just pick" }] }] })
    expect(within(first).getByText("Not answered")).toBeInTheDocument()
  })
})
