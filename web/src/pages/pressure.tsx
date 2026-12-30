import type { ColumnRole, PressureSummary, Reading, ReadingsPreview } from '../api'
import { usePerson } from '../data'
import { useWords } from '../i18n'
import { SelectField } from '../ui'
import { Dot, useValues } from '../values'
import { type Again, type Changed, Files, SingleReadings, TableImport } from './imports'
import { pair, TrendLine, usePressure, usePressureNow } from './readings'

const ROLES: ColumnRole[] = [
  '', 'date', 'time', 'systolic', 'diastolic', 'both', 'pulse', 'irregular', 'note',
]

export function PressurePage() {
  const { t, problem, day } = useWords()
  const { canEdit } = usePerson()
  const { data, error, changed } = usePressure()
  if (!data) return <p className="mt-6 text-quiet">{error ? problem(error) : t.common.loading}</p>
  return (
    <div className="mt-5">
      <h2 className="text-[17px] font-semibold">{t.pressure.name}</h2>
      {data.count === 0
        ? <p className="mt-1 max-w-[68ch] text-quiet">{canEdit ? t.pressure.empty : t.pressure.emptyView}</p>
        : <Now data={data} />}
      {canEdit && <Import empty={data.count === 0} onChange={changed} />}
      {data.count > 0 && (
        <>
          <Files page="readings" files={data.files} onChange={changed} />
          <SingleReadings<Reading>
            key={data.files.map((one) => one.id).join()}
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
        </>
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
          text: left > 0 && t.pressure.known(left),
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
