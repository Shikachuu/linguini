import { render, screen } from "@testing-library/react"
import { describe, expect, it } from "vite-plus/test"
import { ThreadCostLabel } from "@/components/chat/thread-cost"

const COST = {
  usd: 0.0042,
  billed_requests: 2,
  estimated_requests: 0,
  unpriced_requests: 0,
  input_tokens: 100,
  cache_read_tokens: 0,
  output_tokens: 10,
}

describe("ThreadCostLabel", () => {
  it("shows the billed cost", () => {
    render(<ThreadCostLabel cost={COST} />)
    expect(screen.getByText("$0.0042")).toHaveAttribute("title", expect.stringMatching(/^Charged by OpenRouter\./u))
  })

  it("does not mark a billed total that includes an estimated request", () => {
    render(<ThreadCostLabel cost={{ ...COST, estimated_requests: 1 }} />)
    expect(screen.getByText("$0.0042")).toBeInTheDocument()
  })

  it("marks estimates and requests without a price", () => {
    render(<ThreadCostLabel cost={{ ...COST, billed_requests: 0, estimated_requests: 2, unpriced_requests: 1 }} />)
    expect(screen.getByText("$0.0042 est.+")).toBeInTheDocument()
  })

  it("says the cost is unknown when nothing was priced", () => {
    render(<ThreadCostLabel cost={{ ...COST, billed_requests: 0, usd: 0, unpriced_requests: 2 }} />)
    expect(screen.getByText("Cost unknown")).toBeInTheDocument()
  })
})
