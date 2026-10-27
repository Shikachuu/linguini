import { useQueryClient } from "@tanstack/react-query"
import { createFileRoute, Link, useNavigate } from "@tanstack/react-router"
import { ArrowLeftIcon } from "lucide-react"
import { useCreateRecipe } from "@/api/gen/endpoints/recipes/recipes"
import { PageHeader } from "@/components/app-shell"
import { RecipeForm } from "@/components/recipes/recipe-form"
import { Button } from "@/components/ui/button"
import { errorMessage } from "@/lib/errors"
import { invalidateRecipes } from "@/lib/recipes"

const NewRecipe = () => {
  const { hid } = Route.useParams()
  const queryClient = useQueryClient()
  const navigate = useNavigate()

  const create = useCreateRecipe({
    mutation: {
      onSuccess: async (recipe) => {
        await invalidateRecipes(queryClient, hid)
        await navigate({ to: "/h/$hid/recipes/$rid", params: { hid, rid: recipe.id } })
      },
    },
  })

  return (
    <div className="mx-auto max-w-content pb-6">
      <PageHeader
        title="New recipe"
        back={
          <Button asChild variant="ghost" size="icon" aria-label="Back to recipes">
            <Link to="/h/$hid/recipes" params={{ hid }}>
              <ArrowLeftIcon />
            </Link>
          </Button>
        }
      />
      <RecipeForm
        pending={create.isPending}
        error={create.error ? errorMessage(create.error) : undefined}
        onSubmit={(data) => {
          create.mutate({ householdId: hid, data })
        }}
      />
    </div>
  )
}

export const Route = createFileRoute("/_authed/h/$hid/recipes/new")({
  component: NewRecipe,
})
