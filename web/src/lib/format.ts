const dateTime = new Intl.DateTimeFormat("en", { dateStyle: "medium", timeStyle: "short" })

const date = new Intl.DateTimeFormat("en", { dateStyle: "medium" })

const number = new Intl.NumberFormat("en", { maximumFractionDigits: 2 })

const usd = new Intl.NumberFormat("en", { style: "currency", currency: "USD" })

const smallUsd = new Intl.NumberFormat("en", { style: "currency", currency: "USD", maximumSignificantDigits: 2 })

export const formatDateTime = (value: string): string => {
  return dateTime.format(new Date(value))
}

export const formatDate = (value: string): string => {
  return date.format(new Date(value))
}

export const formatQuantity = (quantity: number, unit: string): string => {
  return `${number.format(quantity)} ${unit}`
}

export const formatCost = (value: number): string => {
  const rounded = usd.format(value)

  return value > 0 && rounded === "$0.00" ? smallUsd.format(value) : rounded
}

export const daysSince = (value: string, now: Date = new Date()): number => {
  return Math.floor((now.getTime() - new Date(value).getTime()) / 86_400_000)
}
