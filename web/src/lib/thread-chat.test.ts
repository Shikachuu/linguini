import { QueryClient } from "@tanstack/react-query"
import { waitFor } from "@testing-library/react"
import { http, HttpResponse } from "msw"
import { afterEach, describe, expect, it } from "vite-plus/test"
import { server } from "@/test/server"
import { forgetAllThreadChats, forgetHouseholdChats, threadChat } from "./thread-chat"
import type { ThreadChat } from "./thread-chat"

const CHAT_URL = "*/api/households/h1/threads/:tid/chat"

const held = () => {
  const target = new EventTarget()

  const released = new Promise((resolve) => {
    target.addEventListener("release", resolve, { once: true })
  })

  return {
    released,
    release: () => {
      target.dispatchEvent(new Event("release"))
    },
  }
}

const failAfter = (released: Promise<unknown>) =>
  http.post(
    CHAT_URL,
    async () => {
      await released

      return HttpResponse.json({ detail: "failed" }, { status: 500 })
    },
    { once: true },
  )

const settled = (session: ThreadChat, busy: boolean) =>
  waitFor(() => {
    expect(session.busy).toBe(busy)
  })

afterEach(() => {
  forgetAllThreadChats()
})

describe("ThreadChat", () => {
  it("returns queued texts oldest first when they come back more than once before the input takes them", async () => {
    const stopped = held()
    const failed = held()
    server.use(failAfter(stopped.released), failAfter(failed.released))
    const session = threadChat(new QueryClient(), "h1", "t1", [], 0)
    session.submit("first")
    await settled(session, true)
    session.submit("one")
    session.stop()
    await settled(session, false)
    session.submit("second")
    await settled(session, true)
    session.submit("two")
    failed.release()

    await waitFor(() => {
      expect(session.getState().returned).toBe("one\n\ntwo")
    })

    expect(session.takeReturned()).toBe("one\n\ntwo")
    expect(session.getState().returned).toBeNull()
    stopped.release()
  })

  it("ignores messages submitted after the chat was forgotten", () => {
    const session = threadChat(new QueryClient(), "h1", "t2", [], 0)
    forgetAllThreadChats()
    session.submit("late")
    expect(session.chat.messages).toEqual([])
    expect(session.getState().queued).toEqual([])
  })

  it("forgets only the chats of the given household", () => {
    const queryClient = new QueryClient()
    const home = threadChat(queryClient, "h1", "t-home", [], 0)
    const work = threadChat(queryClient, "h2", "t-work", [], 0)
    forgetHouseholdChats("h1")
    expect(threadChat(queryClient, "h1", "t-home", [], 0)).not.toBe(home)
    expect(threadChat(queryClient, "h2", "t-work", [], 0)).toBe(work)
  })
})
