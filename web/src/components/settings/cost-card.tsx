import { useGetHousehold, useUpdateHousehold } from "@/api/gen/endpoints/households/households"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Label } from "@/components/ui/label"
import { Switch } from "@/components/ui/switch"
import { errorMessage } from "@/lib/errors"

export const CostCard = ({ hid }: { hid: string }) => {
  const household = useGetHousehold(hid)

  const update = useUpdateHousehold({
    mutation: {
      onSuccess: async () => {
        await household.refetch()
      },
    },
  })

  return (
    <Card>
      <CardHeader>
        <CardTitle>Chat costs</CardTitle>
        <CardDescription>
          Each chat header shows what the chat has cost so far. With OpenRouter it is the amount OpenRouter charged;
          with other model servers it is an estimate from list prices, when one is known.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3">
        <div className="flex items-center gap-3">
          <Switch
            id="track-cost"
            checked={household.data?.track_cost ?? false}
            disabled={!household.data || update.isPending}
            onCheckedChange={(checked) => {
              update.mutate({ householdId: hid, data: { track_cost: checked } })
            }}
          />
          <Label htmlFor="track-cost">Show chat costs</Label>
        </div>
        {update.isError && <p className="text-sm text-destructive">{errorMessage(update.error)}</p>}
      </CardContent>
    </Card>
  )
}
