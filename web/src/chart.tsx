import { useEffect, useRef, useState } from 'react'
import type { Result } from './api'
import { useWords } from './i18n'
import { statusColor, useValues } from './values'

/** One point per result, in the unit of the newest one. */
function points(line: Result[]) {
  const unit = line.at(-1)?.unit
  return line.flatMap((one) => {
    if (one.kind !== 'number' || one.value === null) return []
    const value = one.same ? one.same.value : one.unit === unit ? one.value : null
    return value === null ? [] : [{ one, value, time: Date.parse(one.date) }]
  })
}

export const canDraw = (line: Result[]) =>
  line.at(-1)?.kind === 'number' && points(line).length > 0

export function TrendChart(props: { line: Result[]; name: string; height?: number }) {
  const { t, month, date, number } = useWords()
  const values = useValues()
  const box = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(480)
  const [picked, setPicked] = useState<number | null>(null)
  useEffect(() => {
    const watch = new ResizeObserver(([entry]) => {
      const now = Math.round(entry!.contentRect.width)
      if (now) setWidth(now)
    })
    watch.observe(box.current!)
    return () => watch.disconnect()
  }, [])

  const all = points(props.line)
  const newest = props.line.at(-1)!
  const height = props.height ?? 200
  const [top, bottom, left, right] = [30, height - 36, 28, width - 92]
  const range = newest.range && newest.range.unit === newest.unit ? newest.range : null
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
          [show(all.at(-1)!.value), newest.unit].filter(Boolean).join(' '),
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
            <span className="block text-quiet">{date(active.one.date)}</span>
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
