import { type AreaState, type Range, type Result, type Status, type Urgency } from './api'
import { usePerson } from './data'
import { useWords } from './i18n'

/** Drawings beside every status, so that nobody has to rely on the colour. */
const ICONS: Record<AreaState, [color: string, path: string]> = {
  notable: ['var(--bad)', 'M10 1.5L18.5 10L10 18.5L1.5 10ZM10 6v5M10 13.700v.1'],
  finding: ['var(--watch)', 'M5 18V2.500M5 3h10.500l-2.500 4 2.500 4H5'],
  watch: ['var(--watch)', 'M10 2.500L18.500 17H1.500ZM10 8v4M10 14.400v.1'],
  fine: ['var(--ok)', 'M10 2a8 8 0 1 0 0 16a8 8 0 1 0 0-16M6.500 10.200l2.500 2.400 4.500-5'],
  // Something was said about it.
  clarified: ['var(--none)', 'M3 3.500h14v10.500H9.500L6 17.500V14H3ZM7 8.700l2.200 2.100 3.800-4.200'],
  // An open circle: something is still missing.
  partial: ['var(--ok)', 'M10 2a8 8 0 0 1 8 8M10 18a8 8 0 0 1-8-8M6.500 10.200l2.500 2.400 4.500-5'],
  nothing_open: ['var(--none)', 'M5 18V2.500M5 3h10.500l-2.500 4 2.500 4H5'],
  outdated: ['var(--none)', 'M10 2a8 8 0 1 0 0 16a8 8 0 1 0 0-16M10 5.500V10l3 2'],
  not_judged: ['var(--none)', 'M10 2a8 8 0 1 0 0 16a8 8 0 1 0 0-16M7.800 8a2.200 2.200 0 1 1 3.300 1.900c-.8.5-1.100.9-1.100 1.600M10 14.200v.1'],
  no_data: ['var(--none)', 'M10 2a8 8 0 1 0 0 16a8 8 0 1 0 0-16M6.500 10h7'],
}
export const areaColor = (state: AreaState) => ICONS[state][0]

export function StateIcon(props: { state: AreaState; size?: number }) {
  const [color, path] = ICONS[props.state]
  const size = props.size ?? 20
  return (
    <svg width={size} height={size} viewBox="0 0 20 20" aria-hidden="true" className="shrink-0">
      <path d={path} fill="none" stroke={color} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

export const URGENCY_STATE: Record<Urgency, AreaState> = {
  act: 'notable', discuss: 'finding', watch: 'watch',
}

type Judged = Pick<Result, 'status' | 'notable' | 'harmless' | 'clarified'>
export const isOff = (status: Status) => ['above', 'below', 'unexpected'].includes(status)
export const statusColor = (one: Judged) =>
  one.status === 'unknown' || one.harmless ? 'var(--none)'
  : !isOff(one.status) ? 'var(--ok)'
  : one.clarified ? 'var(--none)' : one.notable ? 'var(--bad)' : 'var(--watch)'
/** The sign in front of a value. */
export const statusSign = (status: Status) =>
  ({ above: '↑', below: '↓', unexpected: '!', within: '', expected: '', unknown: '' })[status]

export function Dot(props: { one: Judged }) {
  return (
    <span
      aria-hidden="true"
      className="inline-block size-2 shrink-0 rounded-full"
      style={{ background: statusColor(props.one) }}
    />
  )
}

/** Beside everything that only an AI review has checked. `silent`: the name of the button says it. */
export function AiMark(props: { silent?: boolean }) {
  const { t } = useWords()
  return (
    <span
      title={t.review.ai.mark}
      data-sign={props.silent ? t.review.ai.sign : undefined}
      className={`rounded bg-ai-bg px-1 text-[12px] font-semibold text-ai ${props.silent ? 'before:content-[attr(data-sign)]' : ''}`}
    >
      {!props.silent && t.review.ai.sign}
    </span>
  )
}

/** Averages of the blood glucose at home. They have another page and period than blood pressure. */
export const isHomeGlucose = (marker: string | null) => Boolean(marker?.startsWith('glucose_home_'))

/** The trends of averages from home, or nothing for other markers. */
export const homePage = (marker: string) =>
  isHomeGlucose(marker) ? `trends/glucose/${marker.replace('glucose_home_', '')}`
  : ['systolic', 'diastolic', 'pulse'].includes(marker) ? 'trends/pressure' : null
export const markerPage = (marker: string) => `trends/marker/${encodeURIComponent(marker)}`
/** Where the course of a result is shown. */
export const trendPage = (one: Result) => (one.average && homePage(rowKey(one))) || markerPage(rowKey(one))

const decimals = (text: string) => text.match(/^\D*\d+[.,](\d+)/)?.[1]?.length ?? 0

/** The result in its own unit, for everything that corrects it. */
export const asPrinted = (one: Result): Result => (one.original ? { ...one, range: null, ...one.original, original: undefined, same: undefined } : one)

/** Everything that turns a result into text. */
export function useValues() {
  const { t, number, list, date } = useWords()
  const { knowledge } = usePerson()

  function value(one: Result): string {
    if (one.kind === 'number' && one.value !== null) {
      // The digits of the report say nothing about a converted number.
      if (one.average && isHomeGlucose(one.marker_id)) return number(Number(one.value.toPrecision(3)))
      if (one.original) return `${one.sign ? `${one.sign} ` : ''}${number(one.value)}`
      const places = decimals(one.text)
      // 1.234 in German is more than one thousand, not three decimals.
      const exact = Number(one.value.toFixed(places)) === one.value
      return `${one.sign ? `${one.sign} ` : ''}${number(one.value, exact ? places : 0)}`
    }
    if (one.kind === 'titer') return `${one.sign ? `${one.sign} ` : ''}1:${one.titer}`
    return one.word ? knowledge.word(one.word) : one.text
  }
  function range(one: Range | null): string {
    if (!one) return t.values.noRange
    if (one.words.length) return t.values.expect(list(one.words.map((word) => knowledge.word(word))))
    if (one.titer !== null) return t.values.upTo(`1:${one.titer}`)
    const round = (bound: number) => number(Number(bound.toPrecision(6)))
    if (one.low !== null && one.high !== null) return t.values.between(round(one.low), round(one.high))
    if (one.high !== null) return t.values.upTo(round(one.high))
    return one.low !== null ? t.values.from(round(one.low)) : t.values.noRange
  }
  const status = (one: Result) => {
    if (one.status === 'unknown' && one.reason) return t.values.reasons[one.reason]
    const words = t.values.status[one.status]
    if (one.harmless) return t.values.harmless[one.status as 'above' | 'below']
    const all = one.notable && isOff(one.status) ? t.values.clearly(words) : words
    return one.clarified && isOff(one.status) ? t.values.clarified(all) : all
  }
  const withUnit = (one: Result) => [value(one), one.unit, one.fasting_open && `(${t.values.fastingOpen})`, one.ai && `(${t.review.ai.sign})`].filter(Boolean).join(' ')
  /** What was printed, for a value that is shown in another unit. */
  const printed = (one: Result) => (one.original ? withUnit({ ...asPrinted(one), ai: false }) : null)
  const name = (one: Result) => knowledge.marker(one.marker_id, one.name)
  /** The day, or the time that an average is about. */
  const when = (one: Result) =>
    one.average ? t.pressure.span(date(one.average.first), date(one.date))
      : [date(one.date), one.time].filter(Boolean).join(', ')
  return { value, range, status, withUnit, printed, name, when, plain: number }
}

export const rowKey = (one: Result) => one.marker_id ?? `:${one.name.trim().toLowerCase()}`

const RANK: Record<Status, number> = {
  within: 0, expected: 0, unknown: 1, above: 2, below: 2, unexpected: 2,
}
/** The unit of the chart to which a number belongs. */
export const chartUnit = (one: Result) => (one.same ? one.same.unit : one.unit)
/** A line, split where units cannot be converted. The part with the newest value comes first. */
export function byUnit(line: Result[]): Result[][] {
  const newest = line.at(-1)
  if (newest?.kind !== 'number') return [line]
  const parts = new Map<string | null, Result[]>()
  for (const one of [...line].reverse()) {
    const unit = chartUnit(one.kind === 'number' ? one : newest)
    parts.set(unit, [one, ...(parts.get(unit) ?? [])])
  }
  return [...parts.values()]
}

/** Used results by marker, oldest first. Without times, the worst one of a day is last, as on the server. */
export function series(results: Result[]): Map<string, Result[]> {
  const found = new Map<string, Result[]>()
  for (const one of results) {
    if (!one.used) continue
    const key = rowKey(one)
    found.set(key, [...(found.get(key) ?? []), one])
  }
  for (const line of found.values()) {
    const unclear = new Set(line.filter((one) => !one.time).map((one) => one.date))
    const time = (one: Result) => (unclear.has(one.date) ? '' : (one.time ?? ''))
    line.sort(
      (a, b) =>
        a.date.localeCompare(b.date) || time(a).localeCompare(time(b)) || RANK[a.status] - RANK[b.status] ||
        Number(a.notable) - Number(b.notable),
    )
  }
  return found
}
