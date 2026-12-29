import { useState } from 'react'
import type { PressureSummary } from '../api'
import { PressureChart } from '../chart'
import { usePerson } from '../data'
import { useWords } from '../i18n'
import { Choices, LinkButton, Section } from '../ui'
import { Dot, useValues } from '../values'
import { MarkerTexts } from './marker-texts'
import { pair, usePressure, usePressureNow } from './readings'
import { PersonalRangeForm } from './result-form'

/** Averages, course and texts. The single readings are under the results. */
export function PressureTrend() {
  const { t, problem } = useWords()
  const { canEdit, knowledge, to } = usePerson()
  const { data, error, reload } = usePressure()
  if (!data) return <p className="mt-6 text-quiet">{error ? problem(error) : t.common.loading}</p>
  if (data.count === 0)
    return (
      <div className="mt-5">
        <h2 className="text-[17px] font-semibold">{t.pressure.name}</h2>
        <p className="mt-1 max-w-[68ch] text-quiet">{canEdit ? t.pressure.empty : t.pressure.emptyView}</p>
        {canEdit && <LinkButton to={to('results/pressure')}>{t.pressure.import}</LinkButton>}
      </div>
    )
  const known = (['systolic', 'diastolic', 'pulse'] as const).filter((id) =>
    knowledge.markers.has(id) && (id !== 'pulse' || data.periods.some((one) => one.average.pulse !== null)))
  return (
    <div className="mt-5">
      <Figures data={data} />
      <LinkButton to={to('results/pressure')}>{t.trends.readings}</LinkButton>
      <MarkerTexts markers={known} empty={t.pressure.meaningEmpty} />
      <Targets onSaved={reload} />
    </div>
  )
}

function Figures(props: { data: PressureSummary }) {
  const { t, date } = useWords()
  const values = useValues()
  const { data } = props
  const names = (Object.keys(data.charts) as (keyof PressureSummary['charts'])[])
  const [time, setTime] = useState(names.at(-1)!)
  const chart = data.charts[time] ?? data.charts[names.at(-1)!]!
  const [upper, lower] = [data.limits.systolic?.high ?? null, data.limits.diastolic?.high ?? null]
  const { main, judged, pulse } = usePressureNow(data)
  return (
    <>
      <div className="flex flex-wrap items-end gap-x-12 gap-y-4">
        <div>
          <h2 className="font-medium">{t.pressure.name}</h2>
          <p className="flex items-baseline gap-2">
            <span className="text-[44px] leading-tight font-medium tracking-[-0.04em]">{pair(main.average)}</span>
            <span className="text-quiet">mmHg</span>
          </p>
          <p className="text-[13px] text-quiet">{t.pressure.averageIn(t.pressure.periods[main.name](main.days))}</p>
        </div>
        {main.average.pulse !== null && (
          <div>
            <h2 className="font-medium">{t.pressure.pulse}</h2>
            <p className="flex items-baseline gap-2">
              <span className="text-[44px] leading-tight font-medium tracking-[-0.04em]">{main.average.pulse}</span>
              <span className="text-quiet">/min</span>
            </p>
            <p className="text-[13px] text-quiet">
              {pulse ? values.status(pulse) : ' '}
            </p>
          </div>
        )}
        {judged.length > 0 && (
          <ul className="pb-0.5">
            {judged.map((one) => (
              <li key={one.id} className="flex items-center gap-1.5">
                <Dot one={one} />
                {values.name(one)}: {values.status(one)}
              </li>
            ))}
          </ul>
        )}
      </div>

      <Section title={t.pressure.overTime}>
        <div tabIndex={0} role="region" aria-label={t.pressure.overTime} className="relative overflow-x-auto outline-offset-2 focus-visible:outline-2 focus-visible:outline-accent">
          <table className="w-full min-w-[640px] text-left tabular-nums">
            <thead className="text-[13px] text-quiet">
              <tr className="border-b border-edge">
                {t.pressure.columns.map((one) => <th key={one} scope="col" className="py-1.5 pr-4 font-medium">{one}</th>)}
              </tr>
            </thead>
            <tbody>
              {data.periods.map((one) => (
                <tr key={one.name} className="border-b border-line align-top">
                  <th scope="row" className="py-2 pr-4 font-medium">
                    {t.pressure.periods[one.name](one.days)}
                    <span className="block text-[13px] font-normal text-quiet">{t.pressure.count(one.readings, one.days)}</span>
                  </th>
                  <td className="py-2 pr-4">
                    <span className="font-semibold">{pair(one.average)}</span>
                    {!one.enough && <span className="block text-[13px] text-quiet">{t.pressure.fewDays}</span>}
                    {one.before && <span className="block text-[13px] text-quiet">{t.pressure.before(pair(one.before))}</span>}
                  </td>
                  <td className="py-2 pr-4">{pair(one.morning)}</td>
                  <td className="py-2 pr-4">{pair(one.evening)}</td>
                  <td className="py-2 pr-4">{one.average.pulse ?? '–'}</td>
                  <td className="py-2">{upper === null && lower === null ? '–' : t.pressure.percent(one.high)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="mt-2.5 max-w-[80ch] text-[13px] text-quiet">
          {upper !== null && lower !== null ? t.pressure.limit(`${upper}/${lower}`, data.limits.systolic?.source === 'personal' || data.limits.diastolic?.source === 'personal') : t.pressure.noLimit}
          {data.blocks.all > 1 && upper !== null && ` ${t.pressure.long(data.blocks.high, data.blocks.all)}`}
          {data.irregular > 0 && ` ${t.pressure.irregular(data.irregular)}`}
        </p>
      </Section>

      <Section title={t.pressure.chart}>
        {names.length > 1 && (
          <Choices
            label={t.trends.time}
            value={time}
            onPick={setTime}
            options={names.map((one) => [one, t.pressure.periods[one](0)])}
          />
        )}
        <PressureChart key={time} chart={chart} upper={upper} lower={lower} />
        <p className="mt-2 text-[13px] text-quiet">
          {t.pressure.steps[chart.step]}
          {chart.points.some((one) => one.diastolic_range[1] >= one.systolic_range[0]) && ` ${t.pressure.overlap}`}
        </p>
        <details className="mt-1">
          <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{t.trends.table(chart.points.length)}</summary>
          <table className="w-full text-left tabular-nums">
            <thead className="text-[13px] text-quiet">
              <tr className="border-b border-edge">
                {[t.pressure.from[chart.step], t.pressure.average, t.pressure.pulse, t.pressure.readings].map((one) => (
                  <th key={one} scope="col" className="py-1.5 pr-3 font-medium">{one}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {[...chart.points].reverse().map((one) => (
                <tr key={one.day} className="border-b border-line">
                  <td className="py-1.5 pr-3">{date(one.day)}</td>
                  <td className="py-1.5 pr-3">{pair(one)}</td>
                  <td className="py-1.5 pr-3">{one.pulse ?? '–'}</td>
                  <td className="py-1.5">{one.readings}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      </Section>

    </>
  )
}

function Targets(props: { onSaved: () => Promise<unknown> }) {
  const { t } = useWords()
  const { everything, knowledge, reload } = usePerson()
  return (
    <Section title={t.imports.targets}>
      {['systolic', 'diastolic'].map((id) => {
        const personal = everything.ranges.find((one) => one.marker_id === id) ?? null
        return knowledge.markers.has(id) && (
          <PersonalRangeForm
            key={`${id}${JSON.stringify(personal)}`}
            marker={id}
            unit="mmHg"
            title={knowledge.marker(id)}
            personal={personal}
            onSaved={async () => { await Promise.all([reload(), props.onSaved()]) }}
          />
        )
      })}
    </Section>
  )
}
