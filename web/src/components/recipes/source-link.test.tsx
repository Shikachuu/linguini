import { render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, it, vi } from "vite-plus/test"
import { SourceLink } from "@/components/recipes/source-link"

describe("SourceLink", () => {
  it("renders nothing without a source", () => {
    const { container } = render(<SourceLink url={null} title={null} />)
    expect(container.innerHTML).toBe("")
  })

  it("renders nothing for a stored url that does not parse", () => {
    const { container } = render(<SourceLink url="not a url" title="Lecsó" />)
    expect(container.innerHTML).toBe("")
  })

  it("asks before opening the source page in a new tab", async () => {
    const open = vi.spyOn(window, "open").mockReturnValue(null)
    render(<SourceLink url="https://receptek.test/lecso" title={null} />)
    await userEvent.click(screen.getByRole("button", { name: "receptek.test" }))
    expect(open).not.toHaveBeenCalled()
    expect(screen.getByText(/This opens https:\/\/receptek\.test\/lecso/u)).toBeInTheDocument()
    await userEvent.click(screen.getByRole("button", { name: "Open" }))
    expect(open).toHaveBeenCalledWith("https://receptek.test/lecso", "_blank", "noopener,noreferrer")
    open.mockRestore()
  })
})
