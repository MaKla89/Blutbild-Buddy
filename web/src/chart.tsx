import { useEffect, useRef, useState } from 'react'
import type { PressureChart as Points, Result } from './api'
import { useWords } from './i18n'
import { chartUnit, statusColor, useValues } from './values'

/** One point per result, in the unit of the newest one. */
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

export function TrendChart(props: { line: Result[]; name: string; height?: number }) {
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
  const printed = newest.same ? props.line.findLast((one) => !one.same)?.range : newest.range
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

/** Upper and lower blood pressure on one scale, and the pulse below on its own. */
export function PressureChart(props: { chart: Points; upper: number | null; lower: number | null }) {
  const { t, date, month, day } = useWords()
  const { box, width } = useWidth()
  const [picked, setPicked] = useState<number | null>(null)
  const { points: all, step } = props.chart
  const { upper, lower } = props
  const times = all.map((one) => Date.parse(one.day))
  const [left, right] = [14, width - 76]
  const [start, end] = [times[0]!, times.at(-1)!]
  const x = (time: number) =>
    start === end ? (left + right) / 2 : left + ((time - start) / (end - start)) * (right - left)

  const height = 280
  const [top, bottom] = [14, height - 34]
  const wanted = [...all.flatMap((one) => [one.most, one.least]), upper, lower].filter((one) => one !== null)
  const [least, most] = [Math.min(...wanted) - 4, Math.max(...wanted) + 4]
  const y = (value: number) => bottom - ((value - least) / (most - least)) * (bottom - top)

  const beats = all.flatMap((one, index) => (one.pulse === null ? [] : [{ value: one.pulse, time: times[index]! }]))
  const [slow, fast] = [Math.min(...beats.map((one) => one.value)) - 3, Math.max(...beats.map((one) => one.value)) + 3]
  const low = 92
  const beat = (value: number) => low - 12 - ((value - slow) / (fast - slow)) * (low - 26)

  const labels: number[] = []
  for (let index = all.length - 1; index >= 0; index -= 1) {
    const last = labels.at(-1)
    if (last === undefined || x(times[last]!) - x(times[index]!) > 84) labels.push(index)
  }
  const name = (iso: string) => (step === 'day' ? day(iso) : month(iso))
  const active = picked === null ? null : all[picked]
  const last = all.at(-1)!
  // Two names on top of each other could not be read.
  const apart = Math.max(16, Math.abs(y(last.diastolic) - y(last.systolic)))
  const [gap] = times.slice(1).map((time, index) => x(time) - x(times[index]!)).sort((a, b) => a - b)
  const bar = Math.max(1, Math.min(6, (gap ?? 12) / 2))
  const dots = (gap ?? 12) >= 11
  const line = (value: 'systolic' | 'diastolic') => all.map((one, index) => `${x(times[index]!)},${y(one[value])}`).join(' ')

  const pick = (clientX: number) => {
    const place = clientX - box.current!.getBoundingClientRect().left
    setPicked(times.reduce((best, time, index) => (Math.abs(x(time) - place) < Math.abs(x(times[best]!) - place) ? index : best), 0))
  }
  const go = (by: number) =>
    setPicked((now) => Math.min(all.length - 1, Math.max(0, (now ?? all.length - 1) + by)))
  const place = active ? x(times[picked!]!) : 0
  const marker = active && <line x1={place} x2={place} y1="6" y2={bottom} stroke="var(--edge)" />

  return (
    <div
      ref={box}
      className="relative"
      onPointerMove={(event) => pick(event.clientX)}
      onPointerDown={(event) => pick(event.clientX)}
      onPointerLeave={() => setPicked(null)}
    >
      <svg
        width="100%"
        height={height}
        role="img"
        tabIndex={0}
        aria-label={t.pressure.chartLabel(all.length, date(all[0]!.day), date(last.day), `${last.systolic}/${last.diastolic}`)}
        className="block rounded-md outline-offset-4 focus-visible:outline-2 focus-visible:outline-accent"
        onBlur={() => setPicked(null)}
        onKeyDown={(event) => {
          if (event.key === 'ArrowLeft') go(-1)
          else if (event.key === 'ArrowRight') go(1)
          else if (event.key === 'Escape') setPicked(null)
          else return
          event.preventDefault()
        }}
      >
        {all.map((one, index) => (
          <line key={one.day} x1={x(times[index]!)} x2={x(times[index]!)} y1={y(one.most)} y2={y(one.least)} stroke="var(--ln)" strokeWidth={bar} strokeLinecap={bar > 3 ? 'round' : undefined} />
        ))}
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
        {labels.map((index) => (
          <text key={index} x={Math.min(Math.max(x(times[index]!), 36), width - 36)} y={height - 8} textAnchor="middle" fontSize="13" fill="var(--f2)">
            {name(all[index]!.day)}
          </text>
        ))}
      </svg>
      {beats.length > 1 && (
        <svg width="100%" height={low} aria-hidden="true" className="mt-2 block">
          {active && <line x1={place} x2={place} y1="0" y2={low} stroke="var(--edge)" />}
          <polyline points={beats.map((one) => `${x(one.time)},${beat(one.value)}`).join(' ')} fill="none" stroke="var(--f2)" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
          <circle cx={x(beats.at(-1)!.time)} cy={beat(beats.at(-1)!.value)} r="4" fill="var(--f2)" stroke="var(--bg)" strokeWidth="2" />
          <text x={x(beats.at(-1)!.time) + 10} y={beat(beats.at(-1)!.value) + 4} fontSize="13" fill="var(--fg)">
            {t.pressure.pulse} <tspan fontWeight="600">{beats.at(-1)!.value}</tspan>
          </text>
        </svg>
      )}
      <div
        role="status"
        className={active ? 'pointer-events-none absolute top-0 w-max max-w-[230px] rounded-md border border-line bg-bg px-3 py-2 text-[13px] shadow-lg' : 'sr-only'}
        style={active ? { left: place > width / 2 ? Math.max(place - 210, 0) : Math.min(place + 14, Math.max(width - 210, 0)) } : undefined}
      >
        {active && (
          <>
            <strong className="block text-[15px] font-semibold">{active.systolic}/{active.diastolic} mmHg</strong>
            {active.pulse !== null && <span className="block">{t.pressure.pulse} {active.pulse}</span>}
            <span className="block text-quiet">{step === 'day' ? '' : `${t.pressure.from[step]} `}{date(active.day)}</span>
            <span className="block text-quiet">{t.pressure.extremes(active.least, active.most)}</span>
          </>
        )}
      </div>
    </div>
  )
}
