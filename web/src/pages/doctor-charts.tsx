/** The charts of the report. They stand on paper, so nothing appears only when it is touched. */
import type { GlucoseCourse, PressureSummary, WeightSummary } from '../api'
import { useWords } from '../i18n'

type Bound = { value: number; text: string; below?: boolean }
type Line = { values: number[]; name?: string }

const [WIDTH, HEIGHT, TOP, BOTTOM, LEFT] = [350, 168, 12, 142, 32]

/** Three to five round numbers inside the scale. */
function ticks(least: number, most: number): number[] {
  const rough = (most - least) / 4
  const size = 10 ** Math.floor(Math.log10(rough))
  const step = [1, 2, 5, 10].map((one) => one * size).find((one) => one >= rough)!
  const first = Math.ceil(least / step)
  return Array.from({ length: Math.floor(most / step) - first + 1 }, (_, index) => Number(((first + index) * step).toPrecision(6)))
}

/** Averages over time. The drawing keeps its proportions, so it fits the screen and the paper. */
function PaperChart(props: {
  label: string
  step: 'day' | 'week' | 'month'
  days: string[]
  lines: Line[]
  bounds: Bound[]
  scale: number[]
}) {
  const { day, month, number } = useWords()
  const { days, lines, bounds } = props
  const wanted = [...props.scale, ...bounds.map((one) => one.value)]
  const extra = (Math.max(...wanted) - Math.min(...wanted)) * 0.12 || Math.max(...wanted) * 0.1
  const [least, most] = [Math.min(...wanted) - extra, Math.max(...wanted) + extra]
  const y = (value: number) => BOTTOM - ((value - least) / (most - least)) * (BOTTOM - TOP)
  const right = WIDTH - (lines.some((one) => one.name) ? 94 : 44)
  const times = days.map((one) => Date.parse(one))
  const x = (index: number) => LEFT + 8 + ((times[index]! - times[0]!) / (times.at(-1)! - times[0]!)) * (right - LEFT - 8)
  const last = days.length - 1
  // Dates from right to left, as long as there is room.
  const dated: number[] = []
  for (let index = last; index >= 0; index -= 1)
    if (!dated.length || x(dated.at(-1)!) - x(index) > 72) dated.push(index)
  const show = (value: number) => number(Number(value.toPrecision(3)))
  const halo = { stroke: 'var(--bg)', strokeWidth: 3, paintOrder: 'stroke' as const }
  return (
    <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label={props.label} className="block w-full max-w-[420px]" fontSize="11">
      {ticks(least, most).map((one) => (
        <g key={one}>
          <line x1={LEFT} x2={right + 6} y1={y(one)} y2={y(one)} stroke="var(--ln)" />
          <text x={LEFT - 5} y={y(one) + 4} textAnchor="end" fill="var(--f2)">{number(one)}</text>
        </g>
      ))}
      {bounds.map((one) => (
        <line key={one.text} x1={LEFT} x2={right + 6} y1={y(one.value)} y2={y(one.value)} stroke="var(--f2)" strokeDasharray="5 3" />
      ))}
      {lines.map((line, place) => (
        <g key={place}>
          <polyline points={line.values.map((one, index) => `${x(index)},${y(one)}`).join(' ')} fill="none" stroke="var(--fg)" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
          {line.values.map((one, index) => (
            <circle key={index} cx={x(index)} cy={y(one)} r={index === last ? 4 : 3} fill="var(--fg)" stroke="var(--bg)" strokeWidth="1.5" />
          ))}
          <text x={right + 9} y={y(line.values[last]!) + 4} fill="var(--fg)">
            {line.name} <tspan fontWeight="600">{show(line.values[last]!)}</tspan>
          </text>
        </g>
      ))}
      {bounds.map((one) => (
        <text key={one.text} x={LEFT + 3} y={y(one.value) + (one.below ? 12 : -4)} fill="var(--f2)" {...halo}>{one.text}</text>
      ))}
      {dated.map((index) => (
        <text key={index} x={Math.max(x(index), 30)} y={HEIGHT - 8} textAnchor="middle" fill="var(--f2)">
          {props.step === 'month' ? month(days[index]!) : day(days[index]!)}
        </text>
      ))}
    </svg>
  )
}

export function PressurePaperChart(props: { data: PressureSummary }) {
  const { t, date } = useWords()
  const { simple, limits } = props.data
  if (!simple) return null
  const { points, step } = simple
  const last = points.at(-1)!
  const bounds = [limits.systolic?.high, limits.diastolic?.high].flatMap((one) =>
    typeof one === 'number' ? [{ value: one, text: t.chart.limit(String(one)) }] : [])
  return (
    <figure className="break-inside-avoid">
      <PaperChart
        label={t.pressure.chartLabel(points.length, date(points[0]!.day), date(last.day), `${last.systolic}/${last.diastolic}`)}
        step={step}
        days={points.map((one) => one.day)}
        lines={[
          { name: t.pressure.upper, values: points.map((one) => one.systolic) },
          { name: t.pressure.lower, values: points.map((one) => one.diastolic) },
        ]}
        scale={points.flatMap((one) => [one.systolic, one.diastolic])}
        bounds={bounds}
      />
      <figcaption className="text-[0.92em] text-quiet">
        {t.doctor.chart[step]}{' '}
        {t.doctor.pressureExtremes(
          Math.min(...points.map((one) => one.systolic_range[0])), Math.max(...points.map((one) => one.systolic_range[1])),
          Math.min(...points.map((one) => one.diastolic_range[0])), Math.max(...points.map((one) => one.diastolic_range[1])),
        )}
      </figcaption>
    </figure>
  )
}

/** One small chart for each context, because fasting and after a meal cannot be compared. */
export function GlucosePaperCharts(props: { courses: GlucoseCourse[] }) {
  const { t, date, number } = useWords()
  const drawn = props.courses.flatMap((one) => (one.simple ? [{ ...one, simple: one.simple }] : []))
  if (!drawn.length) return null
  const show = (value: number) => number(Number(value.toPrecision(3)))
  return (
    <div className="mt-3 grid gap-x-8 gap-y-4 @lg:grid-cols-2">
      {drawn.map((one) => {
        const { points, step } = one.simple
        const last = points.at(-1)!
        // The same height means the same value in all of them.
        const scale = drawn.filter((other) => other.unit === one.unit)
          .flatMap((other) => other.simple.points.map((point) => point.average))
        const { target, limits } = one
        const bounds: Bound[] = target
          ? [
              ...(target.high === null ? [] : [{ value: target.high, text: t.glucose.target(show(target.high)) }]),
              ...(target.low === null ? [] : [{ value: target.low, text: t.glucose.targetLow(show(target.low)), below: true }]),
            ]
          : [
              // Far away from every average, a limit would only press the line flat.
              ...(limits.low !== null && Math.min(...scale) < limits.low * 1.3 ? [{ value: limits.low, text: t.glucose.low(show(limits.low)), below: true }] : []),
              ...(limits.high !== null && Math.max(...scale) > limits.high * 0.75 ? [{ value: limits.high, text: t.glucose.high(show(limits.high)) }] : []),
            ]
        return (
          <figure key={one.context} className="min-w-0 break-inside-avoid">
            <p><span className="font-medium">{t.glucose.contexts[one.context]}</span> <span className="text-quiet">({one.unit})</span></p>
            <PaperChart
              label={t.glucose.chartLabel(t.glucose.contexts[one.context], points.length, date(points[0]!.day), date(last.day), `${show(last.average)} ${one.unit}`)}
              step={step}
              days={points.map((point) => point.day)}
              lines={[{ values: points.map((point) => point.average) }]}
              scale={scale}
              bounds={bounds}
            />
            <figcaption className="text-[0.92em] text-quiet">
              {t.doctor.chart[step]}{' '}
              {t.doctor.glucoseExtremes(show(Math.min(...points.map((point) => point.least))), show(Math.max(...points.map((point) => point.most))))}
            </figcaption>
          </figure>
        )
      })}
    </div>
  )
}

export function WeightPaperChart(props: { data: WeightSummary }) {
  const { t, date, number } = useWords()
  const simple = props.data.simple
  if (!simple) return null
  const { points, step } = simple
  const last = points.at(-1)!
  const show = (value: number) => number(Number(value.toPrecision(4)))
  return (
    <figure className="break-inside-avoid">
      <PaperChart
        label={t.weight.chartLabel(points.length, date(points[0]!.day), date(last.day), `${show(last.average)} ${props.data.unit}`)}
        step={step}
        days={points.map((point) => point.day)}
        lines={[{ values: points.map((point) => point.average) }]}
        scale={points.flatMap((point) => [point.least, point.most])}
        bounds={[]}
      />
      <figcaption className="text-[0.92em] text-quiet">
        {t.doctor.chart[step]}{' '}
        {t.doctor.weightExtremes(show(Math.min(...points.map((point) => point.least))), `${show(Math.max(...points.map((point) => point.most)))} ${props.data.unit}`)}
      </figcaption>
    </figure>
  )
}
