import { useState } from 'react'
import { Link } from 'react-router'
import type { GlucoseCourse, GlucoseSummary } from '../api'
import { GlucoseChart, LabMark } from '../chart'
import { usePerson } from '../data'
import { useWords } from '../i18n'
import { Choices, LinkButton, Section } from '../ui'
import { AiMark, Dot, markerPage, useValues } from '../values'
import { MarkerTexts } from './marker-texts'
import { useGlucose } from './readings'
import { PersonalRangeForm } from './result-form'
import { Hba1cAndGlucose, UnitChoice } from './unit-choice'

/** Averages, course and texts for every context. The single readings are under the results. */
export function GlucoseTrend(props: { context?: string }) {
  const { t, problem } = useWords()
  const { canEdit, everything, reload: reloadAll, to } = usePerson()
  const { data, error, reload } = useGlucose()
  if (!data) return <p className="mt-6 text-quiet">{error ? problem(error) : t.common.loading}</p>
  // The context that was asked for, or else the one with the most readings.
  const course = data.courses.find((one) => one.context === props.context)
    ?? [...data.courses].sort((a, b) => b.count - a.count)[0]
  if (!course)
    return (
      <div className="mt-5">
        <h2 className="text-[17px] font-semibold">{t.glucose.name}</h2>
        <p className="mt-1 max-w-[68ch] text-quiet">{canEdit ? t.glucose.empty : t.glucose.emptyView}</p>
        {canEdit && <LinkButton to={to('results/glucose')}>{t.trends.readings}</LinkButton>}
      </div>
    )
  const marker = course.marker_id
  const hba1c = everything.results.find((one) => one.id === data.hba1c?.result_id)
  const personal = everything.ranges.find((one) => one.marker_id === marker) ?? null
  return (
    <div className="mt-5">
      <h2 className="text-[17px] font-semibold">{t.glucose.averages}</h2>
      <p className="mt-1 mb-2 max-w-[72ch] text-[13px] text-quiet">{t.glucose.averageText}</p>
      <div className="mb-3"><UnitChoice marker={marker} /></div>
      <Averages data={data} chosen={course} />
      <Course key={course.context} course={course} />
      <LinkButton to={to('results/glucose')}>{t.trends.readings}</LinkButton>
      {hba1c && <Hba1cAndGlucose from="glucose" result={hba1c} found={data.hba1c} />}
      <MarkerTexts key={marker} markers={[marker]} empty={t.glucose.meaningEmpty} />
      <Section title={t.imports.targets}>
        <PersonalRangeForm
          key={`${marker}${JSON.stringify(personal)}`}
          marker={marker}
          unit={course.unit}
          title={t.glucose.contexts[course.context]}
          personal={personal}
          onSaved={async () => { await Promise.all([reloadAll(), reload()]) }}
        />
      </Section>
    </div>
  )
}

/** Every context with its average. Choosing one shows its course below. */
function Averages(props: { data: GlucoseSummary; chosen: GlucoseCourse }) {
  const { t, date, number } = useWords()
  const { everything, to } = usePerson()
  const values = useValues()
  return (
    <ul className="border-t border-line">
      {props.data.courses.map((course) => {
        const one = props.data.averages.find((item) => item.marker_id === course.marker_id)
        const result = one && everything.results.find((item) => item.id === one.id)
        const chosen = course === props.chosen
        return (
          <li key={course.context}>
            <Link
              to={to(`trends/glucose/${course.context}`)}
              replace
              preventScrollReset
              aria-current={chosen ? 'true' : undefined}
              className={`flex min-h-12 flex-wrap items-center justify-between gap-x-5 border-b border-line px-3 py-1.5 hover:bg-surface ${chosen ? 'bg-surface' : ''}`}
            >
              <span className="min-w-0 flex-[1_1_200px]">
                <span className={chosen ? 'font-semibold' : ''}>{t.glucose.contexts[course.context]}</span>
                <span className="block text-[13px] text-quiet">
                  {one ? `${date(one.first)} – ${date(one.date)} · ${t.glucose.readings(one.readings, one.days)}` : t.glucose.noAverage}
                </span>
              </span>
              {one && (
                <span className="sm:text-right">
                  <span className="tabular-nums"><strong className="font-semibold">{number(one.value)}</strong> {one.unit}</span>
                  {result && <span className="flex items-center gap-1.5 text-[13px] text-quiet"><Dot one={result} />{values.status(result)}</span>}
                </span>
              )}
            </Link>
          </li>
        )
      })}
    </ul>
  )
}

function Course(props: { course: GlucoseCourse }) {
  const { t, date, number } = useWords()
  const { everything, to } = usePerson()
  const values = useValues()
  const { course } = props
  const names = Object.keys(course.charts) as (keyof GlucoseCourse['charts'])[]
  const [picked, setTime] = useState(names.at(-1)!)
  const time = course.charts[picked] ? picked : names.at(-1)!
  const chart = course.charts[time]!
  const { low, high } = course.limits
  const marker = course.context === 'fasting' ? 'glucose_fasting' : 'glucose'
  const saved = (id: string) => everything.results.find((one) => one.id === id)
  const has = (id: string) => everything.results.some((one) => one.marker_id === id && one.used)
  const open = everything.results.some((one) => one.fasting_open && one.used)
  const show = (value: number) => number(Number(value.toPrecision(3)))
  const beyond = chart.points.some((one) => (low !== null && one.least < low) || (high !== null && one.most > high))
  return (
    <Section title={t.glucose.chart(t.glucose.contexts[course.context])}>
      {names.length > 1 && (
        <Choices
          label={t.trends.time}
          value={time}
          onPick={setTime}
          options={names.map((one) => [one, t.pressure.periods[one](0)])}
        />
      )}
      <GlucoseChart key={time} course={course} chart={chart} />
      <p className="mt-2 text-[13px] text-quiet">{t.glucose.steps[chart.step]} {beyond && t.glucose.beyond}</p>
      {chart.lab.length > 0 && <p className="mt-1 text-[13px] text-quiet"><LabMark /> {t.glucose.lab.legend[marker]}</p>}
      {open && <p className="mt-1 text-[13px] text-quiet">{t.glucose.lab.fastingOpen} <LinkButton to={to('results/check')}>{t.glucose.lab.toCheck}</LinkButton></p>}
      {has(marker) && <LinkButton to={to(markerPage(marker))}>{t.glucose.lab.all[marker]}</LinkButton>}
      <details className="mt-1">
        <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{t.trends.table(chart.points.length)}</summary>
        <table className="w-full text-left tabular-nums">
          <thead className="text-[13px] text-quiet">
            <tr className="border-b border-edge">
              {[t.pressure.from[chart.step], `${t.pressure.average} (${course.unit})`, t.glucose.lowest, t.glucose.highest, t.pressure.readings].map((one) => (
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
        {chart.lab.length > 0 && (
          <table className="mt-5 w-full text-left tabular-nums">
            <caption className="pb-1.5 text-left font-medium">{t.glucose.lab.table}</caption>
            <thead className="text-[13px] text-quiet">
              <tr className="border-b border-edge">
                {[t.values.date, `${t.values.value} (${course.unit})`, t.trends.status].map((one) => (
                  <th key={one} scope="col" className="py-1.5 pr-3 font-medium">{one}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {[...chart.lab].reverse().map((one) => {
                const result = saved(one.id)
                return (
                  <tr key={one.id} className="border-b border-line">
                    <td className="py-1.5 pr-3">{[date(one.day), one.time].filter(Boolean).join(', ')}</td>
                    <td className="py-1.5 pr-3">{number(Number(one.value.toPrecision(3)))} {result?.ai && <AiMark />}</td>
                    <td className="py-1.5">{result && <span className="inline-flex items-center gap-1.5"><Dot one={result} />{values.status(result)}</span>}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        )}
      </details>
    </Section>
  )
}
