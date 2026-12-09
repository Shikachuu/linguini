import type { ThreadCost } from "@/api/gen/model"

const tokens = new Intl.NumberFormat("en")

const requests = (count: number): string => `${count} model ${count === 1 ? "request" : "requests"}`

const costSource = (cost: ThreadCost): string => {
  if (cost.billed_requests > 0 && cost.estimated_requests > 0) {
    return `Charged by OpenRouter, except ${requests(cost.estimated_requests)} estimated from list prices. `
  }

  if (cost.billed_requests > 0) return "Charged by OpenRouter. "

  if (cost.estimated_requests > 0) return "Estimated from list prices. "

  return ""
}

export const costDetails = (cost: ThreadCost): string => {
  const usage = `${tokens.format(cost.input_tokens)} input tokens (${tokens.format(cost.cache_read_tokens)} cached), ${tokens.format(cost.output_tokens)} output tokens.`

  const unpriced =
    cost.unpriced_requests > 0
      ? ` ${requests(cost.unpriced_requests)} without a known price ${cost.unpriced_requests === 1 ? "is" : "are"} not included.`
      : ""

  return `${costSource(cost)}${usage}${unpriced}`
}
