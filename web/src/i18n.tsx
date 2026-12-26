import { createContext, type ReactNode, useContext, useEffect, useMemo } from 'react'
import { Refusal } from './api'
import { de } from './texts.de'
import { en, type Texts } from './texts.en'

export type Language = 'de' | 'en'

export function browserLanguage(): Language {
  const known = navigator.languages.map((one) => one.slice(0, 2).toLowerCase())
  return known.find((one): one is Language => one === 'de' || one === 'en') ?? 'en'
}

type Words = {
  t: Texts
  language: Language
  date: (iso: string) => string
  dateTime: (iso: string) => string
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
  const words = useMemo<Words>(() => {
    const t = language === 'de' ? de : en
    const locale = language === 'de' ? 'de-DE' : 'en-GB'
    const day = new Intl.DateTimeFormat(locale, { dateStyle: 'long' })
    const moment = new Intl.DateTimeFormat(locale, { dateStyle: 'medium', timeStyle: 'short' })
    return {
      t,
      language,
      date: (iso) => day.format(new Date(iso)),
      dateTime: (iso) => moment.format(new Date(iso)),
      problem: (error) => {
        if (!(error instanceof Refusal)) return t.errors.failed
        if (error.code === 'too_many_attempts' && error.details.seconds)
          return t.waitSeconds(error.details.seconds)
        return t.errors[error.code as keyof Texts['errors']] ?? t.errors.failed
      },
    }
  }, [language])
  return <Context value={words}>{props.children}</Context>
}
