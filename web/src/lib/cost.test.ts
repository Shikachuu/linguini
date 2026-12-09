import { describe, expect, it } from "vite-plus/test"
import { costDetails } from "@/lib/cost"
import { formatCost } from "@/lib/format"

const COST = {
  usd: 0.0042,
  billed_requests: 3,
  estimated_requests: 0,
  unpriced_requests: 0,
  input_tokens: 12_345,
  cache_read_tokens: 8000,
  output_tokens: 456,
}

describe("formatCost", () => {
  it("keeps two significant digits below half a cent", () => {
    expect(formatCost(0.00042)).toBe("$0.00042")
    expect(formatCost(0.0049)).toBe("$0.0049")
    expect(formatCost(0.00999)).toBe("$0.01")
    expect(formatCost(0.0123)).toBe("$0.01")
    expect(formatCost(1.5)).toBe("$1.50")
    expect(formatCost(0)).toBe("$0.00")
  })
})

describe("costDetails", () => {
  it("names the source and the tokens", () => {
    expect(costDetails(COST)).toBe("Charged by OpenRouter. 12,345 input tokens (8,000 cached), 456 output tokens.")
    expect(costDetails({ ...COST, billed_requests: 0, estimated_requests: 2 })).toMatch(
      /^Estimated from list prices\. /u,
    )
  })

  it("names estimated requests inside a billed total", () => {
    expect(costDetails({ ...COST, estimated_requests: 1 })).toMatch(
      /^Charged by OpenRouter, except 1 model request estimated from list prices\. /u,
    )
  })

  it("says how many requests have no price", () => {
    expect(costDetails({ ...COST, billed_requests: 0, usd: 0, unpriced_requests: 1 })).toBe(
      "12,345 input tokens (8,000 cached), 456 output tokens. 1 model request without a known price is not included.",
    )
    expect(costDetails({ ...COST, unpriced_requests: 2 })).toMatch(
      /2 model requests without a known price are not included\.$/u,
    )
  })
})
