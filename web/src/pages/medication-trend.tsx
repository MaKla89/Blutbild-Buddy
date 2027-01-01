import { useState } from 'react'
import { Link } from 'react-router'
import type { Medication } from '../api'
import { MedicationChart } from '../chart'
import { usePerson } from '../data'
import { useWords } from '../i18n'
import { isStopped, isTaken, levels, useMedicationWords } from '../medication'
import { Choices, LinkButton } from '../ui'
import { ToReadings } from './readings'
import { today } from './risks'

const YEARS = { year: 1, five: 5, all: 200 }
type Time = keyof typeof YEARS

const before = (years: number) => `${Number(today().slice(0, 4)) - years}${today().slice(4)}`

/** One course for each medication, all with the same time axis, so that they can be compared. */
export function MedicationTrend() {
  const { t } = useWords()
  const { everything, canEdit, to } = usePerson()
  const all = everything.medications
  const m = t.medication
  const first = all.reduce((day, one) => (one.steps[0]!.day < day ? one.steps[0]!.day : day), today())
  // Something that was begun long ago would press everything else into a corner.
  const times = (['year', 'five', 'all'] as const).filter((one) => one === 'all' || first < before(YEARS[one]))
  const [picked, setPicked] = useState<Time>(first < before(YEARS.five) ? 'five' : 'all')
  const time = times.includes(picked) ? picked : 'all'
  const from = [first, before(YEARS[time])].sort().at(-1)!
  if (!all.length)
    return (
      <div className="mt-5">
        <h2 className="text-[17px] font-semibold">{m.title}</h2>
        <p className="mt-1 max-w-[68ch] text-quiet">{canEdit ? m.intro : m.emptyView}</p>
        {canEdit && <LinkButton look="normal" className="mt-3" to={to('results/medication/new')}>{m.add}</LinkButton>}
      </div>
    )
  const shown = all.filter((one) => isTaken(one) || one.steps.at(-1)!.day >= from)
  return (
    <div className="mt-2">
      <ToReadings page="results/medication" name={m.entries} />
      <div className="mt-2">
        {times.length > 1 && <Choices label={t.trends.time} value={time} onPick={setPicked} options={times.map((one) => [one, m.times[one]])} />}
      </div>
      {([true, false] as const).map((taken) => {
        const mine = shown.filter((one) => isTaken(one) === taken)
        return mine.length > 0 && (
          <section key={String(taken)} className="mt-5">
            <h2 className="border-b border-edge pb-1.5 text-[17px] font-semibold">{taken ? m.now : m.earlier}</h2>
            <ul>{mine.map((one) => <Course key={one.id} medication={one} from={from} />)}</ul>
          </section>
        )
      })}
      {shown.length < all.length && <p className="mt-4 text-quiet">{m.before(all.length - shown.length)}</p>}
      <p className="mt-4 max-w-[72ch] text-[13px] text-quiet">{m.used} {m.noCheck}</p>
    </div>
  )
}

function Course(props: { medication: Medication; from: string }) {
  const { t } = useWords()
  const { to } = usePerson()
  const { when, dose, amount } = useMedicationWords()
  const { medication: one, from } = props
  const m = t.medication
  const last = one.steps.at(-1)!
  const { levels: heights, compared } = levels(one.steps)
  const now = isStopped(last) ? m.until(when(last)) : `${dose(last)}, ${m.since(when(last))}`
  return (
    <li className="border-b border-line py-4">
      <div className="flex flex-wrap items-baseline justify-between gap-x-6">
        <h3 className="min-w-0 font-semibold break-words">
          <Link to={to(`results/medication/${one.id}`)} className="inline-block py-1 text-accent">{one.name}</Link>
          {one.substance && <span className="font-normal text-quiet"> ({one.substance})</span>}
        </h3>
        <p className="text-quiet">{now}</p>
      </div>
      <MedicationChart
        label={m.chartLabel(one.name, one.steps.length, when(one.steps[0]!), now)}
        from={from}
        to={today()}
        steps={one.steps.map((step, index) => ({
          id: step.id, day: step.day, level: heights[index]!, known: step.amount !== null,
          text: isStopped(step) ? '' : amount(step), when: step.precision === 'year' ? step.day.slice(0, 4) : null,
        }))}
      />
      {!compared && <p className="mt-1 text-[13px] text-quiet">{m.notCompared}</p>}
      <details className="mt-1">
        <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{m.table(one.steps.length)}</summary>
        <table className="w-full text-left">
          <thead className="text-[13px] text-quiet">
            <tr className="border-b border-edge">
              {[m.columnFrom, m.dose, m.reason].map((name) => <th key={name} scope="col" className="py-1.5 pr-3 font-medium">{name}</th>)}
            </tr>
          </thead>
          <tbody>
            {[...one.steps].reverse().map((step) => (
              <tr key={step.id} className="border-b border-line align-top">
                <td className="py-1.5 pr-3">{when(step)}</td>
                <td className="py-1.5 pr-3">{dose(step)}</td>
                <td className="py-1.5 break-words">{step.reason || '–'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </li>
  )
}
