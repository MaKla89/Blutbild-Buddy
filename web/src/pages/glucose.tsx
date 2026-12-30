import { useState } from 'react'
import {
  type GlucoseColumnRole, type GlucoseContext, type GlucosePreview, type GlucoseReading,
  type GlucoseSummary, post,
} from '../api'
import { cameFrom, leaveReports, usePerson } from '../data'
import { reason, useWords } from '../i18n'
import { useSignedIn } from '../session'
import { Button, Message, Section, SelectField, TextField, onSubmit, useAction } from '../ui'
import { Dot, useValues } from '../values'
import { CopiedRows, CopyPart, type Table, useCopy } from './copied'
import {
  type Again, type Changed, Columns, DayOrder, Files, type First, ImportBox, LeftOut, RemovedBefore,
  SaveImport, SingleReadings, useColumnTask,
} from './imports'
import { Saved, TrendLine, useGlucose } from './readings'
import { FORM } from './result-form'
import { today } from './risks'

const CONTEXTS: GlucoseContext[] = ['fasting', 'before_meal', 'after_meal', 'bedtime', 'random']
const ROLES: GlucoseColumnRole[] = ['', 'date', 'time', 'value', 'unit', 'context', 'note']

type Options = { first: First; context: GlucoseContext; unit: string; removed: Again }
const DEFAULTS: Options = { first: '', context: 'random', unit: '', removed: 'skip' }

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
      {canEdit && <Manual onChange={adding} />}
      {canEdit && <Import first={data.count === 0} onChange={adding} />}
      {data.files.length > 0 && <Files page="glucose" files={data.files} onChange={changed} />}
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
            <strong className="font-semibold">{number(one.value)} {one.unit}</strong>
            {result && result.status !== 'unknown' && (
              <span className="inline-flex items-center gap-1.5 text-[13px] text-quiet"><Dot one={result} />{values.status(result)}</span>
            )}
          </span>
        )
      })}
    </TrendLine>
  )
}

function Manual(props: { onChange: Changed }) {
  const { t } = useWords()
  const { base } = usePerson()
  const { me } = useSignedIn()
  const { busy, error, run } = useAction()
  const [day, setDay] = useState(today())
  const [time, setTime] = useState('')
  const [context, setContext] = useState<GlucoseContext>('fasting')
  const [value, setValue] = useState('')
  const [unit, setUnit] = useState(me.units.glucose ?? 'mmol/l')
  const [note, setNote] = useState('')
  const [saved, setSaved] = useState<GlucoseContext | null>(null)
  const send = () => run(async () => {
    setSaved(null)
    await props.onChange(async () => {
      await post(`${base}/glucose`, { day, time: time || null, context, value, unit, note })
    })
    setValue('')
    setNote('')
    setSaved(context)
  })
  return (
    <Section title={t.glucose.manual}>
      <p className="max-w-[72ch] text-[13px] text-quiet">{t.glucose.manualText}</p>
      <form className={FORM} onSubmit={onSubmit(() => void send())}>
        <TextField label={t.glucose.day} type="date" required max={today()} value={day} onChange={(event) => setDay(event.target.value)} />
        <TextField label={t.glucose.time} type="time" value={time} onChange={(event) => setTime(event.target.value)} />
        <SelectField label={t.glucose.context} value={context} onPick={setContext} options={CONTEXTS.map((one) => [one, t.glucose.contexts[one]])} />
        <TextField label={t.values.value} required maxLength={200} value={value} onChange={(event) => setValue(event.target.value)} />
        <SelectField label={t.values.unit} value={unit} onPick={setUnit} options={[['mmol/l', 'mmol/l'], ['mg/dl', 'mg/dl']]} />
        <TextField className="col-span-full" label={t.values.note} maxLength={200} value={note} onChange={(event) => setNote(event.target.value)} />
        <div className="col-span-full grid gap-3">
          <Message text={error} />
          <Saved text={saved && t.glucose.saved} page={`trends/glucose/${saved}`} />
          <div><Button type="submit" look="primary" disabled={busy}>{t.common.save}</Button></div>
        </div>
      </form>
    </Section>
  )
}

function Import(props: { first: boolean; onChange: Changed }) {
  const { t, date } = useWords()
  const { base } = usePerson()
  const { busy, code, error, run, setError } = useAction()
  const [file, setFile] = useState<File | null>(null)
  const [seen, setSeen] = useState<GlucosePreview | null>(null)
  const [options, setOptions] = useState(DEFAULTS)
  const [done, setDone] = useState<string | null>(null)
  const query = (columns: (GlucoseColumnRole | null)[] | null, { first, context, unit, removed }: Options) => {
    const more = new URLSearchParams({ context, removed, ...(unit && { unit }) })
    if (columns) more.set('columns', columns.map((one) => one ?? '').join(','))
    if (first) more.set('first', first)
    return more
  }
  const look = async (picked: File | Table, columns: (GlucoseColumnRole | null)[] | null, chosen: Options) => {
    const found = await post<GlucosePreview>(`${base}/glucose/preview?${query(columns, chosen)}`, picked)
    setSeen(found)
    return found
  }
  const columnTask = useColumnTask('glucose', file, (answer) => {
    void run(() => look(file!, answer as (GlucoseColumnRole | null)[], options))
  })
  const copy = useCopy('glucose', (table) => run(() => look(table, copy.columns as GlucoseColumnRole[], options)))
  const choose = (picked: File) => run(async () => {
    copy.hide()
    setFile(picked)
    setSeen(null)
    setOptions(DEFAULTS)
    setDone(null)
    columnTask.reset()
    const found = await look(picked, null, DEFAULTS)
    if (!found.certain && columnTask.model) await columnTask.ask(picked)
  })
  // The preview has to show exactly what would be saved, so options only count once it has them.
  const choosing = (part: Partial<Options>) => {
    const chosen = { ...options, ...part }
    void run(async () => {
      await look(copy.table ?? file!, seen!.columns, chosen)
      setOptions(chosen)
    })
  }
  const close = () => { setFile(null); setSeen(null); setDone(null); setError(null); columnTask.reset(); if (copy.open) void copy.drop(copy.open.id) }
  const save = () => run(async () => {
    const source = copy.table ?? file
    if (!source || !seen) return
    const more = query(seen.columns, options)
    more.set('name', copy.open?.found.name ?? file!.name)
    await props.onChange(async () => {
      const saved = await post<{ added: number; known: number }>(`${base}/glucose/import?${more}`, source)
      await leaveReports(base, 'glucose', copy.open ? copy.open.found.report : cameFrom(file))
      close()
      setDone(t.imports.added(saved.added, saved.known))
    })
  })
  const left = seen && options.removed === 'skip' ? seen.removed : 0
  return (
    <ImportBox kind="glucose" onClose={close} title={props.first ? t.glucose.importFirst : t.glucose.import} label={t.glucose.import} text={t.glucose.importText} file={file} seen={seen !== null} busy={busy} testId="glucose" onChoose={(picked) => void choose(picked)}>
      <Message text={error} />
      <Saved text={done} page="trends/glucose" />
      {columnTask.working && <p role="status" className="mt-2">{columnTask.task?.state === 'no_model' ? t.texts.waits : t.glucose.asking}</p>}
      {columnTask.task?.state === 'failed' && !copy.open && !copy.running && !columnTask.source && <p className="mt-2">{reason(t, columnTask.task.error ?? '')}</p>}
      <CopyPart copy={copy} file={file} seen={seen} code={code} busy={busy || columnTask.working} />
      {seen && !copy.running && (
        <div className="mt-4 border-t border-line pt-4">
          <p className="font-semibold">
            {seen.readings > 0 && seen.first && seen.last
              ? t.imports.found(seen.readings, date(seen.first), date(seen.last))
              : copy.open ? t.copied.nothing : t.imports.nothing}
          </p>
          {seen.new > 0 && <p className="mt-0.5">{t.glucose.new(seen.new, seen.readings - seen.new - left)}</p>}
          <RemovedBefore count={seen.removed} value={options.removed} busy={busy} onPick={(removed) => choosing({ removed })} />
          {!copy.open && !columnTask.working && (!seen.certain || columnTask.source !== '') && (
            <p className="mt-2">{columnTask.source === 'model' ? t.glucose.byModel : t.imports.check}</p>
          )}
          <div className="mt-3 grid max-w-[560px] grid-cols-2 gap-3">
            <SelectField label={t.glucose.context} value={options.context} disabled={busy} onPick={(context) => choosing({ context })} options={CONTEXTS.map((one) => [one, t.glucose.contexts[one]])} />
            <SelectField label={t.glucose.defaultUnit} value={options.unit} disabled={busy} onPick={(unit) => choosing({ unit })} options={[['', t.glucose.unitFromFile], ['mmol/l', 'mmol/l'], ['mg/dl', 'mg/dl']]} />
          </div>
          <DayOrder seen={seen} value={options.first} busy={busy} onPick={(first) => choosing({ first })} />
          {copy.open ? <CopiedRows copy={copy} seen={seen} busy={busy} /> : <><Columns
            seen={seen}
            roles={ROLES.map((one) => [one, t.glucose.roles[one || 'nothing']])}
            open={!seen.certain || columnTask.source !== ''}
            busy={busy}
            onPick={(columns) => {
              columnTask.setSource('person')
              void run(() => look(file!, columns, options))
            }}
          />
          <LeftOut seen={seen} /></>}
          <SaveImport cancel={copy.open ? t.copied.discard : undefined} count={seen.new} busy={busy} waiting={columnTask.working} onSave={() => void save()} onClose={close} />
        </div>
      )}
    </ImportBox>
  )
}
