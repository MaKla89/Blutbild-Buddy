import { useEffect, useRef, useState } from 'react'
import {
  type GlucoseColumnRole, type GlucoseContext, type GlucosePreview, type GlucoseReading,
  type GlucoseSummary, get, post, remove,
} from '../api'
import { useLoad, usePerson } from '../data'
import { useWords } from '../i18n'
import {
  Button, FormDialog, Message, Row, Section, SelectField, TextField, onSubmit, useAction,
} from '../ui'
import { Dot, useValues } from '../values'
import { FORM, PersonalRangeForm } from './result-form'
import { today } from './risks'

const CONTEXTS: GlucoseContext[] = ['fasting', 'before_meal', 'after_meal', 'bedtime', 'random']
const ROLES: GlucoseColumnRole[] = ['', 'date', 'time', 'value', 'unit', 'context', 'note']

type Options = { first: '' | 'day' | 'month'; context: GlucoseContext; unit: string; removed: 'skip' | 'keep' }
const DEFAULTS: Options = { first: '', context: 'random', unit: '', removed: 'skip' }

export function GlucosePage() {
  const { t } = useWords()
  const { base, canEdit, everything, update } = usePerson()
  const { data, error, reload } = useLoad<GlucoseSummary>(`${base}/glucose`)
  const stamp = `${everything.glucose_readings} ${everything.ranges.map((one) => one.marker_id + one.printed).join()}`
  const seen = useRef(stamp)
  useEffect(() => {
    if (seen.current === stamp) return
    seen.current = stamp
    void reload()
  }, [stamp, reload])
  // A new list after every reading that was added. While somebody deletes, it stays open.
  const [added, setAdded] = useState(0)
  const adding = async (work: () => Promise<unknown>) => { await changed(work); setAdded((now) => now + 1) }
  const changed = (work: () => Promise<unknown>) => update(async () => { await work(); await reload() })
  if (!data) return <p className="mt-6 text-quiet">{error ? t.errors.failed : t.common.loading}</p>
  return (
    <div className="mt-5">
      <h2 className="text-[17px] font-semibold">{t.glucose.name}</h2>
      <p className="mt-1 max-w-[68ch] text-quiet">
        {data.count === 0 ? canEdit ? t.glucose.empty : t.glucose.emptyView : t.glucose.count(data.count)}
      </p>
      {data.averages.length > 0 && <Averages data={data} />}
      {canEdit && <Manual onChange={adding} />}
      {canEdit && <Import first={data.count === 0} onChange={adding} />}
      {data.averages.length > 0 && (
        <Targets data={data} onSaved={reload} />
      )}
      {data.files.length > 0 && <Files data={data} onChange={changed} />}
      {data.count > 0 && <Readings key={[added, ...data.files.map((one) => one.id)].join()} count={data.count} onChange={changed} />}
    </div>
  )
}

function Averages(props: { data: GlucoseSummary }) {
  const { t, date, number } = useWords()
  const { everything, knowledge } = usePerson()
  const values = useValues()
  return (
    <Section title={t.glucose.averages}>
      <p className="mb-2 max-w-[72ch] text-[13px] text-quiet">{t.glucose.averageText}</p>
      <ul>
        {props.data.averages.map((one) => {
          const result = everything.results.find((item) => item.id === one.id)
          return (
            <Row
              key={one.id}
              title={<><span className="font-semibold">{knowledge.marker(one.marker_id)}</span>: {number(one.value)} {one.unit}</>}
              detail={`${date(one.first)} – ${date(one.date)} · ${t.glucose.readings(one.readings, one.days)}`}
            >
              {result && <span className="flex items-center gap-1.5"><Dot one={result} />{values.status(result)}</span>}
            </Row>
          )
        })}
      </ul>
    </Section>
  )
}

function Manual(props: { onChange: (work: () => Promise<unknown>) => Promise<void> }) {
  const { t } = useWords()
  const { base } = usePerson()
  const { busy, error, run } = useAction()
  const [day, setDay] = useState(today())
  const [time, setTime] = useState('')
  const [context, setContext] = useState<GlucoseContext>('fasting')
  const [value, setValue] = useState('')
  const [unit, setUnit] = useState('mmol/l')
  const [note, setNote] = useState('')
  const [saved, setSaved] = useState(false)
  const send = () => run(async () => {
    setSaved(false)
    await props.onChange(async () => {
      await post(`${base}/glucose`, { day, time: time || null, context, value, unit, note })
    })
    setValue('')
    setNote('')
    setSaved(true)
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
          <Message good text={saved ? t.glucose.saved : null} />
          <div><Button type="submit" look="primary" disabled={busy}>{t.common.save}</Button></div>
        </div>
      </form>
    </Section>
  )
}

function Import(props: { first: boolean; onChange: (work: () => Promise<unknown>) => Promise<void> }) {
  const { t, date } = useWords()
  const { base } = usePerson()
  const { busy, error, run } = useAction()
  const input = useRef<HTMLInputElement>(null)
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
  const look = async (picked: File, columns: (GlucoseColumnRole | null)[] | null, chosen: Options) => {
    const found = await post<GlucosePreview>(`${base}/glucose/preview?${query(columns, chosen)}`, picked)
    setSeen(found)
  }
  const choose = (picked: File) => run(async () => {
    setFile(picked)
    setSeen(null)
    setOptions(DEFAULTS)
    setDone(null)
    await look(picked, null, DEFAULTS)
  })
  // The preview has to show exactly what would be saved, so options only count once it has them.
  const choosing = (part: Partial<Options>) => {
    const chosen = { ...options, ...part }
    void run(async () => {
      await look(file!, seen!.columns, chosen)
      setOptions(chosen)
    })
  }
  const close = () => { setFile(null); setSeen(null); setDone(null) }
  const save = () => run(async () => {
    if (!file || !seen) return
    const more = query(seen.columns, options)
    more.set('name', file.name)
    await props.onChange(async () => {
      const saved = await post<{ added: number; known: number }>(`${base}/glucose/import?${more}`, file)
      close()
      setDone(t.glucose.added(saved.added, saved.known))
    })
  })
  const left = seen && options.removed === 'skip' ? seen.removed : 0
  const width = Math.max(seen?.headings.length ?? 0, ...(seen?.rows.map((one) => one.length) ?? []))
  return (
    <section aria-label={t.glucose.import} className="mt-7 rounded-lg border border-edge px-5 py-4.5">
      <h2 className="text-[17px] font-semibold">{props.first ? t.glucose.importFirst : t.glucose.import}</h2>
      <p className="mt-0.5 max-w-[72ch] text-quiet">{t.glucose.importText}</p>
      <div className="mt-3 flex flex-wrap items-center gap-x-5 gap-y-2">
        <Button look={seen ? 'normal' : 'primary'} disabled={busy} onClick={() => input.current?.click()}>
          {seen ? t.glucose.another : t.glucose.choose}
        </Button>
        {file && <span className="min-w-0 break-words text-quiet">{file.name}</span>}
        <input ref={input} type="file" hidden data-testid="glucose" onChange={(event) => {
          const picked = event.target.files?.[0]
          event.target.value = ''
          if (picked) void choose(picked)
        }} />
      </div>
      <Message text={error} />
      <Message good text={done} />
      {seen && (
        <div className="mt-4 border-t border-line pt-4">
          <p className="font-semibold">
            {seen.readings > 0 && seen.first && seen.last
              ? t.glucose.found(seen.readings, date(seen.first), date(seen.last))
              : t.glucose.nothing}
          </p>
          {seen.new > 0 && <p className="mt-0.5">{t.glucose.new(seen.new, seen.readings - seen.new - left)}</p>}
          {seen.removed > 0 && (
            <SelectField
              className="mt-3 max-w-[60ch]"
              label={t.pressure.removed(seen.removed)}
              value={options.removed}
              disabled={busy}
              onPick={(removed) => choosing({ removed })}
              options={[['skip', t.pressure.removedSkip], ['keep', t.pressure.removedKeep]]}
            />
          )}
          {!seen.certain && <p className="mt-2">{t.glucose.check}</p>}
          <div className="mt-3 grid max-w-[560px] grid-cols-2 gap-3">
            <SelectField label={t.glucose.context} value={options.context} disabled={busy} onPick={(context) => choosing({ context })} options={CONTEXTS.map((one) => [one, t.glucose.contexts[one]])} />
            <SelectField label={t.glucose.defaultUnit} value={options.unit} disabled={busy} onPick={(unit) => choosing({ unit })} options={[['', t.glucose.unitFromFile], ['mmol/l', 'mmol/l'], ['mg/dl', 'mg/dl']]} />
          </div>
          {(seen.order === 'either' || options.first) && (
            <SelectField className="mt-3 max-w-[320px]" label={t.glucose.order} value={options.first || 'day'} disabled={busy} onPick={(first) => choosing({ first })} options={[['day', t.glucose.dayFirst], ['month', t.glucose.monthFirst]]} />
          )}
          <details className="mt-2" open={!seen.certain}>
            <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{t.glucose.columnsTitle}</summary>
            <div tabIndex={0} role="region" aria-label={t.glucose.columnsTitle} className="overflow-x-auto outline-offset-2 focus-visible:outline-2 focus-visible:outline-accent">
              <table className="text-left tabular-nums">
                <thead><tr>
                  {seen.columns.slice(0, width).map((role, index) => (
                    <th key={index} scope="col" className="min-w-[132px] py-1.5 pr-3 align-bottom font-medium">
                      <span className="mb-1 block text-[13px] break-words text-quiet">{seen.headings[index] || t.glucose.column(index + 1)}</span>
                      <select aria-label={t.glucose.holds(seen.headings[index] || t.glucose.column(index + 1))} className="field" value={role ?? ''} disabled={busy} onChange={(event) => {
                        const columns = seen.columns.map((one, place) => place === index ? event.target.value as GlucoseColumnRole : one)
                        void run(() => look(file!, columns, options))
                      }}>
                        {ROLES.map((one) => <option key={one} value={one}>{t.glucose.roles[one || 'nothing']}</option>)}
                      </select>
                    </th>
                  ))}
                </tr></thead>
                <tbody>{seen.rows.map((row, index) => <tr key={index} className="border-b border-line">
                  {seen.columns.slice(0, width).map((_role, place) => <td key={place} className="py-1.5 pr-3">{row[place] ?? ''}</td>)}
                </tr>)}</tbody>
              </table>
            </div>
          </details>
          {seen.problem_count > 0 && (
            <details><summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{t.glucose.problems(seen.problem_count)}</summary>
              <ul className="text-[13px]">{seen.problems.map((one) => <li key={`${one.sheet}${one.row}${one.text}`} className="border-b border-line py-1.5 break-words">
                {t.glucose.row(one.row, one.sheet)}: {t.glucose.problem[one.code as keyof typeof t.glucose.problem] ?? t.glucose.problem.odd} <span className="text-quiet">{one.text}</span>
              </li>)}</ul>
            </details>
          )}
          {seen.skipped.length > 0 && <p className="mt-1 text-[13px] text-quiet">{t.glucose.skipped(seen.skipped.join(', '))}</p>}
          <div className="mt-3 flex flex-wrap gap-2.5">
            <Button look="primary" disabled={busy || seen.new === 0} onClick={save}>{seen.new > 0 ? t.glucose.save(seen.new) : t.glucose.nothingNew}</Button>
            <Button disabled={busy} onClick={close}>{t.common.cancel}</Button>
          </div>
        </div>
      )}
    </section>
  )
}

function Targets(props: { data: GlucoseSummary; onSaved: () => Promise<unknown> }) {
  const { t } = useWords()
  const { everything, knowledge, reload } = usePerson()
  return (
    <Section title={t.glucose.targets}>
      {props.data.averages.map((one) => {
        const personal = everything.ranges.find((item) => item.marker_id === one.marker_id) ?? null
        return <PersonalRangeForm key={`${one.marker_id}${JSON.stringify(personal)}`} marker={one.marker_id} unit={one.unit} title={knowledge.marker(one.marker_id)} personal={personal} onSaved={async () => { await Promise.all([reload(), props.onSaved()]) }} />
      })}
    </Section>
  )
}

function Files(props: { data: GlucoseSummary; onChange: (work: () => Promise<unknown>) => Promise<void> }) {
  const { t, day, dateTime } = useWords()
  const { base, canEdit } = usePerson()
  const { busy, error, run } = useAction()
  const [going, setGoing] = useState<GlucoseSummary['files'][number] | null>(null)
  return (
    <Section title={t.glucose.files}>
      <ul>{props.data.files.map((one) => <Row key={one.id} title={one.name} detail={[one.first && one.last ? t.glucose.fileSpan(one.readings, day(one.first), day(one.last)) : t.glucose.fileEmpty, t.glucose.importedBy(dateTime(one.at), one.by)].join(' · ')}>
        {canEdit && <Button look="link" aria-label={`${t.common.remove}: ${one.name}`} onClick={() => { setGoing(one) }}>{t.common.remove}</Button>}
      </Row>)}</ul>
      {going && <FormDialog open danger onClose={() => setGoing(null)} title={t.glucose.removeFile} text={t.glucose.removeText(going.name, going.readings)} button={t.common.remove} busy={busy} error={error} onSubmit={async () => {
        if (await run(() => props.onChange(() => remove(`${base}/glucose/files/${going.id}`)))) setGoing(null)
      }} />}
    </Section>
  )
}

function Readings(props: { count: number; onChange: (work: () => Promise<unknown>) => Promise<void> }) {
  const { t, day, number } = useWords()
  const { base, canEdit } = usePerson()
  const { busy, error, run } = useAction()
  const [rows, setRows] = useState<GlucoseReading[]>([])
  const [more, setMore] = useState(true)
  const load = () => run(async () => {
    const found = await get<{ readings: GlucoseReading[]; more: boolean }>(`${base}/glucose/list?skip=${rows.length}`)
    setRows((now) => [...now, ...found.readings])
    setMore(found.more)
  })
  return (
    <details className="mt-5" onToggle={(event) => { if (event.currentTarget.open && !rows.length) void load() }}>
      <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{t.glucose.single(props.count)}</summary>
      <ul>{rows.map((one) => <Row key={one.id} title={<span className="font-semibold tabular-nums">{number(one.value)} {one.unit}</span>} detail={[day(one.day), one.time, t.glucose.contexts[one.context], one.note].filter(Boolean).join(' · ')}>
        {canEdit && <Button look="link" disabled={busy} aria-label={`${t.results.delete}: ${number(one.value)} ${one.unit}, ${day(one.day)}`} onClick={() => run(async () => {
          await props.onChange(() => remove(`${base}/glucose/${one.id}`))
          setRows((now) => now.filter((other) => other.id !== one.id))
        })}>{t.results.delete}</Button>}
      </Row>)}</ul>
      <Message text={error} />
      {more && rows.length > 0 && <Button className="mt-3" disabled={busy} onClick={load}>{t.glucose.more}</Button>}
    </details>
  )
}
