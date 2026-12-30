import { useState } from 'react'
import type { ColumnRole, PressureSummary, Reading, ReadingsPreview } from '../api'
import { usePerson } from '../data'
import { useWords } from '../i18n'
import { SelectField, TextField } from '../ui'
import { Dot, useValues } from '../values'
import { type Again, type Changed, Files, FormAndImport, ReadingForm, SingleReadings, TableImport } from './imports'
import { Check } from './model'
import { pair, TrendLine, usePressure, usePressureNow } from './readings'

const ROLES: ColumnRole[] = [
  '', 'date', 'time', 'systolic', 'diastolic', 'both', 'pulse', 'irregular', 'note',
]

export function PressurePage() {
  const { t, problem, day } = useWords()
  const { canEdit } = usePerson()
  const { data, error, changed } = usePressure()
  const [added, setAdded] = useState(0)
  const adding = async (work: () => Promise<unknown>) => { await changed(work); setAdded((now) => now + 1) }
  if (!data) return <p className="mt-6 text-quiet">{error ? problem(error) : t.common.loading}</p>
  return (
    <div className="mt-5">
      <h2 className="text-[17px] font-semibold">{t.pressure.name}</h2>
      {data.count === 0
        ? <p className="mt-1 max-w-[68ch] text-quiet">{canEdit ? t.pressure.empty : t.pressure.emptyView}</p>
        : <Now data={data} />}
      <FormAndImport form={canEdit && <NewReading onChange={adding} />}>
        {canEdit && <Import empty={data.count === 0} onChange={adding} />}
        {data.files.length > 0 && <Files page="readings" files={data.files} onChange={changed} />}
      </FormAndImport>
      {data.count > 0 && (
          <SingleReadings<Reading>
            key={[added, ...data.files.map((one) => one.id)].join()}
            page="readings"
            count={data.count}
            onChange={changed}
            show={(one) => ({
              title: <><span className="font-semibold tabular-nums">{pair(one)}</span>{one.pulse !== null && `, ${t.pressure.pulse} ${one.pulse}`}</>,
              detail: [
                [day(one.day), one.time ?? (one.part && t.pressure.parts[one.part])].filter(Boolean).join(', '),
                one.irregular && t.pressure.irregularShort, one.note,
              ],
              name: `${pair(one)}, ${day(one.day)} ${one.time ?? ''}`,
            })}
          />
      )}
    </div>
  )
}

/** One line with the average, so that nobody has to change the page for it. */
function Now(props: { data: PressureSummary }) {
  const { t } = useWords()
  const { main, judged } = usePressureNow(props.data)
  const values = useValues()
  return (
    <TrendLine page="trends/pressure">
      <span>
        {t.pressure.averageIn(t.pressure.periods[main.name](main.days))}:{' '}
        <strong className="font-semibold">{pair(main.average)} mmHg</strong>
        {main.average.pulse !== null && `, ${t.pressure.pulse} ${main.average.pulse}`}
      </span>
      {judged.map((one) => (
        <span key={one.id} className="inline-flex items-center gap-1.5 text-[13px] text-quiet">
          <Dot one={one} />{values.name(one)}: {values.status(one)}
        </span>
      ))}
    </TrendLine>
  )
}

const PARTS = ['', 'morning', 'evening'] as const

function NewReading(props: { onChange: Changed }) {
  const { t } = useWords()
  const [values, setValues] = useState({ systolic: '', diastolic: '', pulse: '' })
  const [part, setPart] = useState<(typeof PARTS)[number]>('')
  const [irregular, setIrregular] = useState(false)
  const field = (name: keyof typeof values) => ({
    type: 'number', step: 1, value: values[name],
    onChange: (event: { target: { value: string } }) => setValues({ ...values, [name]: event.target.value }),
  })
  return (
    <ReadingForm
      address="readings/one"
      text={t.pressure.manualText}
      trend="trends/pressure"
      body={{
        systolic: Number(values.systolic), diastolic: Number(values.diastolic),
        pulse: values.pulse ? Number(values.pulse) : null, irregular, part,
      }}
      onSaved={() => { setValues({ systolic: '', diastolic: '', pulse: '' }); setIrregular(false) }}
      onChange={props.onChange}
      untimed={<SelectField className="col-span-full" label={t.pressure.part} value={part} onPick={setPart} options={PARTS.map((one) => [one, one ? t.pressure.parts[one] : t.pressure.partOpen])} />}
    >
      <TextField label={t.pressure.roles.systolic} required {...field('systolic')} />
      <TextField label={t.pressure.roles.diastolic} required {...field('diastolic')} />
      <TextField className="col-span-full" label={t.pressure.pulseOptional} {...field('pulse')} />
      <div className="col-span-full"><Check label={t.pressure.irregularSeen} checked={irregular} onChange={setIrregular} /></div>
    </ReadingForm>
  )
}

function Import(props: { empty: boolean; onChange: Changed }) {
  const { t } = useWords()
  return (
    <TableImport<ReadingsPreview, { shifted: Again }>
      kind="pressure"
      empty={props.empty}
      roles={ROLES.map((one) => [one, t.pressure.roles[one || 'nothing']])}
      defaults={{ shifted: 'skip' }}
      about={(seen, known, { shifted }) => {
        const left = known - (shifted === 'skip' ? (seen.shifted?.count ?? 0) : 0)
        return {
          title: seen.average && `${t.pressure.average}: ${pair(seen.average)}${seen.average.pulse === null ? '' : `, ${t.pressure.pulse} ${seen.average.pulse}`}`,
          text: [seen.new > 0 && t.imports.new(seen.new, 0), left > 0 && t.pressure.known(left)].filter(Boolean).join(' '),
        }
      }}
      fields={({ seen, options, busy, choose }) => ({
        early: seen.shifted && (
          <SelectField
            className="mt-3 max-w-[60ch]"
            label={t.pressure.shifted(seen.shifted.count, seen.shifted.hours)}
            value={options.shifted}
            disabled={busy}
            onPick={(shifted) => choose({ shifted })}
            options={[['skip', t.pressure.shiftedSkip], ['keep', t.pressure.shiftedKeep]]}
          />
        ),
      })}
      onChange={props.onChange}
    />
  )
}
