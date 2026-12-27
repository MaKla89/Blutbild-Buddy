import { createContext, type ReactNode, useContext, useEffect, useMemo } from 'react'
import { Refusal } from './api'
import { de } from './texts.de'
import { en, type Texts } from './texts.en'

export type Language = 'de' | 'en'

export function browserLanguage(): Language {
  const known = navigator.languages.map((one) => one.slice(0, 2).toLowerCase())
  return known.find((one): one is Language => one === 'de' || one === 'en') ?? 'en'
}

/** Why a background task or a report failed, in words. */
export const reason = (t: Texts, code: string) =>
  t.failures[code as keyof Texts['failures']] ?? t.errors[code as keyof Texts['errors']] ??
  t.errors.failed

type Words = {
  t: Texts
  language: Language
  date: (iso: string) => string
  /** Short, for tables and charts. */
  day: (iso: string) => string
  month: (iso: string) => string
  dateTime: (iso: string) => string
  number: (value: number, decimals?: number) => string
  list: (items: string[]) => string
  problem: (error: unknown) => string
}

const Context = createContext<Words | null>(null)

export function useWords(): Words {
  const words = useContext(Context)
  if (!words) throw new Error('outside of LanguageProvider')
  return words
}

export function LanguageProvider(props: { language: Language; children: ReactNode }) {
  const { language } = props
  useEffect(() => {
    document.documentElement.lang = language
  }, [language])
  return <InLanguage language={language}>{props.children}</InLanguage>
}

/** A part of a page in another language than the rest. */
export function InLanguage(props: { language: Language; children: ReactNode }) {
  const { language } = props
  const words = useMemo<Words>(() => {
    const t = language === 'de' ? de : en
    const locale = language === 'de' ? 'de-DE' : 'en-GB'
    const day = new Intl.DateTimeFormat(locale, { dateStyle: 'long' })
    const short = new Intl.DateTimeFormat(locale, { day: '2-digit', month: '2-digit', year: 'numeric' })
    const month = new Intl.DateTimeFormat(locale, { month: 'short', year: 'numeric' })
    const list = new Intl.ListFormat(locale, { type: 'conjunction' })
    // A day without a time belongs to this place, not to London.
    const read = (iso: string) => new Date(iso.length === 10 ? `${iso}T00:00` : iso)
    const moment = new Intl.DateTimeFormat(locale, { dateStyle: 'medium', timeStyle: 'short' })
    return {
      t,
      language,
      date: (iso) => day.format(read(iso)),
      day: (iso) => short.format(read(iso)),
      month: (iso) => month.format(read(iso)),
      number: (value, decimals = 0) =>
        value.toLocaleString(locale, {
          useGrouping: false, maximumFractionDigits: 6, minimumFractionDigits: Math.min(decimals, 6),
        }),
      list: (items) => list.format(items),
      dateTime: (iso) => moment.format(new Date(iso)),
      problem: (error) => {
        if (!(error instanceof Refusal)) return t.errors.failed
        if (error.code === 'too_many_attempts' && error.details.seconds)
          return t.waitSeconds(error.details.seconds)
        if (error.code === 'model_list' && error.details.reason)
          return `${t.errors.model_list} ${reason(t, error.details.reason)}`
        return t.errors[error.code as keyof Texts['errors']] ?? t.errors.failed
      },
    }
  }, [language])
  return <Context value={words}>{props.children}</Context>
}
