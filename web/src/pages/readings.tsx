/** What the pages with home readings share: single readings under the results, averages under the trends. */
import { type ReactNode, useEffect, useRef, useState } from 'react'
import type { GlucoseSummary, Pressure, PressureSummary, ValuePoint, WeightSummary } from '../api'
import { useLoad, usePerson } from '../data'
import { useWords } from '../i18n'
import { useSignedIn } from '../session'
import { Choices, LinkButton, Message } from '../ui'

function useReadings<T>(page: 'readings' | 'glucose' | 'weight', count: number, more = '') {
  const { base, everything, update } = usePerson()
  const { data, error, reload } = useLoad<T>(`${base}/${page}`)
  // Somebody else imported something, or the personal target is another one.
  const stamp = `${count} ${more} ${everything.ranges.map((one) => one.marker_id + one.printed).join()}`
  const seen = useRef(stamp)
  useEffect(() => {
    if (seen.current === stamp) return
    seen.current = stamp
    void reload()
  }, [stamp, reload])
  const changed = (work: () => Promise<unknown>) => update(async () => { await work(); await reload() })
  return { data, error, reload, changed }
}
export const usePressure = () => useReadings<PressureSummary>('readings', usePerson().everything.readings)
export const useWeight = () => {
  const { me } = useSignedIn()
  return useReadings<WeightSummary>('weight', usePerson().everything.weight_readings, me.units.weight)
}
/** Laboratory values stand beside the readings, so a corrected one has to appear there as well. */
export const useGlucose = () => {
  const { everything } = usePerson()
  const { me } = useSignedIn()
  const lab = everything.results.filter((one) => ['glucose', 'glucose_fasting', 'hba1c'].includes(one.marker_id ?? ''))
  return useReadings<GlucoseSummary>(
    'glucose', everything.glucose_readings,
    lab.map((one) => [one.id, one.date, one.time, one.sign, one.value, one.unit, one.used].join()).join(' ') + JSON.stringify(me.units),
  )
}

export const pair = (one: Pressure | null) => (one ? `${one.systolic}/${one.diastolic}` : '–')

/** The average that counts now, and how the rules judge it. */
export function usePressureNow(data: PressureSummary) {
  const { everything } = usePerson()
  const newest = (id: string) => everything.results.filter((one) => one.average && one.marker_id === id).at(-1)
  return {
    main: data.periods.find((one) => one.name === 'month') ?? data.periods[0]!,
    judged: [newest('systolic'), newest('diastolic')].filter((one) => one !== undefined),
    pulse: newest('pulse'),
  }
}

export function TrendLine(props: { page: string; children: ReactNode }) {
  const { t } = useWords()
  const { to } = usePerson()
  return (
    <div className="mt-3 flex flex-wrap items-center justify-between gap-x-6 rounded-lg bg-surface px-4 py-1.5">
      <p className="flex min-w-0 flex-[1_1_260px] flex-wrap items-center gap-x-4 gap-y-0.5 py-1.5">{props.children}</p>
      <LinkButton to={to(props.page)}>{t.trends.open}</LinkButton>
    </div>
  )
}

/** The way from a trend to its single readings, at the same place on every page.
 *  `first`: there are none yet. */
export function ToReadings(props: { page: string; first?: boolean; name?: string }) {
  const { t } = useWords()
  const { to } = usePerson()
  return (
    <LinkButton look={props.first ? 'normal' : 'link'} className={props.first ? 'mt-3' : ''} to={to(props.page)}>
      {props.name ?? (props.first ? t.trends.start : t.trends.readings)}
    </LinkButton>
  )
}

/** Says that something was saved, with the way to its trend. */
export function Saved(props: { text: string | null; page: string }) {
  const { t } = useWords()
  const { to } = usePerson()
  return (
    <div className="flex flex-wrap items-center gap-x-4">
      <Message good text={props.text} />
      {props.text && <LinkButton to={to(props.page)}>{t.trends.open}</LinkButton>}
    </div>
  )
}

/** One large number with its unit, and what it is. */
export function Figure(props: { name: string; value: ReactNode; unit: string; text: ReactNode }) {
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

type Time = 'quarter' | 'year' | 'all'

/** The chart for the chosen time, and the buttons for it. The longest one comes first. */
export function useTime<Chart>(charts: Partial<Record<Time, Chart>>) {
  const { t } = useWords()
  const names = Object.keys(charts) as Time[]
  const [picked, setPicked] = useState(names.at(-1)!)
  const time = charts[picked] ? picked : names.at(-1)!
  return {
    time, chart: charts[time],
    choice: names.length > 1 && (
      <Choices label={t.trends.time} value={time} onPick={setPicked} options={names.map((one) => [one, t.pressure.periods[one](0)])} />
    ),
  }
}

/** The points of a chart, the newest first. */
export function PointTable(props: { count: number; heads: string[]; rows: { day: string; cells: ReactNode[] }[]; children?: ReactNode }) {
  const { t, date } = useWords()
  return (
    <details className="mt-1">
      <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{t.trends.table(props.count)}</summary>
      <table className="w-full text-left tabular-nums">
        <thead className="text-[13px] text-quiet">
          <tr className="border-b border-edge">
            {props.heads.map((one) => <th key={one} scope="col" className="py-1.5 pr-3 font-medium">{one}</th>)}
          </tr>
        </thead>
        <tbody>
          {[...props.rows].reverse().map((one) => (
            <tr key={one.day} className="border-b border-line">
              <td className="py-1.5 pr-3">{date(one.day)}</td>
              {one.cells.map((cell, index) => <td key={index} className="py-1.5 pr-3">{cell}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
      {props.children}
    </details>
  )
}

/** The same for readings with one value. */
export function ValueTable(props: {
  chart: { step: 'day' | 'week' | 'month'; points: ValuePoint[] }; unit: string; show: (value: number) => string; children?: ReactNode
}) {
  const { t } = useWords()
  const { chart: { step, points }, show } = props
  return (
    <PointTable
      count={points.length}
      heads={[t.pressure.from[step], `${t.pressure.average} (${props.unit})`, t.glucose.lowest, t.glucose.highest, t.pressure.readings]}
      rows={points.map((one) => ({ day: one.day, cells: [show(one.average), show(one.least), show(one.most), one.readings] }))}
    >
      {props.children}
    </PointTable>
  )
}
