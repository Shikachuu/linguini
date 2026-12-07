import type { QueryClient } from "@tanstack/react-query"
import { getListMemoriesQueryKey, getListReviewsQueryKey } from "@/api/gen/endpoints/memories/memories"
import { getListRecipesQueryKey } from "@/api/gen/endpoints/recipes/recipes"
import type { MemoryKind, MemoryOut, MemoryRemoval } from "@/api/gen/model"

export const KIND_LABELS: Record<MemoryKind, string> = {
  allergy: "Allergy",
  intolerance: "Intolerance",
  diet: "Diet",
  like: "Likes",
  dislike: "Dislikes",
  equipment: "Equipment",
  note: "Note",
}

export const KINDS: MemoryKind[] = ["allergy", "intolerance", "diet", "like", "dislike", "equipment", "note"]

export const SAFETY_KINDS: ReadonlySet<MemoryKind> = new Set(["allergy", "intolerance", "diet"])

export const MEMORY_GROUPS: { title: string; kinds: MemoryKind[] }[] = [
  { title: "Allergies, intolerances and diets", kinds: ["allergy", "intolerance", "diet"] },
  { title: "Likes and dislikes", kinds: ["like", "dislike"] },
  { title: "Kitchen and habits", kinds: ["equipment", "note"] },
]

const REMOVAL_LABELS: Record<MemoryRemoval, string> = {
  user: "removed",
  merged: "merged into another entry",
  superseded: "replaced by a newer entry",
}

export const removalLabel = (memory: MemoryOut): string => {
  return memory.deleted_reason ? REMOVAL_LABELS[memory.deleted_reason] : "removed"
}

export const describeMemory = (memory: MemoryOut): string => {
  return `${memory.person ?? "everyone"}: ${memory.value}`
}

export const invalidateMemories = async (queryClient: QueryClient, hid: string): Promise<void> => {
  await Promise.all([
    queryClient.invalidateQueries({ queryKey: getListMemoriesQueryKey(hid) }),
    queryClient.invalidateQueries({ queryKey: getListReviewsQueryKey(hid) }),
    queryClient.invalidateQueries({ queryKey: getListRecipesQueryKey(hid) }),
  ])
}
