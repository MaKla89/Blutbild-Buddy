import { type KeyboardEvent, type PointerEvent, useEffect, useRef, useState } from 'react'
import type { GlucoseCourse, PressureChart as Points, Result, WeightCourseChart } from './api'
import { useWords } from './i18n'
import { chartUnit, statusColor, useValues } from './values'

/** One point per result, in the chosen unit or in the one of the newest result. */
function points(line: Result[]) {
  const unit = line.length ? chartUnit(line.at(-1)!) : null
  const all = line.flatMap((one) => {
    if (one.kind !== 'number' || one.value === null || chartUnit(one) !== unit) return []
    return [{ one, value: one.same?.value ?? one.value, time: Date.parse(`${one.date}T${one.time ?? '00:00'}Z`) }]
  })
  // Laboratories often print one result in two units. That is one point.
  return all.filter(({ one, value, time }) => !one.same || !all.some((other) =>
    !other.one.same && other.time === time && other.one.sign === one.sign &&
    Math.abs(other.value - value) <= Math.abs(value) * 0.03))
}

export const canDraw = (line: Result[]) =>
  line.at(-1)?.kind === 'number' && points(line).length > 0

function useWidth() {
  const box = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(480)
  useEffect(() => {
    const watch = new ResizeObserver(([entry]) => {
      const now = Math.round(entry!.contentRect.width)
      if (now) setWidth(now)
    })
    watch.observe(box.current!)
    return () => watch.disconnect()
  }, [])
  return { box, width }
}

/** First and last day of the chart of each unit. */
export const drawnDays = (parts: Result[][]): Span[] =>
  parts.filter(canDraw).map((part) => {
    const all = points(part)
    return [all[0]!.one.date, all.at(-1)!.one.date]
  })

/** A change of medication, to be marked in the chart of something else. `until`: if only the month or the
 *  year is known, the first day after it. */
export interface Change { number: number; from: string; until: string | null; text: string }
export type Span = [first: string, last: string]

/** Before its first and after its last point, and with only one day, a chart has no place for a change. */
export const inChart = (one: Pick<Change, 'from' | 'until'>, [first, last]: Span) =>
  first !== last && one.from <= last && (one.until ? one.until > first : one.from >= first)

/** A row of numbers above a chart, and a line or a band through it for each change. The same numbers stand
 *  in the list below the chart, so screen readers do not need these. */
function changeMarks(changes: Change[] | undefined, [start, end]: [number, number], x: (time: number) => number, width: number) {
  const span = [start, end].map((one) => new Date(one).toISOString().slice(0, 10)) as Span
  const place = (day: string) => x(Math.min(Math.max(Date.parse(day), start), end))
  const found = (changes ?? []).filter((one) => inChart(one, span))
    .map((one) => ({ ...one, left: place(one.from), right: one.until ? place(one.until) : null }))
  if (!found.length) return { row: null, height: 0, lines: () => null }

  // Numbers that would stand on top of each other share one mark.
  const groups: { all: typeof found; name: string; center: number; half: number }[] = []
  for (const one of found) {
    const last = groups.at(-1)
    const joined = last && one.left - 9 < last.center + last.half + 2
    const all = joined ? [...last.all, one] : [one]
    const name = all.length > 1 ? `${all[0]!.number}–${one.number}` : String(one.number)
    if (joined) groups.pop()
    groups.push({ all, name, center: (all[0]!.left + one.left) / 2, half: Math.max(9, name.length * 3.6 + 5) })
  }
  const height = 24
  return {
    height,
    row: (
      <svg width="100%" height={height} aria-hidden="true" data-changes="" className="block">
        {groups.map(({ all, name, center, half }, index) => {
          const next = groups[index + 1]
          const room = (next ? next.center - next.half : width) - center - half - 12
          const { text } = all[0]!
          return (
            <g key={name}>
              <rect x={center - half} y="1" width={half * 2} height="18" rx="9" fill="var(--bg)" stroke="var(--f2)" />
              <text x={center} y="14.5" textAnchor="middle" fontSize="12" fontWeight="600" fill="var(--fg)">{name}</text>
              {all.length === 1 && text.length * 7 < room && (
                <text x={center + half + 5} y="14.5" fontSize="13" fill="var(--f2)">{text}</text>
              )}
            </g>
          )
        })}
      </svg>
    ),
    lines: (bottom: number) => (
      <g>
        {found.map((one) => one.right === null
          ? <line key={one.number} x1={one.left} x2={one.left} y1="0" y2={bottom} stroke="var(--f2)" strokeDasharray="2 3" />
          : (
            // Pale, with an edge at the top, so that nobody takes it for the range of a value.
            <g key={one.number} fill="var(--f2)">
              <rect x={one.left} y="0" width={Math.max(one.right - one.left, 2)} height={bottom} fillOpacity="0.05" />
              <rect x={one.left} y="0" width={Math.max(one.right - one.left, 2)} height="2" fillOpacity="0.6" />
            </g>
          ))}
      </g>
    ),
  }
}

export function TrendChart(props: { line: Result[]; name: string; height?: number; changes?: Change[] }) {
  const { t, month, date, number } = useWords()
  const values = useValues()
  const { box, width } = useWidth()
  const [picked, setPicked] = useState<number | null>(null)

  const all = points(props.line)
  const newest = props.line.at(-1)!
  const height = props.height ?? 200
  const [top, bottom, left, right] = [30, height - 36, 28, width - 108]
  const unit = chartUnit(newest)
  // If the newest value was converted, an older one has the range in the unit of the chart.
  const printed = newest.same && !newest.original ? props.line.findLast((one) => !one.same)?.range : newest.range
  const range = printed?.unit === unit ? printed : null
  const [low, high] = [range?.low ?? null, range?.high ?? null]
  const wanted = [...all.map((one) => one.value), low, high].filter((one) => one !== null)
  const [least, most] = [Math.min(...wanted), Math.max(...wanted)]
  const extra = (most - least) * 0.12 || Math.abs(most) * 0.2 || 1
  const y = (value: number) =>
    bottom - ((value - least + extra) / (most - least + 2 * extra)) * (bottom - top)
  const [start, end] = [all[0]!.time, all.at(-1)!.time]
  const x = (time: number) =>
    start === end ? (left + right) / 2 : left + ((time - start) / (end - start)) * (right - left)
  const marks = changeMarks(props.changes, [start, end], x, width)

  // Dates from right to left, as long as there is room.
  const dated = new Set<number>()
  let edge = Infinity
  for (let index = all.length - 1; index >= 0; index -= 1) {
    const place = x(all[index]!.time)
    if (edge - place < 66) continue
    dated.add(index)
    edge = place
  }
  const few = all.length <= 6 && dated.size === all.length
  const show = (value: number) => number(Number(value.toPrecision(4)))
  const active = picked === null ? null : all[picked]

  function pick(clientX: number) {
    const place = clientX - box.current!.getBoundingClientRect().left
    const distance = (index: number) => Math.abs(x(all[index]!.time) - place)
    setPicked(all.reduce((best, _one, index) => (distance(index) < distance(best) ? index : best), 0))
  }
  const step = (by: number) =>
    setPicked((now) => Math.min(all.length - 1, Math.max(0, (now ?? all.length - 1) + by)))

  return (
    <div ref={box} className="relative">
      {marks.row}
      <svg
        width="100%"
        height={height}
        role="img"
        tabIndex={0}
        aria-label={t.chart.label(
          props.name, all.length, date(all[0]!.one.date), date(all.at(-1)!.one.date),
          [show(all.at(-1)!.value), unit].filter(Boolean).join(' '),
        )}
        className="block rounded-md outline-offset-4 focus-visible:outline-2 focus-visible:outline-accent"
        onPointerMove={(event) => pick(event.clientX)}
        onPointerDown={(event) => pick(event.clientX)}
        onPointerLeave={() => setPicked(null)}
        onBlur={() => setPicked(null)}
        onKeyDown={(event) => {
          if (event.key === 'ArrowLeft') step(-1)
          else if (event.key === 'ArrowRight') step(1)
          else if (event.key === 'Escape') setPicked(null)
          else return
          event.preventDefault()
        }}
      >
        {range && (
          <rect
            x="0"
            y={high === null ? 12 : y(high)}
            width={width}
            height={(low === null ? height - 28 : y(low)) - (high === null ? 12 : y(high))}
            fill="var(--sf)"
          />
        )}
        {marks.lines(height - 28)}
        {[[high, -7, t.chart.limit], [low, 17, t.chart.minimum]].map(([bound, shift, text]) =>
          typeof bound === 'number' && typeof shift === 'number' && typeof text === 'function' ? (
            <g key={shift}>
              <line x1="0" x2={width} y1={y(bound)} y2={y(bound)} stroke="var(--f2)" strokeDasharray="6 4" />
              <text x={width - 2} y={y(bound) + shift} textAnchor="end" fontSize="13" fill="var(--f2)">
                {text(show(bound))}
              </text>
            </g>
          ) : null,
        )}
        {active && (
          <line x1={x(active.time)} x2={x(active.time)} y1="12" y2={height - 28} stroke="var(--edge)" />
        )}
        <polyline
          points={all.map((one) => `${x(one.time)},${y(one.value)}`).join(' ')}
          fill="none"
          stroke="var(--fg)"
          strokeWidth="2"
          strokeLinejoin="round"
          strokeLinecap="round"
        />
        {all.map(({ one, value, time }, index) => {
          const last = index === all.length - 1
          const close = [low, high].some((bound) => {
            const gap = bound === null ? -1 : y(value) - y(bound)
            return gap >= 0 && gap < 24
          })
          return (
            <g key={one.id}>
              <circle
                cx={x(time)}
                cy={y(value)}
                r="5"
                // "<5" is not a measured point, so it stays open.
                fill={one.sign ? 'var(--bg)' : last ? statusColor(one) : 'var(--f2)'}
                stroke={one.sign ? (last ? statusColor(one) : 'var(--f2)') : 'var(--bg)'}
                strokeWidth="2"
              />
              {(few || last) && !active && (
                <text
                  x={x(time)}
                  y={y(value) + (close ? 21 : -12)}
                  textAnchor="middle"
                  fontSize="13"
                  fontWeight={last ? 600 : 400}
                  fill="var(--fg)"
                  stroke="var(--bg)"
                  strokeWidth="3"
                  paintOrder="stroke"
                >
                  {one.sign} {show(value)}
                </text>
              )}
              {dated.has(index) && (
                <text x={Math.min(Math.max(x(time), 32), width - 32)} y={height - 6} textAnchor="middle" fontSize="13" fill="var(--f2)">
                  {month(one.date)}
                </text>
              )}
            </g>
          )
        })}
      </svg>
      <div
        role="status"
        className={
          active
            ? 'pointer-events-none absolute top-0 w-max max-w-[220px] rounded-md border border-line bg-bg px-3 py-2 text-[13px] shadow-lg'
            : 'sr-only'
        }
        style={
          active
            ? {
                top: marks.height,
                left: Math.min(Math.max(x(active.time) - 110, 0), Math.max(width - 220, 0)),
                transform: `translateY(${y(active.value) > height / 2 ? 0 : height - 100}px)`,
              }
            : undefined
        }
      >
        {active && (
          <>
            <strong className="block text-[15px] font-semibold">{values.withUnit(active.one)}</strong>
            <span className="block text-quiet">{values.when(active.one)}</span>
            <span className="block text-quiet">{values.status(active.one)}</span>
          </>
        )}
      </div>
    </div>
  )
}

/** A small line without any text. The value stands beside it. */
export function Spark(props: { line: Result[] }) {
  const all = points(props.line)
  if (all.length < 2) return <span className="w-[72px]" />
  const list = all.map((one) => one.value)
  const [least, most] = [Math.min(...list), Math.max(...list)]
  const y = (value: number) => (most === least ? 14 : 23 - ((value - least) / (most - least)) * 18)
  const [start, end] = [all[0]!.time, all.at(-1)!.time]
  const x = (time: number) => (start === end ? 35 : 6 + ((time - start) / (end - start)) * 60)
  return (
    <svg width="72" height="28" viewBox="0 0 72 28" aria-hidden="true" className="shrink-0">
      <polyline
        points={all.map((one) => `${x(one.time)},${y(one.value)}`).join(' ')}
        fill="none"
        stroke="var(--f2)"
        strokeWidth="2"
        strokeLinejoin="round"
        strokeLinecap="round"
      />
      <circle cx={x(end)} cy={y(list.at(-1)!)} r="4" fill={statusColor(all.at(-1)!.one)} />
    </svg>
  )
}

/** A course over days, weeks or months: where its points are, and which one is picked.
 *  `bars` are the days of the averages if there are other points as well. */
function useDays(days: string[], step: Points['step'], space: number, changes: Change[] | undefined, bars = days) {
  const { day, month } = useWords()
  const { box, width } = useWidth()
  const [picked, setPicked] = useState<number | null>(null)
  const times = days.map((one) => Date.parse(one))
  const [left, right] = [14, width - space]
  const [start, end] = [times[0]!, times.at(-1)!]
  const x = (time: number) =>
    start === end ? (left + right) / 2 : left + ((time - start) / (end - start)) * (right - left)
  // Dates from right to left, as long as there is room. No month stands there twice.
  const name = (index: number) => (step === 'day' ? day(days[index]!) : month(days[index]!))
  const labels: number[] = []
  for (let index = times.length - 1; index >= 0; index -= 1) {
    const last = labels.at(-1)
    if (last === undefined || (x(times[last]!) - x(times[index]!) > 84 && name(last) !== name(index))) labels.push(index)
  }
  const places = bars.map((one) => x(Date.parse(one)))
  const [gap] = places.slice(1).map((place, index) => place - places[index]!).sort((a, b) => a - b)
  const pick = (clientX: number) => {
    const place = clientX - box.current!.getBoundingClientRect().left
    setPicked(times.reduce((best, time, index) => (Math.abs(x(time) - place) < Math.abs(x(times[best]!) - place) ? index : best), 0))
  }
  const go = (by: number) =>
    setPicked((now) => Math.min(times.length - 1, Math.max(0, (now ?? times.length - 1) + by)))
  const place = picked === null ? 0 : x(times[picked]!)
  const marks = changeMarks(changes, [start, end], x, width)
  return {
    times, x, right, end, picked, marks,
    /** Below a chart of this height. */
    dates: (height: number) => labels.map((index) => (
      <text key={index} x={Math.min(Math.max(x(times[index]!), 36), width - 36)} y={height - 8} textAnchor="middle" fontSize="13" fill="var(--f2)">
        {name(index)}
      </text>
    )),
    bar: Math.max(1, Math.min(6, (gap ?? 12) / 2)),
    dots: (gap ?? 12) >= 11,
    frame: {
      ref: box,
      className: 'relative',
      onPointerMove: (event: PointerEvent) => pick(event.clientX),
      onPointerDown: (event: PointerEvent) => pick(event.clientX),
      onPointerLeave: () => setPicked(null),
    },
    keys: {
      onBlur: () => setPicked(null),
      onKeyDown: (event: KeyboardEvent) => {
        if (event.key === 'ArrowLeft') go(-1)
        else if (event.key === 'ArrowRight') go(1)
        else if (event.key === 'Escape') setPicked(null)
        else return
        event.preventDefault()
      },
    },
    tip: picked === null ? { className: 'sr-only' } : {
      className: 'pointer-events-none absolute top-0 w-max max-w-[230px] rounded-md border border-line bg-bg px-3 py-2 text-[13px] shadow-lg',
      style: { top: marks.height, left: place > width / 2 ? Math.max(place - 210, 0) : Math.min(place + 14, Math.max(width - 210, 0)) },
    },
  }
}

/** Upper and lower blood pressure on one scale, and the pulse below on its own. */
export function PressureChart(props: { chart: Points; upper: number | null; lower: number | null; changes?: Change[] }) {
  const { t, date } = useWords()
  const { points: all, step } = props.chart
  const { upper, lower } = props
  const { times, x, right, end, picked, marks, dates, bar, dots, frame, keys, tip } = useDays(all.map((one) => one.day), step, 104, props.changes)

  const height = 280
  const [top, bottom] = [14, height - 34]
  const wanted = [...all.flatMap((one) => [...one.systolic_range, ...one.diastolic_range]), upper, lower].filter((one) => one !== null)
  const [least, most] = [Math.min(...wanted) - 4, Math.max(...wanted) + 4]
  const y = (value: number) => bottom - ((value - least) / (most - least)) * (bottom - top)

  const beats = all.flatMap((one, index) => (one.pulse === null ? [] : [{ value: one.pulse, time: times[index]! }]))
  const [slow, fast] = [Math.min(...beats.map((one) => one.value)) - 3, Math.max(...beats.map((one) => one.value)) + 3]
  const low = 92
  const beat = (value: number) => low - 12 - ((value - slow) / (fast - slow)) * (low - 26)

  const active = picked === null ? null : all[picked]
  const last = all.at(-1)!
  // Two names on top of each other could not be read.
  const apart = Math.max(16, Math.abs(y(last.diastolic) - y(last.systolic)))
  const line = (value: 'systolic' | 'diastolic') => all.map((one, index) => `${x(times[index]!)},${y(one[value])}`).join(' ')

  const place = active ? x(times[picked!]!) : 0
  const marker = active && <line x1={place} x2={place} y1="6" y2={bottom} stroke="var(--edge)" />

  return (
    <div {...frame}>
      {marks.row}
      <svg
        width="100%"
        height={height}
        role="img"
        tabIndex={0}
        aria-label={t.pressure.chartLabel(all.length, date(all[0]!.day), date(last.day), `${last.systolic}/${last.diastolic}`)}
        className="block rounded-md outline-offset-4 focus-visible:outline-2 focus-visible:outline-accent"
        {...keys}
      >
        {marks.lines(bottom)}
        {all.map((one, index) => {
          const [upperLeast, upperMost] = one.systolic_range
          const [lowerLeast, lowerMost] = one.diastolic_range
          const column = { x1: x(times[index]!), x2: x(times[index]!), strokeWidth: bar }
          const cap = bar > 3 ? 'round' : undefined
          return (
            <g key={one.day}>
              <line {...column} y1={y(upperMost)} y2={y(upperLeast)} stroke="var(--ln)" strokeLinecap={cap} />
              <line {...column} y1={y(lowerMost)} y2={y(lowerLeast)} stroke="var(--ln)" strokeLinecap={cap} />
              {/* Where both bars meet, they must not look like one. */}
              {lowerMost >= upperLeast && (
                <line {...column} y1={y(Math.min(lowerMost, upperMost))} y2={y(Math.max(upperLeast, lowerLeast))} stroke="var(--edge)" strokeLinecap={cap} />
              )}
            </g>
          )
        })}
        {[upper, lower].map((bound, index) => bound !== null && (
          <g key={index}>
            <line x1="0" x2={right + 8} y1={y(bound)} y2={y(bound)} stroke="var(--f2)" strokeDasharray="6 4" />
            <text x="0" y={y(bound) - 5} fontSize="13" fill="var(--f2)" stroke="var(--bg)" strokeWidth="3" paintOrder="stroke">{t.chart.limit(String(bound))}</text>
          </g>
        ))}
        {marker}
        {(['systolic', 'diastolic'] as const).map((one) => (
          <g key={one}>
            <polyline points={line(one)} fill="none" stroke="var(--fg)" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
            {all.map((point, index) => (dots || index === picked || index === all.length - 1) && (
              <circle key={point.day} cx={x(times[index]!)} cy={y(point[one])} r={index === picked ? 5 : 4} fill="var(--fg)" stroke="var(--bg)" strokeWidth="2" />
            ))}
          </g>
        ))}
        <text x={x(end) + 10} y={y(last.systolic) + 4} fontSize="13" fill="var(--fg)">
          {t.pressure.upper} <tspan fontWeight="600">{last.systolic}</tspan>
        </text>
        <text x={x(end) + 10} y={y(last.systolic) + apart + 4} fontSize="13" fill="var(--fg)">
          {t.pressure.lower} <tspan fontWeight="600">{last.diastolic}</tspan>
        </text>
        {dates(height)}
      </svg>
      {beats.length > 1 && (
        <svg width="100%" height={low} aria-hidden="true" className="mt-2 block">
          {marks.lines(low)}
          {active && <line x1={place} x2={place} y1="0" y2={low} stroke="var(--edge)" />}
          <polyline points={beats.map((one) => `${x(one.time)},${beat(one.value)}`).join(' ')} fill="none" stroke="var(--f2)" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
          <circle cx={x(beats.at(-1)!.time)} cy={beat(beats.at(-1)!.value)} r="4" fill="var(--f2)" stroke="var(--bg)" strokeWidth="2" />
          <text x={x(beats.at(-1)!.time) + 10} y={beat(beats.at(-1)!.value) + 4} fontSize="13" fill="var(--fg)">
            {t.pressure.pulse} <tspan fontWeight="600">{beats.at(-1)!.value}</tspan>
          </text>
        </svg>
      )}
      <div role="status" {...tip}>
        {active && (
          <>
            <strong className="block text-[15px] font-semibold">{active.systolic}/{active.diastolic} mmHg</strong>
            {active.pulse !== null && <span className="block">{t.pressure.pulse} {active.pulse}</span>}
            <span className="block text-quiet">{step === 'day' ? '' : `${t.pressure.from[step]} `}{date(active.day)}</span>
            {active.readings > 1 && (
              <>
                <span className="block text-quiet">{t.pressure.upper} {active.systolic_range.join('–')}</span>
                <span className="block text-quiet">{t.pressure.lower} {active.diastolic_range.join('–')}</span>
              </>
            )}
          </>
        )}
      </div>
    </div>
  )
}

/** The mark of a laboratory value beside readings from home. Its shape tells them apart, not only the colour. */
const DIAMOND = 'M0-7L7 0L0 7L-7 0Z'
export const LabMark = () => (
  <svg width="16" height="16" viewBox="-8 -8 16 16" aria-hidden="true" className="inline-block shrink-0 align-[-3px]">
    <path d={DIAMOND} fill="var(--bg)" stroke="var(--ac)" strokeWidth="2" />
  </svg>
)

/** Averages of one context, with the lowest and highest reading behind each of them. Laboratory
 *  values stand beside them and are not connected with the line. */
export function GlucoseChart(props: {
  course: GlucoseCourse
  chart: NonNullable<GlucoseCourse['charts']['all']>
  changes?: Change[]
}) {
  const { t, date, number } = useWords()
  const { points: all, step, lab } = props.chart
  const { context, limits, target, unit } = props.course
  // The arrow keys go through both. On the same day, the average comes first.
  const stops = [
    ...all.map((one) => ({ day: one.day, average: one, lab: null })),
    ...lab.map((one) => ({ day: one.day, average: null, lab: one })),
  ].sort((a, b) => a.day.localeCompare(b.day))
  const { x, right, picked, marks, dates, bar, dots, frame, keys, tip } = useDays(stops.map((one) => one.day), step, 60, props.changes, all.map((one) => one.day))
  const at = (one: { day: string }) => x(Date.parse(one.day))
  const show = (value: number) => number(Number(value.toPrecision(3)))
  const [top, height] = [14, 260]
  const bottom = height - 34

  const highest = Math.max(...all.map((one) => one.most), ...lab.map((one) => one.value))
  // Far away from every reading, the upper limit would only press the line flat.
  const high = limits.high !== null && highest > limits.high * 0.75 ? limits.high : null
  const { low } = limits
  const wanted = [...all.flatMap((one) => [one.most, one.least]), ...lab.map((one) => one.value), low, high, target?.low ?? null, target?.high ?? null]
    .filter((one) => one !== null)
  const [least, most] = [Math.min(...wanted), Math.max(...wanted)]
  const extra = (most - least) * 0.13 || most * 0.2
  const y = (value: number) => bottom - ((value - least + extra) / (most - least + 2 * extra)) * (bottom - top)
  // The name of a limit stands on its outer side, and that of a target above its line.
  const near = (one: number, other: number | null) => other !== null && Math.abs(y(one) - y(other)) < 18
  const bounds = [
    low !== null && { value: low, text: t.glucose.low(show(low)), shift: 15 },
    high !== null && { value: high, text: t.glucose.high(show(high)), shift: -5 },
    typeof target?.high === 'number' && { value: target.high, text: near(target.high, high) ? '' : t.glucose.target(show(target.high)), shift: -5 },
    typeof target?.low === 'number' && { value: target.low, text: near(target.low, target.high) ? '' : t.glucose.targetLow(show(target.low)), shift: -5 },
  ].filter((one) => one !== false)
  const stop = picked === null ? null : stops[picked]!
  const active = stop?.average
  // Several points can be too close together to pick each of them.
  const nearLab = stop ? lab.filter((one) => one === stop.lab || Math.abs(at(one) - at(stop)) < 6) : []
  const last = all.at(-1)!

  return (
    <div {...frame}>
      {marks.row}
      <svg
        width="100%"
        height={height}
        role="img"
        tabIndex={0}
        aria-label={t.glucose.chartLabel(t.glucose.contexts[context], all.length, date(all[0]!.day), date(last.day), `${show(last.average)} ${unit}`)}
        className="block rounded-md outline-offset-4 focus-visible:outline-2 focus-visible:outline-accent"
        {...keys}
      >
        {target && (
          <rect
            x="0"
            y={target.high === null ? top : y(target.high)}
            width={right + 8}
            height={(target.low === null ? bottom : y(target.low)) - (target.high === null ? top : y(target.high))}
            fill="var(--sf)"
          />
        )}
        {marks.lines(bottom)}
        {all.map((one) => (
          <line key={one.day} x1={at(one)} x2={at(one)} y1={y(one.most)} y2={y(one.least)} stroke="var(--ln)" strokeWidth={bar} strokeLinecap={bar > 3 ? 'round' : undefined} />
        ))}
        {bounds.map((one) => (
          <line key={`${one.value} ${one.text}`} x1="0" x2={right + 8} y1={y(one.value)} y2={y(one.value)} stroke="var(--f2)" strokeDasharray="6 4" />
        ))}
        {stop && <line x1={at(stop)} x2={at(stop)} y1="6" y2={bottom} stroke="var(--edge)" />}
        <polyline points={all.map((one) => `${at(one)},${y(one.average)}`).join(' ')} fill="none" stroke="var(--fg)" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
        {all.map((one, index) => (dots || one === active || index === all.length - 1) && (
          <circle key={one.day} cx={at(one)} cy={y(one.average)} r={one === active ? 5 : 4} fill="var(--fg)" stroke="var(--bg)" strokeWidth="2" />
        ))}
        {/* An average must not hide a dangerous reading. */}
        {all.flatMap((one) => [
          limits.low !== null && one.least < limits.low ? one.least : null,
          limits.high !== null && one.most > limits.high ? one.most : null,
        ].map((value, side) => value !== null && (
          <circle key={`${one.day} ${side}`} cx={at(one)} cy={y(value)} r="5" fill="var(--bad)" stroke="var(--bg)" strokeWidth="2" />
        )))}
        {bounds.map((one) => (
          <text key={`${one.value} ${one.text}`} x="0" y={y(one.value) + one.shift} fontSize="13" fill="var(--f2)" stroke="var(--bg)" strokeWidth="3" paintOrder="stroke">{one.text}</text>
        ))}
        {lab.map((one) => (
          <path key={one.id} data-lab="" d={DIAMOND} transform={`translate(${at(one)} ${y(one.value)})`} fill="var(--bg)" stroke="var(--ac)" strokeWidth={nearLab.includes(one) ? 3 : 2} />
        ))}
        <text x={at(last) + 10} y={y(last.average) + 4} fontSize="13" fontWeight="600" fill="var(--fg)" stroke="var(--bg)" strokeWidth="3" paintOrder="stroke">{show(last.average)}</text>
        {dates(height)}
      </svg>
      <div role="status" {...tip}>
        {active && (
          <>
            <strong className="block text-[15px] font-semibold">{show(active.average)} {unit}</strong>
            <span className="block text-quiet">{step === 'day' ? '' : `${t.pressure.from[step]} `}{date(active.day)}</span>
            {active.readings > 1 && <span className="block text-quiet">{t.glucose.extremes(active.readings, show(active.least), show(active.most))}</span>}
          </>
        )}
        {nearLab.map((one) => (
          <span key={one.id} className={active ? 'mt-1.5 block border-t border-line pt-1.5' : 'block'}>
            <strong className="block text-[15px] font-semibold"><LabMark /> {show(one.value)} {unit}</strong>
            <span className="block text-quiet">{t.glucose.lab.value}, {[date(one.day), one.time].filter(Boolean).join(', ')}</span>
          </span>
        ))}
      </div>
    </div>
  )
}

/** Weight over time, in the unit of the newest reading. There is no medical status colour. */
export function WeightChart(props: { chart: WeightCourseChart; unit: string; changes?: Change[] }) {
  const { t, date, number } = useWords()
  const { points: all, step } = props.chart
  const { times, x, picked, marks, dates, bar, dots, frame, keys, tip } = useDays(all.map((one) => one.day), step, 60, props.changes)
  const show = (value: number) => number(Number(value.toPrecision(4)))
  const [top, height] = [14, 260]
  const bottom = height - 34
  const wanted = all.flatMap((one) => [one.most, one.least])
  const [least, most] = [Math.min(...wanted), Math.max(...wanted)]
  const extra = (most - least) * 0.13 || Math.abs(most) * 0.1 || 1
  const y = (value: number) => bottom - ((value - least + extra) / (most - least + 2 * extra)) * (bottom - top)
  const active = picked === null ? null : all[picked]
  const last = all.at(-1)!
  return (
    <div {...frame}>
      {marks.row}
      <svg
        width="100%"
        height={height}
        role="img"
        tabIndex={0}
        aria-label={t.weight.chartLabel(all.length, date(all[0]!.day), date(last.day), `${show(last.average)} ${props.unit}`)}
        className="block rounded-md outline-offset-4 focus-visible:outline-2 focus-visible:outline-accent"
        {...keys}
      >
        {marks.lines(bottom)}
        {all.map((one, index) => (
          <line key={one.day} x1={x(times[index]!)} x2={x(times[index]!)} y1={y(one.most)} y2={y(one.least)} stroke="var(--ln)" strokeWidth={bar} strokeLinecap={bar > 3 ? 'round' : undefined} />
        ))}
        {active && <line x1={x(times[picked!]!)} x2={x(times[picked!]!)} y1="6" y2={bottom} stroke="var(--edge)" />}
        <polyline points={all.map((one, index) => `${x(times[index]!)},${y(one.average)}`).join(' ')} fill="none" stroke="var(--fg)" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
        {all.map((one, index) => (dots || one === active || index === all.length - 1) && (
          <circle key={one.day} cx={x(times[index]!)} cy={y(one.average)} r={one === active ? 5 : 4} fill="var(--fg)" stroke="var(--bg)" strokeWidth="2" />
        ))}
        <text x={x(times.at(-1)!) + 10} y={y(last.average) + 4} fontSize="13" fontWeight="600" fill="var(--fg)" stroke="var(--bg)" strokeWidth="3" paintOrder="stroke">{show(last.average)} {props.unit}</text>
        {dates(height)}
      </svg>
      <div role="status" {...tip}>
        {active && (
          <>
            <strong className="block text-[15px] font-semibold">{show(active.average)} {props.unit}</strong>
            <span className="block text-quiet">{step === 'day' ? '' : `${t.pressure.from[step]} `}{date(active.day)}</span>
            {active.readings > 1 && <span className="block text-quiet">{t.weight.extremes(active.readings, show(active.least), show(active.most))}</span>}
          </>
        )}
      </div>
    </div>
  )
}

/** The doses of one medication as steps: higher means more. Every entry stands in the table below it. */
export function MedicationChart(props: {
  label: string
  from: string
  to: string
  /** `when`: the name of the day, if it is not known exactly. */
  steps: { id: number; day: string; level: number; known: boolean; text: string; when: string | null }[]
}) {
  const { month } = useWords()
  const { box, width } = useWidth()
  const [top, bottom, height] = [22, 66, 88]
  const [start, end] = [Date.parse(props.from), Date.parse(props.to)]
  const x = (day: string) =>
    Math.max(0, Math.min(1, (Date.parse(day) - start) / Math.max(end - start, 86_400_000))) * (width - 2) + 1
  const y = (level: number) => bottom - level * (bottom - top)
  const parts = props.steps.map((one, index) => {
    const following = props.steps[index + 1]
    return { ...one, left: x(one.day), right: following ? x(following.day) : width - 1, inside: one.day >= props.from }
  }).filter((one, index) => index === props.steps.length - 1 || one.right > 1)
  // Dates from right to left, as long as there is room.
  const dated = new Set<number>()
  let edge = Infinity
  for (const one of [...parts].reverse()) {
    if (!one.inside || edge - one.left < 74) continue
    dated.add(one.id)
    edge = one.left
  }
  return (
    <div ref={box} className="mt-1.5">
      <svg width="100%" height={height} role="img" aria-label={props.label} className="block">
        <line x1="0" x2={width} y1={bottom} y2={bottom} stroke="var(--ln)" />
        {parts.map((one, index) => {
          const level = y(one.level)
          const before = parts[index - 1]
          return (
            <g key={one.id}>
              {one.level > 0 && <rect x={one.left} y={level} width={Math.max(one.right - one.left, 1)} height={bottom - level} fill="var(--sf)" />}
              {/* Without a known dose, the height says nothing. */}
              <line x1={one.left} x2={Math.max(one.right, one.left + 1)} y1={level} y2={level} stroke="var(--fg)" strokeWidth="2" strokeDasharray={one.known ? undefined : '5 4'} />
              {one.inside && <line x1={one.left} x2={one.left} y1={before ? y(before.level) : bottom} y2={level} stroke="var(--fg)" strokeWidth="2" />}
              {one.text && one.right - one.left > one.text.length * 7.2 + 8 && (
                <text x={one.left + 5} y={level - 6} fontSize="13" fill="var(--fg)">{one.text}</text>
              )}
              {dated.has(one.id) && (
                <text x={Math.min(Math.max(one.left, 30), width - 32)} y={height - 5} textAnchor="middle" fontSize="13" fill="var(--f2)">
                  {one.when ?? month(one.day)}
                </text>
              )}
            </g>
          )
        })}
      </svg>
    </div>
  )
}
