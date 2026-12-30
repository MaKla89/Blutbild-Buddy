import { useState } from 'react'
import type {
  GlucoseColumnRole, GlucoseContext, GlucosePreview, GlucoseReading, GlucoseSummary,
} from '../api'
import { usePerson } from '../data'
import { useWords } from '../i18n'
import { useSignedIn } from '../session'
import { SelectField } from '../ui'
import { Dot, useValues } from '../values'
import { type Changed, Files, FormAndImport, Manual, SingleReadings, TableImport } from './imports'
import { TrendLine, useGlucose } from './readings'

const CONTEXTS: GlucoseContext[] = ['fasting', 'before_meal', 'after_meal', 'bedtime', 'random']
const ROLES: GlucoseColumnRole[] = ['', 'date', 'time', 'value', 'unit', 'context', 'note']
const UNITS = ['mmol/l', 'mg/dl'] as const

export function GlucosePage() {
  const { t, problem, day, number } = useWords()
  const { canEdit } = usePerson()
  const { data, error, changed } = useGlucose()
  // A new list after every reading that was added. While somebody deletes, it stays open.
  const [added, setAdded] = useState(0)
  const adding = async (work: () => Promise<unknown>) => { await changed(work); setAdded((now) => now + 1) }
  if (!data) return <p className="mt-6 text-quiet">{error ? problem(error) : t.common.loading}</p>
  return (
    <div className="mt-5">
      <h2 className="text-[17px] font-semibold">{t.glucose.name}</h2>
      <p className="mt-1 max-w-[68ch] text-quiet">
        {data.count === 0 ? canEdit ? t.glucose.empty : t.glucose.emptyView : t.glucose.count(data.count)}
      </p>
      {data.count > 0 && <Now data={data} />}
      <FormAndImport form={canEdit && <NewReading unit={data.courses[0]?.unit} onChange={adding} />}>
        {canEdit && <Import empty={data.count === 0} onChange={adding} />}
        {data.files.length > 0 && <Files page="glucose" files={data.files} onChange={changed} />}
      </FormAndImport>
      {data.count > 0 && (
        <SingleReadings<GlucoseReading>
          key={[added, ...data.files.map((one) => one.id)].join()}
          page="glucose"
          count={data.count}
          onChange={changed}
          show={(one) => ({
            title: <span className="font-semibold tabular-nums">{number(one.value)} {one.unit}</span>,
            detail: [day(one.day), one.time, t.glucose.contexts[one.context], one.note],
            name: `${number(one.value)} ${one.unit}, ${day(one.day)}`,
          })}
        />
      )}
    </div>
  )
}

/** One line with the averages, so that nobody has to change the page for them. */
function Now(props: { data: GlucoseSummary }) {
  const { t, number } = useWords()
  const { everything } = usePerson()
  const values = useValues()
  return (
    <TrendLine page="trends/glucose">
      {props.data.averages.length > 0 && <span>{t.glucose.now}:</span>}
      {props.data.averages.map((one) => {
        const result = everything.results.find((item) => item.id === one.id)
        return (
          <span key={one.id} className="inline-flex flex-wrap items-center gap-x-1.5">
            {t.glucose.contexts[one.marker_id.replace('glucose_home_', '') as GlucoseContext]}
            <strong className="font-semibold">{number(Number(one.value.toPrecision(3)))} {one.unit}</strong>
            {result && result.status !== 'unknown' && (
              <span className="inline-flex items-center gap-1.5 text-[13px] text-quiet"><Dot one={result} />{values.status(result)}</span>
            )}
          </span>
        )
      })}
    </TrendLine>
  )
}

/** `unit`: the one of the readings that are there. */
function NewReading(props: { unit?: string; onChange: Changed }) {
  const { t } = useWords()
  const { me } = useSignedIn()
  const [context, setContext] = useState<GlucoseContext>('fasting')
  return (
    <Manual kind="glucose" units={UNITS} unit={UNITS.find((one) => one === props.unit) ?? me.units.glucose ?? 'mmol/l'} more={{ context }} trend={`trends/glucose/${context}`} onChange={props.onChange}>
      <SelectField label={t.glucose.context} value={context} onPick={setContext} options={CONTEXTS.map((one) => [one, t.glucose.contexts[one]])} />
    </Manual>
  )
}

function Import(props: { empty: boolean; onChange: Changed }) {
  const { t } = useWords()
  return (
    <TableImport<GlucosePreview, { context: GlucoseContext; unit: string }>
      kind="glucose"
      empty={props.empty}
      roles={ROLES.map((one) => [one, t.glucose.roles[one || 'nothing']])}
      defaults={{ context: 'random', unit: '' }}
      about={(seen, known) => ({ text: seen.new > 0 && t.imports.new(seen.new, known) })}
      fields={({ options, busy, choose }) => ({
        late: (
          <div className="mt-3 grid max-w-[560px] grid-cols-2 gap-3">
            <SelectField label={t.glucose.context} value={options.context} disabled={busy} onPick={(context) => choose({ context })} options={CONTEXTS.map((one) => [one, t.glucose.contexts[one]])} />
            <SelectField label={t.imports.defaultUnit} value={options.unit} disabled={busy} onPick={(unit) => choose({ unit })} options={[['', t.imports.unitFromFile], ...UNITS.map((one) => [one, one] as const)]} />
          </div>
        ),
      })}
      onChange={props.onChange}
    />
  )
}
