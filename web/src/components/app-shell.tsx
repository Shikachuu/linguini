import { Link, useMatchRoute, useNavigate } from "@tanstack/react-router"
import { cn } from "cn"
import {
  BookOpenIcon,
  ChevronsUpDownIcon,
  MessageSquareIcon,
  PackageIcon,
  PlusIcon,
  SettingsIcon,
  UserIcon,
} from "lucide-react"
import { useSyncExternalStore } from "react"
import type { ReactNode } from "react"
import { useMe } from "@/api/gen/endpoints/auth/auth"
import { useListThreads } from "@/api/gen/endpoints/chat/chat"
import { LogoMark } from "@/components/logo"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { APP_NAME } from "@/lib/brand"
import { pickThread, rememberedThread, subscribeRememberedThread } from "@/lib/session"

const NAV = [
  { to: "/h/$hid/chat", label: "Chat", icon: MessageSquareIcon },
  { to: "/h/$hid/recipes", label: "Recipes", icon: BookOpenIcon },
  { to: "/h/$hid/inventory", label: "Pantry", icon: PackageIcon },
  { to: "/h/$hid/settings", label: "Settings", icon: SettingsIcon },
] as const

const SIDEBAR_LINK = "flex items-center gap-2 rounded-md px-3 py-2 text-sm hover:bg-accent"

const SIDEBAR_LINK_ACTIVE = { className: "bg-accent font-medium" }

const useNavLinks = (hid: string) => {
  const threads = useListThreads(hid)
  const matchRoute = useMatchRoute()
  const last = useSyncExternalStore(subscribeRememberedThread, () => rememberedThread(hid))
  const tid = threads.data ? pickThread(last, threads.data) : undefined

  return NAV.map(({ to, label, icon }) => ({
    to,
    label,
    icon,
    active: matchRoute({ to, params: { hid }, fuzzy: true }) !== false,
    link:
      to === "/h/$hid/chat" && tid !== undefined
        ? ({ to: "/h/$hid/chat/$tid", params: { hid, tid } } as const)
        : ({ to, params: { hid } } as const),
  }))
}

const HouseholdSwitcher = ({ hid }: { hid: string }) => {
  const { data: me } = useMe()
  const navigate = useNavigate()
  const current = me?.households.find((h) => h.id === hid)

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" className="min-w-0 justify-between gap-2 font-semibold">
          <span className="truncate">{current?.name ?? "Household"}</span>
          <ChevronsUpDownIcon className="size-4 shrink-0 opacity-60" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start">
        {me?.households.map((h) => (
          <DropdownMenuItem key={h.id} onSelect={() => void navigate({ to: "/h/$hid/chat", params: { hid: h.id } })}>
            {h.name}
          </DropdownMenuItem>
        ))}
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={() => void navigate({ to: "/welcome" })}>
          <PlusIcon /> New household
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

export const AppShell = ({ hid, children }: { hid: string; children: ReactNode }) => {
  const nav = useNavLinks(hid)

  return (
    <div className="flex h-dvh flex-col md:flex-row">
      <aside className="hidden w-56 shrink-0 flex-col gap-1 border-r p-3 md:flex">
        <div className="flex min-w-0 items-center gap-1 pl-2">
          <LogoMark aria-label={APP_NAME} />
          <HouseholdSwitcher hid={hid} />
        </div>
        <nav className="mt-2 flex flex-col gap-1">
          {nav.map(({ to, link, active, label, icon: Icon }) => (
            <Link
              key={to}
              {...link}
              aria-current={active ? "page" : undefined}
              className={cn(SIDEBAR_LINK, active && SIDEBAR_LINK_ACTIVE.className)}
            >
              <Icon className="size-4" /> {label}
            </Link>
          ))}
        </nav>
        <Link to="/account" className={cn(SIDEBAR_LINK, "mt-auto")} activeProps={SIDEBAR_LINK_ACTIVE}>
          <UserIcon className="size-4" /> Account
        </Link>
      </aside>
      <header className="flex h-12 shrink-0 items-center justify-between border-b px-2 md:hidden">
        <div className="flex min-w-0 items-center gap-1 pl-1">
          <LogoMark aria-label={APP_NAME} />
          <HouseholdSwitcher hid={hid} />
        </div>
        <Button asChild variant="ghost" size="icon" aria-label="Account">
          <Link to="/account">
            <UserIcon />
          </Link>
        </Button>
      </header>
      <main className="min-h-0 min-w-0 flex-1 overflow-y-auto">{children}</main>
      <nav className="grid h-14 shrink-0 grid-cols-4 border-t bg-background md:hidden">
        {nav.map(({ to, link, active, label, icon: Icon }) => (
          <Link
            key={to}
            {...link}
            aria-current={active ? "page" : undefined}
            className={cn(
              "flex flex-col items-center justify-center gap-0.5 text-xs",
              active ? "font-medium text-foreground" : "text-muted-foreground",
            )}
          >
            <Icon className="size-5" />
            {label}
          </Link>
        ))}
      </nav>
    </div>
  )
}

type PageHeaderProps = {
  title: ReactNode
  actions?: ReactNode
  back?: ReactNode
}

export const PageHeader = ({ title, actions, back }: PageHeaderProps) => {
  return (
    <div className="flex items-center justify-between gap-2 px-4 pt-4 pb-2">
      <div className="flex min-w-0 items-center gap-1">
        {back !== undefined && <div className="-ml-2 shrink-0">{back}</div>}
        <h1 className="truncate text-xl font-semibold">{title}</h1>
      </div>
      {actions !== undefined && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </div>
  )
}
