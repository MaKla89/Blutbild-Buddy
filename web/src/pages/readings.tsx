/** What the pages with home readings share: single readings under the results, averages under the trends. */
import { type ReactNode, useEffect, useRef } from 'react'
import type { GlucoseSummary, Pressure, PressureSummary, WeightSummary } from '../api'
import { useLoad, usePerson } from '../data'
import { useWords } from '../i18n'
import { useSignedIn } from '../session'
import { LinkButton, Message } from '../ui'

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
