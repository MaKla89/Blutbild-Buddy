/** Words and numbers about medication, for all pages that show it. */
import type { Medication, MedicationStep } from './api'
import { usePerson } from './data'
import { useWords } from './i18n'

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

/** What began, changed or ended since this day, below the chart of something else. */
export function MedicationDuring(props: { from: string }) {
  const { t } = useWords()
  const { everything } = usePerson()
  const { when, dose } = useMedicationWords()
  const found = everything.medications
    .flatMap((one) => one.steps.map((step, index) => ({ one, step, before: one.steps[index - 1] })))
    // A month or a year may reach into the time of the chart.
    .filter(({ step }) => step.day >= props.from.slice(0, { day: 10, month: 7, year: 4 }[step.precision]))
    .sort((a, b) => b.step.day.localeCompare(a.step.day))
  if (!found.length) return null
  return (
    <details className="mt-1">
      <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{t.medication.during(found.length)}</summary>
      <ul>
        {found.map(({ one, step, before }) => (
          <li key={step.id} className="border-b border-line py-1.5 break-words">
            <span className="text-quiet">{when(step)}:</span> <span className="font-medium">{one.name}</span>,{' '}
            {before && !isStopped(before) && !isStopped(step) ? `${dose(before)} → ${dose(step)}` : isStopped(step) ? t.medication.stoppedThen : dose(step)}
            {step.reason && <span className="text-quiet"> ({step.reason})</span>}
          </li>
        ))}
      </ul>
    </details>
  )
}
