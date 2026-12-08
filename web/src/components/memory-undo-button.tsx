import { useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"
import { useDeleteMemory, useRestoreMemory } from "@/api/gen/endpoints/memories/memories"
import { Button } from "@/components/ui/button"
import { errorMessage } from "@/lib/errors"
import { invalidateMemories } from "@/lib/memory"

type MemoryUndoButtonProps = {
  hid: string
  memoryId: string
  action: "add" | "remove" | "restore"
}

export const MemoryUndoButton = ({ hid, memoryId, action }: MemoryUndoButtonProps) => {
  const queryClient = useQueryClient()

  const remove = useDeleteMemory({
    mutation: {
      onSuccess: () => invalidateMemories(queryClient, hid),
      onError: (error) => toast.error(errorMessage(error)),
    },
  })

  const restore = useRestoreMemory({
    mutation: {
      onSuccess: () => invalidateMemories(queryClient, hid),
      onError: (error) => toast.error(errorMessage(error)),
    },
  })

  const undo = action === "remove" ? restore : remove

  if (undo.isSuccess) return <span className="text-xs text-muted-foreground">Undone</span>

  return (
    <Button
      variant="outline"
      size="xs"
      disabled={undo.isPending}
      onClick={() => {
        undo.mutate({ householdId: hid, memoryId })
      }}
    >
      Undo
    </Button>
  )
}
