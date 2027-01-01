import type { PressureSummary } from '../api'
import { PressureChart } from '../chart'
import { usePerson } from '../data'
import { useWords } from '../i18n'
import { useMedicationDuring } from '../medication'
import { Section } from '../ui'
import { Dot, useValues } from '../values'
import { MarkerTexts } from './marker-texts'
import { Figure, pair, PointTable, ToReadings, usePressure, usePressureNow, useTime } from './readings'
import { PersonalRangeForm } from './result-form'

/** Averages, course and texts. The single readings are under the results. */
export function PressureTrend() {
  const { t, problem } = useWords()
  const { canEdit, knowledge } = usePerson()
  const { data, error, reload } = usePressure()
  if (!data) return <p className="mt-6 text-quiet">{error ? problem(error) : t.common.loading}</p>
  if (data.count === 0)
    return (
      <div className="mt-5">
        <h2 className="text-[17px] font-semibold">{t.pressure.name}</h2>
        <p className="mt-1 max-w-[68ch] text-quiet">{canEdit ? t.pressure.empty : t.pressure.emptyView}</p>
        {canEdit && <ToReadings page="results/pressure" first />}
      </div>
    )
  const known = (['systolic', 'diastolic', 'pulse'] as const).filter((id) =>
    knowledge.markers.has(id) && (id !== 'pulse' || data.periods.some((one) => one.average.pulse !== null)))
  return (
    <div className="mt-2">
      <ToReadings page="results/pressure" />
      <Figures data={data} />
      <MarkerTexts markers={known} empty={t.pressure.meaningEmpty} />
      <Targets onSaved={reload} />
    </div>
  )
}

function Figures(props: { data: PressureSummary }) {
  const { t } = useWords()
  const values = useValues()
  const { data } = props
  const { time, chart: found, choice } = useTime(data.charts)
  const chart = found!
  const [first, last] = [chart.points[0]!.day, chart.points.at(-1)!.day]
  const medication = useMedicationDuring(first, [[first, last]])
  const [upper, lower] = [data.limits.systolic?.high ?? null, data.limits.diastolic?.high ?? null]
  const { main, judged, pulse } = usePressureNow(data)
  return (
    <>
      <div className="mt-2 flex flex-wrap items-end gap-x-12 gap-y-4">
        <Figure name={t.pressure.name} value={pair(main.average)} unit="mmHg" text={t.pressure.averageIn(t.pressure.periods[main.name](main.days))} />
        {main.average.pulse !== null && (
          <Figure name={t.pressure.pulse} value={main.average.pulse} unit="/min" text={pulse ? values.status(pulse) : '\u00a0'} />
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

      <div className="grid items-start gap-x-12 min-[96rem]:grid-cols-2 *:min-w-0">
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
        {choice}
        <PressureChart key={time} chart={chart} upper={upper} lower={lower} changes={medication.changes} />
        <p className="mt-2 text-[13px] text-quiet">
          {t.pressure.steps[chart.step]}
          {chart.points.some((one) => one.diastolic_range[1] >= one.systolic_range[0]) && ` ${t.pressure.overlap}`}
        </p>
        <PointTable
          count={chart.points.length}
          heads={[t.pressure.from[chart.step], t.pressure.average, t.pressure.pulse, t.pressure.readings]}
          rows={chart.points.map((one) => ({ day: one.day, cells: [pair(one), one.pulse ?? '–', one.readings] }))}
        />
        {medication.list}
      </Section>
      </div>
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
