import type { WeightSummary } from '../api'
import { WeightChart } from '../chart'
import { usePerson } from '../data'
import { useWords } from '../i18n'
import { useMedicationDuring } from '../medication'
import { Section } from '../ui'
import { Figure, ToReadings, useTime, useWeight, ValueTable } from './readings'
import { UnitChoice } from './unit-choice'

/** Newest weight, BMI and course. The single readings are under the results. */
export function WeightTrend() {
  const { t, problem, date, number } = useWords()
  const { canEdit } = usePerson()
  const { data, error } = useWeight()
  if (!data) return <p className="mt-6 text-quiet">{error ? problem(error) : t.common.loading}</p>
  const { newest, bmi } = data
  if (!newest)
    return (
      <div className="mt-5">
        <h2 className="text-[17px] font-semibold">{t.weight.name}</h2>
        <p className="mt-1 max-w-[68ch] text-quiet">{canEdit ? t.trends.noReadings : t.weight.emptyView}</p>
        {data.fallback_kg !== null && <p className="mt-2 max-w-[68ch]">{t.weight.profileFallback(number(data.fallback_kg))}</p>}
        {canEdit && <ToReadings page="results/weight" first />}
      </div>
    )
  return (
    <div className="mt-2">
      <ToReadings page="results/weight" />
      <div className="mt-2 flex flex-wrap items-end gap-x-12 gap-y-4">
        <Figure name={t.weight.name} value={number(newest.value)} unit={newest.unit} text={date(newest.day)} />
        {bmi && (
          <Figure
            name={t.weight.bmi} value={number(bmi.value)} unit="kg/m²"
            text={bmi.category ? t.weight.categories[bmi.category] : t.weight.noCategory}
          />
        )}
        <UnitChoice marker="weight" />
      </div>
      <Course data={data} />
    </div>
  )
}

function Course(props: { data: WeightSummary }) {
  const { t, number } = useWords()
  const { data } = props
  const { time, chart, choice } = useTime(data.charts)
  const [first, last] = [chart?.points[0]?.day ?? '', chart?.points.at(-1)?.day ?? '']
  const medication = useMedicationDuring(first, [[first, last]])
  if (!chart) return null
  return (
    <Section title={t.weight.chart}>
      {choice}
      <WeightChart key={time} chart={chart} unit={data.unit} changes={medication.changes} />
      <p className="mt-2 max-w-[72ch] text-[13px] text-quiet">{t.weight.steps[chart.step]}</p>
      <ValueTable chart={chart} unit={data.unit} show={(value) => number(Number(value.toPrecision(4)))} />
      {medication.list}
    </Section>
  )
}
