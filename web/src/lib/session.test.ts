import { afterEach, describe, expect, it, vi } from "vite-plus/test"
import type { ThreadOut } from "@/api/gen/model"
import {
  forgetHousehold,
  forgetRememberedThreads,
  pickThread,
  rememberedThread,
  rememberThread,
  subscribeRememberedThread,
} from "./session"

const thread = (id: string): ThreadOut => ({
  id,
  title: id,
  created_by: "u1",
  created_at: "2026-10-01T00:00:00Z",
  updated_at: "2026-10-01T00:00:00Z",
})

const threads = [thread("t2"), thread("t1")]

describe("pickThread", () => {
  it("picks the remembered thread when it still exists", () => {
    expect(pickThread("t1", threads)).toBe("t1")
  })

  it("falls back to the newest thread when nothing is remembered", () => {
    expect(pickThread(null, threads)).toBe("t2")
  })

  it("falls back to the newest thread when the remembered one was deleted", () => {
    expect(pickThread("deleted", threads)).toBe("t2")
  })

  it("picks nothing when there are no threads", () => {
    expect(pickThread("t1", [])).toBeUndefined()
  })
})

describe("rememberThread", () => {
  afterEach(() => {
    localStorage.clear()
  })

  it("remembers one thread per household", () => {
    rememberThread("h1", "t1")
    expect(rememberedThread("h1")).toBe("t1")
    expect(rememberedThread("h2")).toBeNull()
  })

  it("tells subscribers until they unsubscribe", () => {
    const listener = vi.fn<() => void>()

    const unsubscribe = subscribeRememberedThread(() => {
      listener()
    })

    rememberThread("h1", "t1")
    unsubscribe()
    rememberThread("h1", "t2")
    expect(listener).toHaveBeenCalledOnce()
  })

  it("forgets the remembered threads of every household and nothing else", () => {
    rememberThread("h1", "t1")
    rememberThread("h2", "t2")
    localStorage.setItem("theme", "dark")
    forgetRememberedThreads()
    expect(rememberedThread("h1")).toBeNull()
    expect(rememberedThread("h2")).toBeNull()
    expect(localStorage.getItem("theme")).toBe("dark")
  })

  it("tells subscribers when another tab changes storage", () => {
    const listener = vi.fn<() => void>()

    const unsubscribe = subscribeRememberedThread(() => {
      listener()
    })

    window.dispatchEvent(new StorageEvent("storage"))
    unsubscribe()
    window.dispatchEvent(new StorageEvent("storage"))
    expect(listener).toHaveBeenCalledOnce()
  })

  it("forgets the remembered thread of one household only", () => {
    rememberThread("h1", "t1")
    rememberThread("h2", "t2")
    forgetHousehold("h1")
    expect(rememberedThread("h1")).toBeNull()
    expect(rememberedThread("h2")).toBe("t2")
  })
})
