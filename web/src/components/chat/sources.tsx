import type { SourceUrlUIPart } from "ai"
import { ExternalLinkIcon } from "lucide-react"

const hostOf = (url: string): string => new URL(url).hostname.replace(/^www\./u, "")

export const Sources = ({ sources }: { sources: Array<SourceUrlUIPart> }) => {
  if (sources.length === 0) {
    return null
  }

  return (
    <section aria-label="Sources" className="mt-1 grid gap-1.5 border-t pt-2 text-xs">
      <h3 className="font-medium text-muted-foreground">Sources</h3>
      <ul className="grid gap-1">
        {sources.map((source) => (
          <li key={source.url}>
            <a
              href={source.url}
              target="_blank"
              rel="noopener noreferrer nofollow"
              className="inline-flex max-w-full items-center gap-1.5 text-primary hover:underline"
            >
              <ExternalLinkIcon className="size-3 shrink-0" aria-hidden />
              <span className="truncate">{source.title ?? hostOf(source.url)}</span>
              <span className="shrink-0 text-muted-foreground">{hostOf(source.url)}</span>
            </a>
          </li>
        ))}
      </ul>
    </section>
  )
}
