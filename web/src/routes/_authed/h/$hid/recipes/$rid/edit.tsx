import { useQueryClient } from "@tanstack/react-query"
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router"
import { ArrowLeftIcon } from "lucide-react"
import { useGetRecipe, useReplaceRecipe } from "@/api/gen/endpoints/recipes/recipes"
import { PageHeader } from "@/components/app-shell"
import { RecipeForm } from "@/components/recipes/recipe-form"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { errorMessage } from "@/lib/errors"
import { invalidateRecipes } from "@/lib/recipes"

const EditRecipe = () => {
  const { hid, rid } = Route.useParams()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const recipe = useGetRecipe(hid, rid)

  const replace = useReplaceRecipe({
    mutation: {
      onSuccess: async () => {
        await invalidateRecipes(queryClient, hid, rid)
        await navigate({ to: "/h/$hid/recipes/$rid", params: { hid, rid } })
      },
    },
  })

  return (
    <div className="mx-auto max-w-content pb-6">
      <PageHeader
        title="Edit recipe"
        back={
          <Button asChild variant="ghost" size="icon" aria-label="Back to recipe">
            <Link to="/h/$hid/recipes/$rid" params={{ hid, rid }}>
              <ArrowLeftIcon />
            </Link>
          </Button>
        }
      />
      {recipe.isPending && <Skeleton className="mx-4 h-40" />}
      {recipe.isError && <p className="px-4 text-sm text-destructive">{errorMessage(recipe.error)}</p>}
      {recipe.data && (
        <RecipeForm
          recipe={recipe.data}
          pending={replace.isPending}
          error={replace.error ? errorMessage(replace.error) : undefined}
          onSubmit={(data) => {
            replace.mutate({ householdId: hid, recipeId: rid, data })
          }}
        />
      )}
    </div>
  )
}

export const Route = createFileRoute("/_authed/h/$hid/recipes/$rid/edit")({
  component: EditRecipe,
})
