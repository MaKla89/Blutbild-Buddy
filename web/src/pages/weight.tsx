import { useState } from 'react'
import {
  type WeightColumnRole, type WeightPreview, type WeightReading, type WeightSummary, type WeightUnit, post,
} from '../api'
import { cameFrom, leaveReports, usePerson } from '../data'
import { reason, useWords } from '../i18n'
import { Button, Message, Section, SelectField, TextField, onSubmit, useAction } from '../ui'
import { CopiedRows, CopyPart, type Table, useCopy } from './copied'
import {
  type Again, type Changed, Columns, DayOrder, Files, type First, ImportBox, LeftOut, RemovedBefore,
  SaveImport, SingleReadings, useColumnTask,
} from './imports'
import { Saved, TrendLine, useWeight } from './readings'
import { FORM } from './result-form'
import { today } from './risks'

const ROLES: WeightColumnRole[] = ['', 'date', 'time', 'value', 'unit', 'note']

type Options = { first: First; unit: string; removed: Again }
const DEFAULTS: Options = { first: '', unit: '', removed: 'skip' }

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
      {canEdit && <Manual unit={data.unit} onChange={adding} />}
      {canEdit && <Import first={data.count === 0} onChange={adding} />}
      {data.files.length > 0 && <Files page="weight" files={data.files} onChange={changed} />}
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

function Manual(props: { unit: WeightUnit; onChange: Changed }) {
  const { t } = useWords()
  const { base } = usePerson()
  const { busy, error, run } = useAction()
  const [day, setDay] = useState(today())
  const [time, setTime] = useState('')
  const [value, setValue] = useState('')
  const [unit, setUnit] = useState(props.unit)
  const [note, setNote] = useState('')
  const [saved, setSaved] = useState(false)
  const send = () => run(async () => {
    setSaved(false)
    await props.onChange(async () => {
      await post(`${base}/weight`, { day, time: time || null, value, unit, note })
    })
    setValue('')
    setNote('')
    setSaved(true)
  })
  return (
    <Section title={t.weight.manual}>
      <p className="max-w-[72ch] text-[13px] text-quiet">{t.weight.manualText}</p>
      <form className={FORM} onSubmit={onSubmit(() => void send())}>
        <TextField label={t.weight.day} type="date" required max={today()} value={day} onChange={(event) => setDay(event.target.value)} />
        <TextField label={t.weight.time} type="time" value={time} onChange={(event) => setTime(event.target.value)} />
        <TextField label={t.values.value} required maxLength={200} value={value} onChange={(event) => setValue(event.target.value)} />
        <SelectField label={t.values.unit} value={unit} onPick={setUnit} options={[['kg', 'kg'], ['lb', 'lb']]} />
        <TextField className="col-span-full" label={t.values.note} maxLength={200} value={note} onChange={(event) => setNote(event.target.value)} />
        <div className="col-span-full grid gap-3">
          <Message text={error} />
          <Saved text={saved ? t.weight.saved : null} page="trends/weight" />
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
  const [seen, setSeen] = useState<WeightPreview | null>(null)
  const [options, setOptions] = useState(DEFAULTS)
  const [done, setDone] = useState<string | null>(null)
  const query = (columns: (WeightColumnRole | null)[] | null, { first, unit, removed }: Options) => {
    const more = new URLSearchParams({ removed, ...(unit && { unit }) })
    if (columns) more.set('columns', columns.map((one) => one ?? '').join(','))
    if (first) more.set('first', first)
    return more
  }
  const look = async (picked: File | Table, columns: (WeightColumnRole | null)[] | null, chosen: Options) => {
    const found = await post<WeightPreview>(`${base}/weight/preview?${query(columns, chosen)}`, picked)
    setSeen(found)
    return found
  }
  const columnTask = useColumnTask('weight', file, (answer) => {
    void run(() => look(file!, answer as (WeightColumnRole | null)[], options))
  })
  const copy = useCopy('weight', (table) => run(() => look(table, copy.columns as WeightColumnRole[], options)))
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
      const saved = await post<{ added: number; known: number }>(`${base}/weight/import?${more}`, source)
      await leaveReports(base, 'weight', copy.open ? copy.open.found.report : cameFrom(file))
      close()
      setDone(t.imports.added(saved.added, saved.known))
    })
  })
  const left = seen && options.removed === 'skip' ? seen.removed : 0
  return (
    <ImportBox kind="weight" onClose={close} title={props.first ? t.weight.importFirst : t.weight.import} label={t.weight.import} text={t.weight.importText} file={file} seen={seen !== null} busy={busy} testId="weight" onChoose={(picked) => void choose(picked)}>
      <Message text={error} />
      <Saved text={done} page="trends/weight" />
      {columnTask.working && <p role="status" className="mt-2">{columnTask.task?.state === 'no_model' ? t.texts.waits : t.weight.asking}</p>}
      {columnTask.task?.state === 'failed' && !copy.open && !copy.running && !columnTask.source && <p className="mt-2">{reason(t, columnTask.task.error ?? '')}</p>}
      <CopyPart copy={copy} file={file} seen={seen} code={code} busy={busy || columnTask.working} />
      {seen && !copy.running && (
        <div className="mt-4 border-t border-line pt-4">
          <p className="font-semibold">
            {seen.readings > 0 && seen.first && seen.last
              ? t.imports.found(seen.readings, date(seen.first), date(seen.last))
              : copy.open ? t.copied.nothing : t.imports.nothing}
          </p>
          {seen.new > 0 && <p className="mt-0.5">{t.weight.new(seen.new, seen.readings - seen.new - left)}</p>}
          <RemovedBefore count={seen.removed} value={options.removed} busy={busy} onPick={(removed) => choosing({ removed })} />
          {!copy.open && !columnTask.working && (!seen.certain || columnTask.source !== '') && (
            <p className="mt-2">{columnTask.source === 'model' ? t.weight.byModel : t.imports.check}</p>
          )}
          <DayOrder seen={seen} value={options.first} busy={busy} onPick={(first) => choosing({ first })} />
          <SelectField
            className="mt-3 max-w-[420px]"
            label={t.weight.defaultUnit}
            value={options.unit}
            disabled={busy}
            onPick={(unit) => choosing({ unit })}
            options={[['', t.weight.unitFromFile], ['kg', 'kg'], ['lb', 'lb']]}
          />
          {copy.open ? <CopiedRows copy={copy} seen={seen} busy={busy} /> : <><Columns
            seen={seen}
            roles={ROLES.map((one) => [one, t.weight.roles[one || 'nothing']])}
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
