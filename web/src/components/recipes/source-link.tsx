import { Confirm } from "@/components/confirm"
import { Button } from "@/components/ui/button"

export const SourceLink = ({ url, title }: { url: string | null; title: string | null }) => {
  const host = url !== null && URL.canParse(url) ? new URL(url).hostname : null

  if (url === null || host === undefined || host === null) {
    return null
  }

  return (
    <p className="text-sm text-muted-foreground">
      Adapted from{" "}
      <Confirm
        trigger={
          <Button variant="link" className="h-auto p-0">
            {title ?? host}
          </Button>
        }
        title="Open the source page?"
        description={`This opens ${url} in a new tab, outside Linguini.`}
        action="Open"
        onConfirm={() => {
          window.open(url, "_blank", "noopener,noreferrer")
        }}
      />
    </p>
  )
}
