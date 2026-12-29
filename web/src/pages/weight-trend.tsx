import { useState } from 'react'
import type { WeightSummary } from '../api'
import { WeightChart } from '../chart'
import { usePerson } from '../data'
import { useWords } from '../i18n'
import { Choices, LinkButton, Section } from '../ui'
import { useWeight } from './readings'
import { UnitChoice } from './unit-choice'

/** Newest weight, BMI and course. The single readings are under the results. */
export function WeightTrend() {
  const { t, problem, date, number } = useWords()
  const { canEdit, to } = usePerson()
  const { data, error } = useWeight()
  if (!data) return <p className="mt-6 text-quiet">{error ? problem(error) : t.common.loading}</p>
  const { newest, bmi } = data
  if (!newest)
    return (
      <div className="mt-5">
        <h2 className="text-[17px] font-semibold">{t.weight.name}</h2>
        <p className="mt-1 max-w-[68ch] text-quiet">{canEdit ? t.weight.empty : t.weight.emptyView}</p>
        {data.fallback_kg !== null && <p className="mt-2 max-w-[68ch]">{t.weight.profileFallback(number(data.fallback_kg))}</p>}
        {canEdit && <LinkButton to={to('results/weight')}>{t.trends.readings}</LinkButton>}
      </div>
    )
  return (
    <div className="mt-5">
      <div className="flex flex-wrap items-end gap-x-12 gap-y-4">
        <Figure name={t.weight.name} value={number(newest.value)} unit={newest.unit} text={date(newest.day)} />
        {bmi && (
          <Figure
            name={t.weight.bmi} value={number(bmi.value)} unit="kg/m²"
            text={bmi.category ? t.weight.categories[bmi.category] : t.weight.noCategory}
          />
        )}
        <UnitChoice marker="weight" />
      </div>
      <Course data={data} />
      <LinkButton to={to('results/weight')}>{t.trends.readings}</LinkButton>
    </div>
  )
}

function Figure(props: { name: string; value: string; unit: string; text: string }) {
  return (
    <div>
      <h2 className="font-medium">{props.name}</h2>
      <p className="flex items-baseline gap-2">
        <span className="text-[44px] leading-tight font-medium tracking-[-0.04em]">{props.value}</span>
        <span className="text-quiet">{props.unit}</span>
      </p>
      <p className="text-[13px] text-quiet">{props.text}</p>
    </div>
  )
}

function Course(props: { data: WeightSummary }) {
  const { t, date, number } = useWords()
  const { data } = props
  const names = Object.keys(data.charts) as (keyof WeightSummary['charts'])[]
  const [picked, setTime] = useState(names.at(-1)!)
  const time = data.charts[picked] ? picked : names.at(-1)
  if (!time) return null
  const chart = data.charts[time]!
  const show = (value: number) => number(Number(value.toPrecision(4)))
  return (
    <Section title={t.weight.chart}>
      {names.length > 1 && (
        <Choices
          label={t.trends.time}
          value={time}
          onPick={setTime}
          options={names.map((one) => [one, t.pressure.periods[one](0)])}
        />
      )}
      <WeightChart key={time} chart={chart} unit={data.unit} />
      <p className="mt-2 max-w-[72ch] text-[13px] text-quiet">{t.weight.steps[chart.step]}</p>
      <details className="mt-1">
        <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{t.trends.table(chart.points.length)}</summary>
        <table className="w-full text-left tabular-nums">
          <thead className="text-[13px] text-quiet">
            <tr className="border-b border-edge">
              {[t.pressure.from[chart.step], `${t.pressure.average} (${data.unit})`, t.glucose.lowest, t.glucose.highest, t.pressure.readings].map((one) => (
                <th key={one} scope="col" className="py-1.5 pr-3 font-medium">{one}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {[...chart.points].reverse().map((one) => (
              <tr key={one.day} className="border-b border-line">
                <td className="py-1.5 pr-3">{date(one.day)}</td>
                <td className="py-1.5 pr-3">{show(one.average)}</td>
                <td className="py-1.5 pr-3">{show(one.least)}</td>
                <td className="py-1.5 pr-3">{show(one.most)}</td>
                <td className="py-1.5">{one.readings}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </Section>
  )
}
