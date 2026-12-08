import { screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { http, HttpResponse } from "msw"
import { describe, expect, it } from "vite-plus/test"
import type { MemoryOut } from "@/api/gen/model"
import { MemoryCard } from "@/components/settings/memory-card"
import { renderWithClient } from "@/test/render"
import { server } from "@/test/server"

const BASE = "*/api/households/h1/memories"

const ID = {
  m1: "00000000-0000-4000-8000-0000000000a1",
  m2: "00000000-0000-4000-8000-0000000000a2",
  m3: "00000000-0000-4000-8000-0000000000a3",
  m9: "00000000-0000-4000-8000-0000000000a9",
  t1: "00000000-0000-4000-8000-0000000000b1",
  r1: "00000000-0000-4000-8000-0000000000c1",
}

const memory = (overrides: Partial<MemoryOut>): MemoryOut => ({
  id: ID.m1,
  kind: "allergy",
  person: "Lili",
  value: "peanuts",
  detail: null,
  allergen: "peanuts",
  source: "manual",
  thread_id: null,
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-01T10:00:00Z",
  deleted_at: null,
  deleted_reason: null,
  superseded_by: null,
  ...overrides,
})

const serve = (memories: MemoryOut[], reviews: unknown[] = []) => {
  const calls: { method: string; path: string; body: unknown }[] = []

  const record = async (request: Request) => {
    const text = await request.text()
    const body: unknown = text ? JSON.parse(text) : null
    calls.push({ method: request.method, path: new URL(request.url).pathname, body })
  }

  server.use(
    http.get(BASE, () => HttpResponse.json(memories)),
    http.get(`${BASE}/reviews`, () => HttpResponse.json(reviews)),
    http.get("*/api/households/h1/members", () =>
      HttpResponse.json([{ user_id: "u1", display_name: "Anna", joined_at: "2026-12-01T10:00:00Z" }]),
    ),
    http.post(BASE, async ({ request }) => {
      await record(request)

      return HttpResponse.json(memory({ id: ID.m9 }), { status: 201 })
    }),
    http.patch(`${BASE}/:id`, async ({ request }) => {
      await record(request)

      return HttpResponse.json(memory({}))
    }),
    http.delete(`${BASE}/:id`, async ({ request }) => {
      await record(request)

      return new HttpResponse(null, { status: 204 })
    }),
    http.post(`${BASE}/:id/restore`, async ({ request }) => {
      await record(request)

      return HttpResponse.json(memory({}))
    }),
    http.post(`${BASE}/review`, async ({ request }) => {
      await record(request)

      return HttpResponse.json({ changes: ["Merged: Máté - koriander (like)"], questions: [], skipped: false })
    }),
    http.post(`${BASE}/reviews/:id/resolve`, async ({ request }) => {
      await record(request)

      return new HttpResponse(null, { status: 204 })
    }),
  )

  return calls
}

describe("MemoryCard", () => {
  it("groups entries and links chat-made ones to their thread", async () => {
    serve([
      memory({ detail: "severe" }),
      memory({ id: ID.m2, kind: "dislike", person: null, value: "coriander", allergen: null, thread_id: ID.t1 }),
    ])
    renderWithClient(<MemoryCard hid="h1" />)
    const safety = await screen.findByRole("region", { name: "Allergies, intolerances and diets" })
    expect(within(safety).getByText("peanuts")).toBeInTheDocument()
    expect(within(safety).getByText("severe")).toBeInTheDocument()
    const likes = screen.getByRole("region", { name: "Likes and dislikes" })
    expect(within(likes).getByText("everyone")).toBeInTheDocument()
    expect(within(likes).getByRole("link", { name: "from chat" })).toHaveAttribute("href", `/h/h1/chat/${ID.t1}`)
  })

  it("adds an entry with the person left empty for everyone", async () => {
    const calls = serve([])
    renderWithClient(<MemoryCard hid="h1" />)
    expect(await screen.findByText("Nothing saved yet.")).toBeInTheDocument()
    await userEvent.click(screen.getByRole("button", { name: "Add" }))
    await userEvent.selectOptions(screen.getByLabelText("Kind"), "diet")
    await userEvent.type(screen.getByLabelText("What"), " vegetarian ")
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Add" }))
    await screen.findByText("Nothing saved yet.")
    expect(calls).toEqual([
      {
        method: "POST",
        path: "/api/households/h1/memories",
        body: { kind: "diet", person: null, value: "vegetarian", detail: null },
      },
    ])
  })

  it("asks before removing an allergy but not a preference", async () => {
    const calls = serve([
      memory({}),
      memory({ id: ID.m2, kind: "like", person: "Anna", value: "soup", allergen: null }),
    ])

    renderWithClient(<MemoryCard hid="h1" />)
    await userEvent.click(await screen.findByRole("button", { name: "Remove Anna: soup" }))
    expect(calls.map((c) => c.path)).toEqual([`/api/households/h1/memories/${ID.m2}`])
    await userEvent.click(screen.getByRole("button", { name: "Remove Lili: peanuts" }))
    expect(calls).toHaveLength(1)
    await userEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Remove" }))
    expect(calls.map((c) => c.path)).toContain(`/api/households/h1/memories/${ID.m1}`)
  })

  it("restores a recently removed entry and settles a review", async () => {
    const calls = serve(
      [
        memory({ kind: "diet", person: "Anna", value: "vegetarian", allergen: null }),
        memory({ id: ID.m2, kind: "like", person: "Anna", value: "steak", allergen: null }),
        memory({
          id: ID.m3,
          kind: "like",
          value: "soup",
          deleted_at: "2026-12-02T10:00:00Z",
          deleted_reason: "merged",
        }),
      ],
      [
        {
          id: ID.r1,
          question: "Is Anna still vegetarian?",
          memory_ids: [ID.m1, ID.m2],
          created_at: "2026-12-02T10:00:00Z",
        },
      ],
    )

    renderWithClient(<MemoryCard hid="h1" />)
    expect(await screen.findByText("Needs a look: Is Anna still vegetarian?")).toBeInTheDocument()
    await userEvent.click(screen.getByRole("button", { name: "Keep only diet Anna: vegetarian" }))
    await userEvent.click(screen.getByRole("button", { name: "Recently removed (1)" }))
    expect(screen.getByText(/merged into another entry/u)).toBeInTheDocument()
    await userEvent.click(screen.getByRole("button", { name: "Restore" }))
    expect(calls).toEqual([
      { method: "POST", path: `/api/households/h1/memories/reviews/${ID.r1}/resolve`, body: { keep: [ID.m1] } },
      { method: "POST", path: `/api/households/h1/memories/${ID.m3}/restore`, body: null },
    ])
  })

  it("tidies up on request and reports what changed", async () => {
    const calls = serve([
      memory({ kind: "like", person: "Máté", value: "coriander", allergen: null }),
      memory({ id: ID.m2, kind: "like", person: "Máté", value: "koriander", allergen: null }),
    ])

    renderWithClient(<MemoryCard hid="h1" />)
    await userEvent.click(await screen.findByRole("button", { name: "Tidy up" }))
    expect(calls.map((c) => c.path)).toEqual(["/api/households/h1/memories/review"])
  })
})
