/** Words and numbers about medication, for all pages that show it. */
import { type ReactNode, useState } from 'react'
import type { Medication, MedicationStep } from './api'
import { type Change, inChart, type Span } from './chart'
import { usePerson } from './data'
import { useWords } from './i18n'
import { Check } from './pages/model'

export const isStopped = (one: MedicationStep) => one.amount === 0
export const isTaken = (one: Medication) => !isStopped(one.steps.at(-1)!)

export function useMedicationWords() {
  const { t, number, date, month } = useWords()
  const m = t.medication
  const unit = (name: string, amount: number) => {
    const [one, many] = m.units[name] ?? [name, name]
    return amount === 1 ? one : many
  }
  return {
    /** As exactly as it is known. */
    when: (one: MedicationStep) =>
      one.precision === 'day' ? date(one.day) : one.precision === 'month' ? month(one.day) : one.day.slice(0, 4),
    dose: (one: MedicationStep) => {
      if (isStopped(one)) return m.stopped
      const amount = one.amount === null ? m.noDose : `${number(one.amount)} ${unit(one.unit!, one.amount)}`
      return one.frequency ? `${amount}, ${m.frequencies[one.frequency]}` : amount
    },
    /** Without how often, where there is little room. */
    amount: (one: MedicationStep) =>
      isStopped(one) ? m.stopped : one.amount === null ? m.noDose : `${number(one.amount)} ${unit(one.unit!, one.amount)}`,
  }
}

const MASS: Record<string, number> = { g: 1000, mg: 1, 'µg': 0.001 }
const PER_DAY: Record<string, number> = {
  daily: 1, twice: 2, three_times: 3, four_times: 4, alternate: 1 / 2, weekly: 1 / 7, two_weeks: 1 / 14,
  monthly: 12 / 365, quarterly: 4 / 365, half_yearly: 2 / 365,
}

/** How high each step stands in the chart, from 0 to 1. `compared`: whether the heights mean something.
 *  Tablets and milligrams cannot be compared, and neither can "daily" and "when needed". */
export function levels(steps: MedicationStep[]): { levels: number[]; compared: boolean } {
  const dosed = steps.filter((one) => one.amount)
  const kinds = new Set(dosed.map((one) => (one.unit! in MASS ? 'mass' : one.unit)))
  const often = new Set(dosed.map((one) => one.frequency))
  const perDay = often.size > 1
  const compared = kinds.size <= 1 && (!perDay || [...often].every((one) => one !== null && one in PER_DAY))
  const value = (one: MedicationStep) =>
    one.amount! * (MASS[one.unit!] ?? 1) * (perDay ? PER_DAY[one.frequency!]! : 1)
  const most = compared ? Math.max(...dosed.map(value), 0) : 0
  return {
    compared,
    levels: steps.map((one) => (isStopped(one) ? 0 : one.amount === null || !compared ? 1 : value(one) / most)),
  }
}

const KEY = 'bb-medication-marks'

/** If only the month or the year is known: the first day after it. */
function after({ day, precision }: MedicationStep) {
  if (precision === 'day') return null
  const [year, month] = day.split('-').map(Number) as [number, number]
  return new Date(Date.UTC(precision === 'year' ? year + 1 : year, precision === 'year' ? 0 : month, 1)).toISOString().slice(0, 10)
}

/** What began, changed or ended in the time of other charts: marks for the charts, and the list below them.
 *  It shows every medication, because the app does not know which one affects what. */
export function useMedicationDuring(from: string, charts: Span[]): { changes: Change[]; list: ReactNode } {
  const { t } = useWords()
  const { everything } = usePerson()
  const { when, dose, amount } = useMedicationWords()
  const [shown, setShown] = useState(() => {
    try {
      return localStorage.getItem(KEY) !== 'off'
    } catch {
      return true
    }
  })
  const show = (on: boolean) => {
    setShown(on)
    try {
      if (on) localStorage.removeItem(KEY)
      else localStorage.setItem(KEY, 'off')
    } catch {
      // Without storage, the choice holds until the page is left.
    }
  }
  const end = charts.map(([, last]) => last).sort().at(-1)
  let count = 0
  const found = everything.medications
    .flatMap((one) => one.steps.map((step, index) => ({ one, step, before: one.steps[index - 1], until: after(step) })))
    // A month or a year may reach into the time of the chart.
    .filter(({ step, until }) => (until ? until > from : step.day >= from))
    .sort((a, b) => a.step.day.localeCompare(b.step.day))
    .map((item) => {
      const { one, step, before, until } = item
      const changed = before && !isStopped(before) && !isStopped(step)
      const drawn = charts.some((chart) => inChart({ from: step.day, until }, chart))
      const short = changed && amount(before) !== amount(step) ? `${amount(before)} → ${amount(step)}`
        : changed ? dose(step) : isStopped(step) ? t.medication.stoppedThen : amount(step)
      return { ...item, changed, number: drawn ? (count += 1) : null, text: `${one.name} ${short}` }
    })
  const changes = found.flatMap(({ number, step, until, text }) => (number === null ? [] : [{ number, from: step.day, until, text }]))
  return {
    changes: shown ? changes : [],
    list: found.length > 0 && (
      <div className="mt-1">
        {changes.length > 0 && <Check label={t.medication.inChart} checked={shown} onChange={show} />}
        {/* On a phone, the chart has only room for the numbers. */}
        <details open={found.length <= 5}>
          <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{t.medication.during(found.length)}</summary>
          <ul>
            {found.map(({ one, step, before, changed, number }) => (
              <li key={step.id} className="flex gap-2.5 border-b border-line py-1.5">
                {shown && changes.length > 0 && (
                  <span className="mt-0.5 h-5 min-w-5 shrink-0 text-center text-[12px] leading-[18px] font-semibold">
                    {number !== null && <span className="block rounded-full border border-quiet px-1">{number}</span>}
                  </span>
                )}
                <span className="min-w-0 break-words">
                  <span className="text-quiet">{when(step)}:</span> <span className="font-medium">{one.name}</span>,{' '}
                  {changed ? `${dose(before!)} → ${dose(step)}` : isStopped(step) ? t.medication.stoppedThen : dose(step)}
                  {step.reason && <span className="text-quiet"> ({step.reason})</span>}
                  {shown && end && step.day > end && <span className="block text-[13px] text-quiet">{t.medication.afterChart}</span>}
                </span>
              </li>
            ))}
          </ul>
        </details>
      </div>
    ),
  }
}
