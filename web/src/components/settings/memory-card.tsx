import { useQueryClient } from "@tanstack/react-query"
import { ChevronDownIcon, PencilIcon, PlusIcon, Trash2Icon } from "lucide-react"
import { type ReactNode, type SubmitEvent, useState } from "react"
import { toast } from "sonner"
import { useListMembers } from "@/api/gen/endpoints/households/households"
import {
  useCreateMemory,
  useDeleteMemory,
  useListMemories,
  useListReviews,
  useResolveReview,
  useRestoreMemory,
  useReviewMemories,
  useUpdateMemory,
} from "@/api/gen/endpoints/memories/memories"
import type { MemoryKind, MemoryOut, ReviewOut, ReviewResultOut } from "@/api/gen/model"
import { Confirm } from "@/components/confirm"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { errorMessage } from "@/lib/errors"
import {
  describeMemory,
  invalidateMemories,
  KIND_LABELS,
  KINDS,
  MEMORY_GROUPS,
  removalLabel,
  SAFETY_KINDS,
} from "@/lib/memory"

export const MemoryCard = ({ hid }: { hid: string }) => {
  const memories = useListMemories(hid, { include_deleted: true })
  const reviews = useListReviews(hid)
  const all = memories.data ?? []
  const active = all.filter((m) => m.deleted_at === null)
  const removed = all.filter((m) => m.deleted_at !== null)

  return (
    <Card>
      <CardHeader>
        <CardTitle>Household profile</CardTitle>
        <CardDescription>
          Allergies, diets and preferences the assistant keeps in mind. It also saves them from your chats.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4">
        {memories.isError && <p className="text-sm text-destructive">{errorMessage(memories.error)}</p>}
        {(reviews.data ?? []).map((review) => (
          <ReviewNotice key={review.id} hid={hid} review={review} memories={all} />
        ))}
        {memories.isSuccess && active.length === 0 && (
          <p className="text-sm text-muted-foreground">Nothing saved yet.</p>
        )}
        {MEMORY_GROUPS.map(({ title, kinds }) => {
          const rows = active.filter((m) => kinds.includes(m.kind))

          return (
            rows.length > 0 && (
              <section key={title} aria-label={title} className="grid gap-1">
                <h3 className="text-sm font-medium">{title}</h3>
                <ul className="divide-y">
                  {rows.map((memory) => (
                    <MemoryRow key={memory.id} hid={hid} memory={memory} />
                  ))}
                </ul>
              </section>
            )
          )
        })}
        <div className="flex flex-wrap gap-2">
          <MemoryDialog
            hid={hid}
            trigger={
              <Button variant="outline">
                <PlusIcon />
                Add
              </Button>
            }
          />
          {active.length > 1 && <TidyUpButton hid={hid} />}
        </div>
        {removed.length > 0 && <RemovedList hid={hid} removed={removed} />}
      </CardContent>
    </Card>
  )
}

const reviewSummary = (result: ReviewResultOut): string => {
  if (result.skipped) return "The profile could not be reviewed right now. Try again later."

  if (result.changes.length === 0 && result.questions.length === 0) return "No duplicates or contradictions found."

  const parts = [...result.changes, ...result.questions.map((q) => `Needs a look: ${q}`)]

  return parts.join("\n")
}

const TidyUpButton = ({ hid }: { hid: string }) => {
  const queryClient = useQueryClient()

  const review = useReviewMemories({
    mutation: {
      onSuccess: async (result) => {
        await invalidateMemories(queryClient, hid)
        toast(reviewSummary(result))
      },
      onError: (error) => toast.error(errorMessage(error)),
    },
  })

  return (
    <Button
      variant="ghost"
      disabled={review.isPending}
      onClick={() => {
        review.mutate({ householdId: hid })
      }}
    >
      {review.isPending ? "Tidying up..." : "Tidy up"}
    </Button>
  )
}

const MemoryRow = ({ hid, memory }: { hid: string; memory: MemoryOut }) => {
  const queryClient = useQueryClient()

  const remove = useDeleteMemory({
    mutation: {
      onSuccess: () => invalidateMemories(queryClient, hid),
      onError: (error) => toast.error(errorMessage(error)),
    },
  })

  const deleteButton = (
    <Button variant="ghost" size="icon" aria-label={`Remove ${describeMemory(memory)}`} disabled={remove.isPending}>
      <Trash2Icon />
    </Button>
  )

  const removeNow = () => {
    remove.mutate({ householdId: hid, memoryId: memory.id })
  }

  return (
    <li className="flex items-center gap-2 py-2">
      <div className="grid min-w-0 flex-1 gap-0.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <Badge variant="secondary">{KIND_LABELS[memory.kind]}</Badge>
          <span className="font-medium">{memory.value}</span>
          <span className="text-sm text-muted-foreground">{memory.person ?? "everyone"}</span>
        </div>
        {(memory.detail !== null || memory.thread_id !== null) && (
          <p className="text-xs text-muted-foreground">
            {memory.detail}
            {memory.detail !== null && memory.thread_id !== null && " · "}
            {memory.thread_id !== null && (
              <a className="underline" href={`/h/${hid}/chat/${memory.thread_id}`}>
                from chat
              </a>
            )}
          </p>
        )}
      </div>
      <MemoryDialog
        hid={hid}
        memory={memory}
        trigger={
          <Button variant="ghost" size="icon" aria-label={`Edit ${describeMemory(memory)}`}>
            <PencilIcon />
          </Button>
        }
      />
      {SAFETY_KINDS.has(memory.kind) ? (
        <Confirm
          trigger={deleteButton}
          title={`Remove ${describeMemory(memory)}?`}
          description="The assistant will stop treating it as a restriction. You can restore it for 30 days."
          action="Remove"
          onConfirm={removeNow}
        />
      ) : (
        <Button
          variant="ghost"
          size="icon"
          aria-label={`Remove ${describeMemory(memory)}`}
          disabled={remove.isPending}
          onClick={removeNow}
        >
          <Trash2Icon />
        </Button>
      )}
    </li>
  )
}

const RemovedList = ({ hid, removed }: { hid: string; removed: MemoryOut[] }) => {
  const queryClient = useQueryClient()

  const restore = useRestoreMemory({
    mutation: {
      onSuccess: () => invalidateMemories(queryClient, hid),
      onError: (error) => toast.error(errorMessage(error)),
    },
  })

  return (
    <Collapsible>
      <CollapsibleTrigger asChild>
        <Button variant="ghost" size="sm" className="justify-self-start">
          Recently removed ({removed.length})
          <ChevronDownIcon />
        </Button>
      </CollapsibleTrigger>
      <CollapsibleContent>
        <ul className="divide-y">
          {removed.map((memory) => (
            <li key={memory.id} className="flex items-center gap-2 py-2 text-sm">
              <span className="min-w-0 flex-1">
                {KIND_LABELS[memory.kind]} · {describeMemory(memory)}
                <span className="text-muted-foreground"> ({removalLabel(memory)})</span>
              </span>
              <Button
                variant="outline"
                size="xs"
                disabled={restore.isPending}
                onClick={() => {
                  restore.mutate({ householdId: hid, memoryId: memory.id })
                }}
              >
                Restore
              </Button>
            </li>
          ))}
        </ul>
      </CollapsibleContent>
    </Collapsible>
  )
}

const ReviewNotice = ({ hid, review, memories }: { hid: string; review: ReviewOut; memories: MemoryOut[] }) => {
  const queryClient = useQueryClient()
  const entries = memories.filter((m) => review.memory_ids.includes(m.id) && m.deleted_at === null)

  const resolve = useResolveReview({
    mutation: {
      onSuccess: () => invalidateMemories(queryClient, hid),
      onError: (error) => toast.error(errorMessage(error)),
    },
  })

  const keep = (ids: string[]) => {
    resolve.mutate({ householdId: hid, reviewId: review.id, data: { keep: ids } })
  }

  return (
    <section aria-label="Needs a look" className="grid gap-2 rounded-md border p-3">
      <p className="text-sm font-medium">Needs a look: {review.question}</p>
      <div className="flex flex-wrap gap-2">
        {entries.map((memory) => (
          <Button
            key={memory.id}
            variant="outline"
            size="sm"
            disabled={resolve.isPending}
            onClick={() => {
              keep([memory.id])
            }}
          >
            Keep only {KIND_LABELS[memory.kind].toLowerCase()} {describeMemory(memory)}
          </Button>
        ))}
        <Button
          variant="ghost"
          size="sm"
          disabled={resolve.isPending}
          onClick={() => {
            keep(entries.map((m) => m.id))
          }}
        >
          Keep all
        </Button>
      </div>
    </section>
  )
}

type MemoryDialogProps = {
  hid: string
  memory?: MemoryOut
  trigger: ReactNode
}

const MemoryDialog = ({ hid, memory, trigger }: MemoryDialogProps) => {
  const [open, setOpen] = useState(false)

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>{trigger}</DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{memory ? "Edit profile entry" : "Add to the profile"}</DialogTitle>
        </DialogHeader>
        {open && (
          <MemoryForm
            hid={hid}
            memory={memory}
            onDone={() => {
              setOpen(false)
            }}
          />
        )}
      </DialogContent>
    </Dialog>
  )
}

const isKind = (value: string): value is MemoryKind => {
  return KINDS.some((kind) => kind === value)
}

const MemoryForm = ({ hid, memory, onDone }: { hid: string; memory?: MemoryOut; onDone: () => void }) => {
  const queryClient = useQueryClient()
  const [kind, setKind] = useState<MemoryKind>(memory?.kind ?? "allergy")
  const [person, setPerson] = useState(memory?.person ?? "")
  const [value, setValue] = useState(memory?.value ?? "")
  const [detail, setDetail] = useState(memory?.detail ?? "")

  const mutation = {
    onSuccess: async () => {
      await invalidateMemories(queryClient, hid)
      onDone()
    },
  }

  const create = useCreateMemory({ mutation })
  const update = useUpdateMemory({ mutation })
  const pending = create.isPending || update.isPending
  const error = create.error ?? update.error

  const submit = (event: SubmitEvent<HTMLFormElement>) => {
    event.preventDefault()

    const data = { kind, person: person.trim() || null, value: value.trim(), detail: detail.trim() || null }

    if (memory) update.mutate({ householdId: hid, memoryId: memory.id, data })
    else create.mutate({ householdId: hid, data })
  }

  return (
    <form className="grid gap-3" onSubmit={submit}>
      <KindSelect kind={kind} onChange={setKind} />
      <PersonInput hid={hid} person={person} onChange={setPerson} />
      <div className="grid gap-1.5">
        <Label htmlFor="memory-value">What</Label>
        <Input
          id="memory-value"
          value={value}
          onChange={(e) => {
            setValue(e.target.value)
          }}
          required
          maxLength={kind === "note" ? 200 : 80}
        />
      </div>
      <div className="grid gap-1.5">
        <Label htmlFor="memory-detail">Detail</Label>
        <Input
          id="memory-detail"
          value={detail}
          onChange={(e) => {
            setDetail(e.target.value)
          }}
          maxLength={200}
        />
      </div>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {errorMessage(error)}
        </p>
      )}
      <DialogFooter>
        <Button type="submit" disabled={pending}>
          {memory ? "Save" : "Add"}
        </Button>
      </DialogFooter>
    </form>
  )
}

const KindSelect = ({ kind, onChange }: { kind: MemoryKind; onChange: (kind: MemoryKind) => void }) => {
  return (
    <div className="grid gap-1.5">
      <Label htmlFor="memory-kind">Kind</Label>
      <select
        id="memory-kind"
        className="h-9 rounded-md border border-input bg-transparent px-3 text-sm"
        value={kind}
        onChange={(e) => {
          if (isKind(e.target.value)) onChange(e.target.value)
        }}
      >
        {KINDS.map((k) => (
          <option key={k} value={k}>
            {KIND_LABELS[k]}
          </option>
        ))}
      </select>
    </div>
  )
}

const PersonInput = ({
  hid,
  person,
  onChange,
}: {
  hid: string
  person: string
  onChange: (person: string) => void
}) => {
  const members = useListMembers(hid)

  return (
    <div className="grid gap-1.5">
      <Label htmlFor="memory-person">Who (empty for everyone)</Label>
      <Input
        id="memory-person"
        list="memory-people"
        value={person}
        onChange={(e) => {
          onChange(e.target.value)
        }}
        maxLength={80}
      />
      <datalist id="memory-people">
        {members.data?.map((m) => (
          <option key={m.user_id} value={m.display_name}>
            {m.display_name}
          </option>
        ))}
      </datalist>
    </div>
  )
}
