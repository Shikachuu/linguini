import type { ThreadCost } from "@/api/gen/model"
import { costDetails } from "@/lib/cost"
import { formatCost } from "@/lib/format"

export const ThreadCostLabel = ({ cost }: { cost: ThreadCost }) => {
  const estimated = cost.billed_requests === 0 && cost.estimated_requests > 0
  const unknown = cost.usd === 0 && cost.unpriced_requests > 0

  return (
    <span className="shrink-0 px-2 text-xs text-muted-foreground tabular-nums" title={costDetails(cost)}>
      {unknown ? "Cost unknown" : formatCost(cost.usd)}
      {estimated && " est."}
      {!unknown && cost.unpriced_requests > 0 && "+"}
    </span>
  )
}
