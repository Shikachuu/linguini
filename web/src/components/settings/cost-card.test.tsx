import { screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { http, HttpResponse } from "msw"
import { describe, expect, it } from "vite-plus/test"
import { CostCard } from "@/components/settings/cost-card"
import { renderWithClient } from "@/test/render"
import { server } from "@/test/server"

const HID = "00000000-0000-4000-8000-0000000000a1"

const URL = `*/api/households/${HID}`

describe("CostCard", () => {
  it("turns cost tracking on for the household", async () => {
    let household = { id: HID, name: "Home", created_at: "2026-10-01T10:00:00Z", track_cost: false }
    let sent: unknown
    server.use(
      http.get(URL, () => HttpResponse.json(household)),
      http.patch(URL, async ({ request }) => {
        sent = await request.json()
        household = { ...household, track_cost: true }

        return HttpResponse.json(household)
      }),
    )
    renderWithClient(<CostCard hid={HID} />)
    const toggle = await screen.findByRole("switch", { name: "Show chat costs" })
    await waitFor(() => {
      expect(toggle).toBeEnabled()
    })
    expect(toggle).toHaveAttribute("aria-checked", "false")
    await userEvent.click(toggle)
    await waitFor(() => {
      expect(toggle).toHaveAttribute("aria-checked", "true")
    })
    expect(sent).toEqual({ track_cost: true })
  })
})
