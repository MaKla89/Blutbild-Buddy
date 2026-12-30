import { useState } from 'react'
import type { WeightColumnRole, WeightPreview, WeightReading, WeightSummary } from '../api'
import { usePerson } from '../data'
import { useWords } from '../i18n'
import { SelectField } from '../ui'
import { type Changed, Files, FormAndImport, Manual, SingleReadings, TableImport } from './imports'
import { TrendLine, useWeight } from './readings'

const ROLES: WeightColumnRole[] = ['', 'date', 'time', 'value', 'unit', 'note']
const UNITS = ['kg', 'lb'] as const

export function WeightPage() {
  const { t, problem, day, number } = useWords()
  const { canEdit } = usePerson()
  const { data, error, changed } = useWeight()
  const [added, setAdded] = useState(0)
  const adding = async (work: () => Promise<unknown>) => { await changed(work); setAdded((now) => now + 1) }
  if (!data) return <p className="mt-6 text-quiet">{error ? problem(error) : t.common.loading}</p>
  return (
    <div className="mt-5">
      <h2 className="text-[17px] font-semibold">{t.weight.name}</h2>
      <p className="mt-1 max-w-[68ch] text-quiet">
        {data.count === 0 ? canEdit ? t.weight.empty : t.weight.emptyView : t.weight.count(data.count)}
      </p>
      {(data.newest || data.fallback_kg !== null) && <Now data={data} />}
      <FormAndImport form={canEdit && <Manual kind="weight" units={UNITS} unit={data.unit} trend="trends/weight" onChange={adding} />}>
        {canEdit && <Import empty={data.count === 0} onChange={adding} />}
        {data.files.length > 0 && <Files page="weight" files={data.files} onChange={changed} />}
      </FormAndImport>
      {data.count > 0 && (
        <SingleReadings<WeightReading>
          key={[added, ...data.files.map((one) => one.id)].join()}
          page="weight"
          count={data.count}
          onChange={changed}
          show={(one) => ({
            title: <><span className="font-semibold tabular-nums">{number(one.value)} {one.unit}</span>{one.original && <span className="text-quiet"> ({t.units.was(`${number(one.original.value)} ${one.original.unit}`)})</span>}</>,
            detail: [day(one.day), one.time, one.note],
            name: `${number(one.value)} ${one.unit}, ${day(one.day)}`,
          })}
        />
      )}
    </div>
  )
}

/** One line with the newest weight, so that nobody has to change the page for it. */
function Now(props: { data: WeightSummary }) {
  const { t, date, number } = useWords()
  const { newest, bmi, fallback_kg: fallback } = props.data
  return (
    <TrendLine page="trends/weight">
      {newest ? (
        <span>
          {t.weight.newest}: <strong className="font-semibold tabular-nums">{number(newest.value)} {newest.unit}</strong>
          {' '}<span className="text-quiet">({date(newest.day)}{newest.time ? `, ${newest.time}` : ''})</span>
        </span>
      ) : <span>{t.weight.profileFallback(number(fallback!))}</span>}
      {bmi && (
        <span>
          {t.weight.bmi}: <strong className="font-semibold tabular-nums">{number(bmi.value)}</strong>
          {bmi.category && <> ({t.weight.categories[bmi.category]})</>}
          {bmi.fallback && <span className="text-quiet"> · {t.weight.undated}</span>}
        </span>
      )}
    </TrendLine>
  )
}

function Import(props: { empty: boolean; onChange: Changed }) {
  const { t } = useWords()
  return (
    <TableImport<WeightPreview, { unit: string }>
      kind="weight"
      empty={props.empty}
      roles={ROLES.map((one) => [one, t.weight.roles[one || 'nothing']])}
      defaults={{ unit: '' }}
      about={(seen, known) => ({ text: seen.new > 0 && t.imports.new(seen.new, known) })}
      fields={({ options, busy, choose }) => ({
        late: (
          <SelectField
            className="mt-3 max-w-[420px]"
            label={t.imports.defaultUnit}
            value={options.unit}
            disabled={busy}
            onPick={(unit) => choose({ unit })}
            options={[['', t.imports.unitFromFile], ...UNITS.map((one) => [one, one] as const)]}
          />
        ),
      })}
      onChange={props.onChange}
    />
  )
}
