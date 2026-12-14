import type { QueryClient } from "@tanstack/react-query"
import { getMeQueryKey, getMeQueryOptions } from "@/api/gen/endpoints/auth/auth"
import type { HouseholdRef, MeOut, ThreadOut } from "@/api/gen/model"
import { forgetAllThreadChats, forgetHouseholdChats } from "@/lib/thread-chat"

const LAST_HOUSEHOLD = "linguini:last-household"

export type Provider = "google" | "apple"

export const loadMe = (queryClient: QueryClient): Promise<MeOut> => {
  return queryClient.query({ ...getMeQueryOptions(), staleTime: "static" })
}

export const rememberHousehold = (id: string): void => {
  localStorage.setItem(LAST_HOUSEHOLD, id)
}

export const pickHousehold = (households: Array<HouseholdRef>): string | undefined => {
  const last = localStorage.getItem(LAST_HOUSEHOLD)

  return households.find((h) => h.id === last)?.id ?? households[0]?.id
}

const LAST_THREAD = "linguini:last-thread:"

const lastThreadKey = (householdId: string) => `${LAST_THREAD}${householdId}`

const threadListeners = new Set<() => void>()

export const subscribeRememberedThread = (listener: () => void) => {
  threadListeners.add(listener)
  window.addEventListener("storage", listener)

  return () => {
    threadListeners.delete(listener)
    window.removeEventListener("storage", listener)
  }
}

export const rememberThread = (householdId: string, threadId: string): void => {
  localStorage.setItem(lastThreadKey(householdId), threadId)

  for (const listener of threadListeners) {
    listener()
  }
}

export const forgetRememberedThreads = (): void => {
  const keys = Object.keys(localStorage).filter((key) => key.startsWith(LAST_THREAD))

  for (const key of keys) {
    localStorage.removeItem(key)
  }

  for (const listener of threadListeners) {
    listener()
  }
}

export const forgetHousehold = (householdId: string): void => {
  forgetHouseholdChats(householdId)
  localStorage.removeItem(lastThreadKey(householdId))

  for (const listener of threadListeners) {
    listener()
  }
}

export const rememberedThread = (householdId: string): string | null => {
  return localStorage.getItem(lastThreadKey(householdId))
}

export const pickThread = (last: string | null, threads: Array<ThreadOut>): string | undefined => {
  return threads.find((t) => t.id === last)?.id ?? threads[0]?.id
}

export const loginHref = (provider: Provider, params: { return_to?: string; invite?: string } = {}): string => {
  const query = new URLSearchParams()

  if (params.return_to !== undefined) {
    query.set("return_to", params.return_to)
  }

  if (params.invite !== undefined) {
    query.set("invite", params.invite)
  }

  const suffix = query.size > 0 ? `?${query}` : ""

  return `/api/auth/${provider}/start${suffix}`
}

export const clearSession = (queryClient: QueryClient): void => {
  forgetAllThreadChats()
  forgetRememberedThreads()
  queryClient.clear()
}

export const refreshMe = (queryClient: QueryClient): Promise<void> => {
  return queryClient.invalidateQueries({ queryKey: getMeQueryKey(), refetchType: "all" })
}
