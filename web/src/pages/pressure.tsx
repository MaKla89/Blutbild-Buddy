import { useEffect, useRef, useState } from 'react'
import {
  type ColumnRole, isActive, post, type PressureSummary, type Reading, type ReadingsPreview,
} from '../api'
import { usePerson, useTasks, useUploads } from '../data'
import { reason, useWords } from '../i18n'
import { Message, SelectField, useAction } from '../ui'
import { Dot, useValues } from '../values'
import {
  type Again, type Changed, Columns, DayOrder, Files, type First, ImportBox, LeftOut, RemovedBefore,
  SaveImport, SingleReadings,
} from './imports'
import { pair, Saved, TrendLine, usePressure, usePressureNow } from './readings'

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
      {canEdit && <Import first={data.count === 0} onImport={changed} />}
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

// Import

type Also = { shifted: Again; removed: Again }
const NOTHING_ELSE: Also = { shifted: 'skip', removed: 'skip' }

function Import(props: { first: boolean; onImport: Changed }) {
  const { t, date } = useWords()
  const { base, person } = usePerson()
  const { tables, dropTable } = useUploads()
  const { model, refresh, tasks } = useTasks()
  const { busy, error, run, setError } = useAction()
  const [file, setFile] = useState<File | null>(null)
  const [seen, setSeen] = useState<ReadingsPreview | null>(null)
  const [first, setFirst] = useState<First>('')
  const [also, setAlso] = useState(NOTHING_ELSE)
  const [asked, setAsked] = useState<string | null>(null)
  const [source, setSource] = useState<'' | 'model' | 'person'>('')
  const [done, setDone] = useState<string | null>(null)

  const query = (columns: (ColumnRole | null)[] | null, order: First, more: Also) =>
    new URLSearchParams({ ...(columns && { columns: columns.join(',') }), ...(order && { first: order }), ...more })
  const look = async (from: File, columns: (ColumnRole | null)[] | null, order: First, more: Also) => {
    const found = await post<ReadingsPreview>(`${base}/readings/preview?${query(columns, order, more)}`, from)
    setSeen(found)
    return found
  }
  const choose = (picked: File) =>
    run(async () => {
      setFile(picked)
      setSeen(null)
      setAsked(null)
      setSource('')
      setFirst('')
      setAlso(NOTHING_ELSE)
      setDone(null)
      const found = await look(picked, null, '', NOTHING_ELSE)
      if (found.certain || found.kind === 'pdf' || !model) return
      // Unknown headings: the language model works out what they mean.
      setAsked((await post<{ task: string }>(`${base}/readings/columns`, picked)).task)
      await refresh()
    })
  // Chosen with "Upload report". Several files come one after the other.
  const next = tables.find((one) => one.personId === person.id)
  const box = useRef<HTMLElement>(null)
  useEffect(() => {
    if (!next || file || busy) return
    dropTable(next.id)
    box.current?.scrollIntoView({ block: 'start' })
    void choose(next.file)
  }, [next, file, busy])
  const task = tasks.find((one) => one.id === asked)
  const working = asked !== null && (!task || isActive(task))
  const answer = task?.state === 'done' ? (task.outcome?.columns as ColumnRole[] | undefined) : undefined
  useEffect(() => {
    if (!answer || !file || source) return
    setSource('model')
    void run(() => look(file, answer, first, also))
  }, [answer])
  const close = () => {
    setFile(null)
    setSeen(null)
    setError(null)
    setAsked(null)
  }
  const save = () =>
    run(async () => {
      if (!file || !seen) return
      const more = query(seen.columns, first, also)
      more.set('name', file.name)
      await props.onImport(async () => {
        const saved = await post<{ added: number; known: number }>(`${base}/readings?${more}`, file)
        close()
        setDone(t.imports.added(saved.added, saved.known))
      })
    })
  // The preview has to show exactly what would be saved, so options only count once it has them.
  const choosing = (order: First, more: Also) => run(async () => {
    await look(file!, seen!.columns, order, more)
    setFirst(order)
    setAlso(more)
  })
  const left = seen
    ? seen.readings - seen.new - (also.shifted === 'skip' ? (seen.shifted?.count ?? 0) : 0) - (also.removed === 'skip' ? seen.removed : 0)
    : 0
  return (
    <ImportBox box={box} title={props.first ? t.pressure.importFirst : t.pressure.import} label={t.pressure.import} text={t.pressure.importText} file={file} seen={seen !== null} busy={busy} testId="readings" onChoose={(picked) => void choose(picked)}>
      {busy && !seen && <p role="status" className="mt-3">{t.pressure.reading}</p>}
      <Message text={error} />
      <Saved text={done} page="trends/pressure" />
      {seen && (
        <div className="mt-4 border-t border-line pt-4">
          {seen.readings > 0 && seen.first && seen.last && seen.average ? (
            <>
              <p className="font-semibold">
                {t.imports.found(seen.readings, date(seen.first), date(seen.last))}{' '}
                {t.pressure.average}: {pair(seen.average)}
                {seen.average.pulse !== null && `, ${t.pressure.pulse} ${seen.average.pulse}`}
              </p>
              {left > 0 && <p className="mt-0.5">{t.pressure.known(left)}</p>}
              {seen.shifted && (
                <SelectField
                  className="mt-3 max-w-[60ch]"
                  label={t.pressure.shifted(seen.shifted.count, seen.shifted.hours)}
                  value={also.shifted}
                  disabled={busy}
                  onPick={(shifted) => void choosing(first, { ...also, shifted })}
                  options={[['skip', t.pressure.shiftedSkip], ['keep', t.pressure.shiftedKeep]]}
                />
              )}
              <RemovedBefore count={seen.removed} value={also.removed} busy={busy} onPick={(removed) => void choosing(first, { ...also, removed })} />
            </>
          ) : (
            <p className="font-semibold">{t.imports.nothing}</p>
          )}
          {working && (
            <p role="status" className="mt-2">
              {task?.state === 'no_model' ? t.texts.waits : t.pressure.asking}
            </p>
          )}
          {task?.state === 'failed' && !source && <p className="mt-2">{reason(t, task.error ?? '')}</p>}
          {!working && (!seen.certain || source !== '') && (
            <p className="mt-2">{source === 'model' ? t.pressure.byModel : seen.kind === 'pdf' ? t.pressure.checkPdf : t.imports.check}</p>
          )}
          <DayOrder seen={seen} value={first} busy={busy} onPick={(order) => void choosing(order, also)} />
          <Columns
            seen={seen}
            roles={ROLES.map((one) => [one, t.pressure.roles[one || 'nothing']])}
            open={!seen.certain || source !== ''}
            busy={busy}
            onPick={(columns) => {
              setSource('person')
              void run(() => look(file!, columns, first, also))
            }}
          />
          <LeftOut seen={seen} />
          <SaveImport count={seen.new} busy={busy} waiting={working} onSave={() => void save()} onClose={close} />
        </div>
      )}
    </ImportBox>
  )
}
