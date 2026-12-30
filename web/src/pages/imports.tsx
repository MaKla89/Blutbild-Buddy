/** What the imports of blood pressure, blood glucose and weight from home have in common. */
import { type ReactNode, useEffect, useRef, useState } from 'react'
import { get, isActive, type ImportedFile, type ImportPreview, post, remove } from '../api'
import { cameFrom, leaveReports, type TableKind, usePerson, useTasks, useUploads } from '../data'
import { reason, useWords } from '../i18n'
import {
  Button, FormDialog, LinkButton, Message, onSubmit, Row, Section, SelectField, TextField, useAction,
} from '../ui'
import { CopiedRows, CopyPart, type Table, useCopy } from './copied'
import { Saved } from './readings'
import { FORM } from './result-form'
import { today } from './risks'

export type Again = 'skip' | 'keep'
/** Does the work and loads everything again. */
export type Changed = (work: () => Promise<unknown>) => Promise<void>

type Columns = (string | null)[]
type First = '' | 'day' | 'month'
type Always = { first: First; removed: Again }
const DEFAULTS: Always = { first: '', removed: 'skip' }
/** The part of the address, and where the import itself is. */
const PAGES: Record<TableKind, [page: string, save: string]> = {
  pressure: ['readings', 'readings'], glucose: ['glucose', 'glucose/import'], weight: ['weight', 'weight/import'],
}

/** Values and dates were found, and only the unit is missing. Then nobody needs to look at the columns. */
const noUnit = (seen: ImportPreview<string>) =>
  seen.readings === 0 && seen.problems.length > 0 && seen.problems.every((one) => one.code === 'unit')

/** The import of a table with readings: choosing a file, a preview with everything that a person
 *  can change, and saving. `More` are the options that only this kind of table has. */
export function TableImport<Seen extends ImportPreview<string> & { kind: string }, More extends Record<string, string>>(props: {
  kind: TableKind
  /** Nothing is saved yet. */
  empty: boolean
  roles: (readonly [string, string])[]
  defaults: More
  /** What the preview says beside the days. `known`: how many are saved already. */
  about: (seen: Seen, known: number, options: More) => { title?: ReactNode; text?: ReactNode }
  /** The fields for the options. `early`: before the readings that were deleted. */
  fields: (now: { seen: Seen; options: More; busy: boolean; choose: (part: Partial<More>) => void }) => { early?: ReactNode; late?: ReactNode }
  onChange: Changed
}) {
  const { t, date } = useWords()
  const { base } = usePerson()
  const { busy, code, error, run, setError } = useAction()
  const [file, setFile] = useState<File | null>(null)
  const [seen, setSeen] = useState<Seen | null>(null)
  const defaults = { ...DEFAULTS, ...props.defaults }
  const [options, setOptions] = useState(defaults)
  const [done, setDone] = useState<string | null>(null)
  const { kind } = props
  const [page, address] = PAGES[kind]
  const query = (columns: Columns | null, chosen: Always & More) => {
    const more = new URLSearchParams(Object.entries(chosen).filter(([, one]) => one))
    if (columns) more.set('columns', columns.map((one) => one ?? '').join(','))
    return more
  }
  const look = async (from: File | Table, columns: Columns | null, chosen: Always & More) => {
    const found = await post<Seen>(`${base}/${page}/preview?${query(columns, chosen)}`, from)
    setSeen(found)
    return found
  }
  const task = useColumnTask(page, file, (answer) => void run(() => look(file!, answer, options)))
  const copy = useCopy(kind, (table) => run(() => look(table, copy.columns, options)))
  const choose = (picked: File) => run(async () => {
    copy.hide()
    setFile(picked)
    setSeen(null)
    setOptions(defaults)
    setDone(null)
    task.reset()
    const found = await look(picked, null, defaults)
    // Unknown headings: the language model works out what they mean.
    if (!found.certain && !noUnit(found) && found.kind !== 'pdf' && task.model) await task.ask(picked)
  })
  // The preview has to show exactly what would be saved, so options only count once it has them.
  const change = (part: Partial<Always & More>) => {
    const chosen = { ...options, ...part }
    void run(async () => {
      await look(copy.table ?? file!, seen!.columns, chosen)
      setOptions(chosen)
    })
  }
  const close = () => {
    setFile(null)
    setSeen(null)
    setDone(null)
    setError(null)
    task.reset()
    if (copy.open) void copy.drop(copy.open.id)
  }
  const save = () => run(async () => {
    const source = copy.table ?? file
    if (!source || !seen) return
    const more = query(seen.columns, options)
    more.set('name', copy.open?.found.name ?? file!.name)
    await props.onChange(async () => {
      const saved = await post<{ added: number; known: number }>(`${base}/${address}?${more}`, source)
      await leaveReports(base, kind, copy.open ? copy.open.found.report : cameFrom(file))
      close()
      setDone(t.imports.added(saved.added, saved.known))
    })
  })
  const known = seen ? seen.readings - seen.new - (options.removed === 'skip' ? seen.removed : 0) : 0
  const about = seen && props.about(seen, known, options)
  const fields = seen && props.fields({ seen, options, busy, choose: (part) => change(part as Partial<Always & More>) })
  const asked = seen !== null && ((!seen.certain && !noUnit(seen)) || task.source !== '')
  return (
    <ImportBox kind={kind} onClose={close} title={props.empty ? t[kind].importFirst : t[kind].import} label={t[kind].import} text={t[kind].importText} file={file} seen={seen !== null} busy={busy} testId={page} onChoose={(picked) => void choose(picked)}>
      {busy && file && !seen && <p role="status" className="mt-3">{t.imports.reading}</p>}
      <Message text={error} />
      <Saved text={done} page={`trends/${kind}`} />
      <CopyPart copy={copy} file={file} seen={seen} code={code} busy={busy || task.working} />
      {seen && !copy.running && (
        <div className="mt-4 border-t border-line pt-4">
          <p className="font-semibold">
            {seen.readings > 0 && seen.first && seen.last
              ? <>{t.imports.found(seen.readings, date(seen.first), date(seen.last))} {about?.title}</>
              : copy.open ? t.copied.nothing : noUnit(seen) ? t.imports.noUnit : t.imports.nothing}
          </p>
          {about?.text && <p className="mt-0.5">{about.text}</p>}
          {fields?.early}
          {seen.removed > 0 && (
            <SelectField
              className="mt-3 max-w-[60ch]"
              label={t.imports.removed(seen.removed)}
              value={options.removed}
              disabled={busy}
              onPick={(removed) => change({ removed } as Partial<Always & More>)}
              options={[['skip', t.imports.removedSkip], ['keep', t.imports.removedKeep]]}
            />
          )}
          {task.working && <p role="status" className="mt-2">{task.task?.state === 'no_model' ? t.texts.waits : t.imports.asking}</p>}
          {task.task?.state === 'failed' && !copy.open && !task.source && <p className="mt-2">{reason(t, task.task.error ?? '')}</p>}
          {!copy.open && !task.working && asked && (
            <p className="mt-2">{task.source === 'model' ? t.imports.byModel : seen.kind === 'pdf' ? t.pressure.checkPdf : t.imports.check}</p>
          )}
          {fields?.late}
          {/* Only asked if the file itself does not say it. */}
          {(seen.order === 'either' || options.first) && (
            <SelectField
              className="mt-3 max-w-[320px]"
              label={t.imports.order}
              value={options.first || 'day'}
              disabled={busy}
              onPick={(first) => change({ first } as Partial<Always & More>)}
              options={[['day', t.imports.dayFirst], ['month', t.imports.monthFirst]]}
            />
          )}
          {copy.open ? <CopiedRows copy={copy} seen={seen} busy={busy} /> : (
            <>
              <ColumnTable
                seen={seen}
                roles={props.roles}
                open={asked}
                busy={busy}
                onPick={(columns) => {
                  task.setSource('person')
                  void run(() => look(file!, columns, options))
                }}
              />
              <LeftOut seen={seen} />
            </>
          )}
          <div className="mt-3 flex flex-wrap gap-2.5">
            <Button look="primary" disabled={busy || task.working || seen.new === 0} onClick={() => void save()}>
              {seen.new > 0 ? t.imports.save(seen.new) : t.imports.nothingNew}
            </Button>
            <Button disabled={busy} onClick={close}>{copy.open ? t.copied.discard : t.common.cancel}</Button>
          </div>
        </div>
      )}
    </ImportBox>
  )
}

/** The shared language-model task for unknown table headings. A person can always override it. */
function useColumnTask(
  page: string,
  file: File | null,
  onAnswer: (columns: Columns) => void,
) {
  const { base } = usePerson()
  const { model, refresh, tasks } = useTasks()
  const [asked, setAsked] = useState<string | null>(null)
  const [source, setSource] = useState<'' | 'model' | 'person'>('')
  const ask = async (picked: File) => {
    setAsked(null)
    setSource('')
    const { task } = await post<{ task: string }>(`${base}/${page}/columns`, picked)
    setAsked(task)
    await refresh()
  }
  const task = tasks.find((one) => one.id === asked)
  const working = asked !== null && source === '' && (!task || isActive(task))
  const answer = task?.state === 'done' ? (task.outcome?.columns as Columns | undefined) : undefined
  useEffect(() => {
    if (!answer || !file || source) return
    setSource('model')
    onAnswer(answer)
  }, [answer])
  const reset = () => { setAsked(null); setSource('') }
  return { model, ask, task, working, source, setSource, reset }
}

/** On a wide screen the form stands beside the import and its files.
 *  The preview of a file needs the whole width, so the form goes below it meanwhile. */
export function FormAndImport(props: { form: ReactNode; children: ReactNode }) {
  if (!props.form) return props.children
  return (
    <div className="group grid items-start gap-x-12 *:min-w-0 min-[96rem]:grid-cols-2 has-[[data-preview]]:grid-cols-1">
      <div>{props.form}</div>
      <div className="min-[96rem]:group-has-[[data-preview]]:order-first">{props.children}</div>
    </div>
  )
}

/** The frame of an import, with the button for the file. Takes what was chosen with "Upload report". */
function ImportBox(props: {
  kind: TableKind
  title: string
  label: string
  text: string
  file: File | null
  seen: boolean
  busy: boolean
  testId: string
  onChoose: (file: File) => void
  /** Without a preview, the next file only comes after this. */
  onClose: () => void
  children: ReactNode
}) {
  const { t } = useWords()
  const { person, to } = usePerson()
  const { tables, dropTable } = useUploads()
  const input = useRef<HTMLInputElement>(null)
  const box = useRef<HTMLElement>(null)
  const { kind, file, busy, onChoose } = props
  const mine = tables.filter((one) => one.personId === person.id)
  // Several files come one after the other.
  const next = mine.find((one) => one.kind === kind)
  const otherTables = mine.filter((one) => one.kind !== kind)
  const otherKinds = [...new Set(otherTables.map((one) => one.kind))]
  const others = otherTables.length
  useEffect(() => {
    if (!next || file || busy) return
    dropTable(next.id)
    box.current?.scrollIntoView({ block: 'start' })
    onChoose(next.file)
  }, [next, file, busy])
  return (
    <section ref={box} aria-label={props.label} data-preview={props.file ? '' : undefined} className="mt-7 rounded-lg border border-edge px-5 py-4.5">
      <h2 className="text-[17px] font-semibold">{props.title}</h2>
      <p className="mt-0.5 max-w-[72ch] text-quiet">{props.text}</p>
      <div className="mt-3 flex flex-wrap items-center gap-x-5 gap-y-2">
        <Button look={props.seen ? 'normal' : 'primary'} disabled={props.busy} onClick={() => input.current?.click()}>
          {props.seen ? t.imports.another : t.imports.choose}
        </Button>
        {props.file && <span className="min-w-0 break-words text-quiet">{props.file.name}</span>}
        <input
          ref={input}
          // No `accept`: some systems would gray out CSV files. The server looks at the content.
          type="file"
          hidden
          data-testid={props.testId}
          onChange={(event) => {
            const picked = event.target.files?.[0]
            event.target.value = ''
            if (picked) props.onChoose(picked)
          }}
        />
      </div>
      {props.children}
      {next && file && !props.seen && !busy && <Button className="mt-3" onClick={props.onClose}>{t.imports.nextFile}</Button>}
      {others > 0 && (
        <p className="mt-3 flex flex-wrap items-center gap-x-5">
          {t.imports.waiting(others)}
          {otherKinds.map((other) => (
            <LinkButton key={other} to={to(`results/${other}`)}>{t[other].import}</LinkButton>
          ))}
        </p>
      )}
    </section>
  )
}

/** The first rows of the file. A person can say what each column holds. */
function ColumnTable(props: {
  seen: ImportPreview<string>
  roles: (readonly [string, string])[]
  open: boolean
  busy: boolean
  onPick: (columns: Columns) => void
}) {
  const { t } = useWords()
  const { seen } = props
  const width = Math.max(seen.headings.length, ...seen.rows.map((one) => one.length))
  const columns = seen.columns.slice(0, width)
  const heading = (index: number) => seen.headings[index] || t.imports.column(index + 1)
  return (
    <details className="mt-2" open={props.open}>
      <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{t.imports.columnsTitle}</summary>
      <div tabIndex={0} role="region" aria-label={t.imports.columnsTitle} className="overflow-x-auto outline-offset-2 focus-visible:outline-2 focus-visible:outline-accent">
        <table className="text-left tabular-nums">
          <thead>
            <tr>
              {columns.map((role, index) => (
                <th key={index} scope="col" className="min-w-[132px] py-1.5 pr-3 align-bottom font-medium">
                  <span className="mb-1 block text-[13px] break-words text-quiet">{heading(index)}</span>
                  <select
                    aria-label={t.imports.holds(heading(index))}
                    className="field"
                    value={role ?? ''}
                    disabled={props.busy}
                    onChange={(event) => props.onPick(seen.columns.map((one, place) =>
                      place === index ? event.target.value : one))}
                  >
                    {props.roles.map(([one, name]) => <option key={one} value={one}>{name}</option>)}
                  </select>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {seen.rows.map((row, index) => (
              <tr key={index} className="border-b border-line">
                {columns.map((_role, place) => <td key={place} className="py-1.5 pr-3">{row[place] ?? ''}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  )
}

/** Rows and sheets that are not imported, and why. */
function LeftOut(props: { seen: ImportPreview<string> }) {
  const { t } = useWords()
  const { seen } = props
  return (
    <>
      {seen.problem_count > 0 && (
        <details>
          <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{t.imports.problems(seen.problem_count)}</summary>
          <ul className="text-[13px]">
            {seen.problems.map((one) => (
              <li key={`${one.sheet}${one.row}${one.text}`} className="border-b border-line py-1.5 break-words">
                {t.imports.row(one.row, one.sheet)}: {t.imports.problem[one.code]} <span className="text-quiet">{one.text}</span>
              </li>
            ))}
          </ul>
        </details>
      )}
      {seen.skipped.length > 0 && <p className="mt-1 text-[13px] text-quiet">{t.imports.skipped(seen.skipped.join(', '))}</p>}
    </>
  )
}

/** The form for a single reading: day, time and note, with the fields of its kind between them. */
export function ReadingForm(props: {
  address: string
  text: string
  /** What the fields between hold. */
  body: Record<string, unknown>
  children: ReactNode
  /** Only asked as long as there is no time. */
  untimed?: ReactNode
  /** Where the course of this reading is. */
  trend: string
  onSaved: () => void
  onChange: Changed
}) {
  const { t } = useWords()
  const { base } = usePerson()
  const { busy, error, run } = useAction()
  const [day, setDay] = useState(today())
  const [time, setTime] = useState('')
  const [note, setNote] = useState('')
  const [saved, setSaved] = useState<string | null>(null)
  const send = () => run(async () => {
    setSaved(null)
    await props.onChange(() => post(`${base}/${props.address}`, { day, time: time || null, note, ...props.body }))
    props.onSaved()
    setNote('')
    setSaved(props.trend)
  })
  return (
    <Section title={t.imports.manual}>
      <p className="max-w-[72ch] text-[13px] text-quiet">{props.text}</p>
      <form className={`${FORM} max-w-[720px]`} onSubmit={onSubmit(() => void send())}>
        <TextField label={t.imports.day} type="date" required max={today()} value={day} onChange={(event) => setDay(event.target.value)} />
        <TextField label={t.imports.time} type="time" value={time} onChange={(event) => setTime(event.target.value)} />
        {!time && props.untimed}
        {props.children}
        <TextField className="col-span-full" label={t.values.note} maxLength={200} value={note} onChange={(event) => setNote(event.target.value)} />
        <div className="col-span-full grid gap-3">
          <Message text={error} />
          <Saved text={saved && t.imports.saved} page={saved ?? ''} />
          <div><Button type="submit" look="primary" disabled={busy}>{t.common.save}</Button></div>
        </div>
      </form>
    </Section>
  )
}

/** The same with one value and its unit. `more`: what else is saved, with its field. */
export function Manual<Unit extends string>(props: {
  kind: 'glucose' | 'weight'
  units: readonly Unit[]
  /** Chosen at first. */
  unit: Unit
  more?: Record<string, string>
  children?: ReactNode
  trend: string
  onChange: Changed
}) {
  const { t } = useWords()
  const [value, setValue] = useState('')
  const [unit, setUnit] = useState(props.unit)
  return (
    <ReadingForm address={props.kind} text={t[props.kind].manualText} trend={props.trend} body={{ value, unit, ...props.more }} onSaved={() => setValue('')} onChange={props.onChange}>
      {props.children}
      <TextField label={t.values.value} required maxLength={200} value={value} onChange={(event) => setValue(event.target.value)} />
      <SelectField label={t.values.unit} value={unit} onPick={setUnit} options={props.units.map((one) => [one, one] as const)} />
    </ReadingForm>
  )
}

/** `page` is the part of the address: readings, glucose or weight. */
export function Files(props: { page: string; files: ImportedFile[]; onChange: Changed }) {
  const { t, day, dateTime } = useWords()
  const { base, canEdit } = usePerson()
  const { busy, error, setError, run } = useAction()
  const [going, setGoing] = useState<ImportedFile | null>(null)
  return (
    <Section title={t.imports.files}>
      <ul>
        {props.files.map((one) => (
          <Row
            key={one.id}
            title={one.name}
            detail={[
              one.first && one.last ? t.imports.fileSpan(one.readings, day(one.first), day(one.last)) : t.imports.fileEmpty,
              t.imports.importedBy(dateTime(one.at), one.by),
            ].join(' · ')}
          >
            {canEdit && <Button look="remove" aria-label={`${t.common.remove}: ${one.name}`} onClick={() => { setError(null); setGoing(one) }}>{t.common.remove}</Button>}
          </Row>
        ))}
      </ul>
      {going && (
        <FormDialog
          open
          danger
          onClose={() => setGoing(null)}
          title={t.imports.removeFile}
          text={t.imports.removeText(going.name, going.readings)}
          button={t.common.remove}
          busy={busy}
          error={error}
          onSubmit={async () => {
            if (await run(() => props.onChange(() => remove(`${base}/${props.page}/files/${going.id}`)))) setGoing(null)
          }}
        />
      )}
    </Section>
  )
}

/** All single readings, loaded when somebody opens them. `show`: title, details and a name. */
export function SingleReadings<T extends { id: number }>(props: {
  page: string
  count: number
  onChange: Changed
  show: (one: T) => { title: ReactNode; detail: (string | false | null)[]; name: string }
}) {
  const { t } = useWords()
  const { base, canEdit } = usePerson()
  const { busy, error, run } = useAction()
  const [rows, setRows] = useState<T[]>([])
  const [more, setMore] = useState(true)
  const load = () =>
    run(async () => {
      const found = await get<{ readings: T[]; more: boolean }>(`${base}/${props.page}/list?skip=${rows.length}`)
      setRows((now) => [...now, ...found.readings])
      setMore(found.more)
    })
  const drop = (one: T) =>
    run(async () => {
      await props.onChange(() => remove(`${base}/${props.page}/${one.id}`))
      // The list stays open, so that the next one can be deleted as well.
      setRows((now) => now.filter((other) => other.id !== one.id))
    })
  return (
    <details className="mt-5" onToggle={(event) => { if (event.currentTarget.open && !rows.length) void load() }}>
      <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{t.imports.single(props.count)}</summary>
      <ul>
        {rows.map((one) => {
          const { title, detail, name } = props.show(one)
          return (
            <Row key={one.id} title={title} detail={detail.filter(Boolean).join(' · ')}>
              {canEdit && <Button look="remove" disabled={busy} aria-label={`${t.results.delete}: ${name}`} onClick={() => drop(one)}>{t.results.delete}</Button>}
            </Row>
          )
        })}
      </ul>
      <Message text={error} />
      {more && rows.length > 0 && <Button className="mt-3" disabled={busy} onClick={load}>{t.imports.more}</Button>}
    </details>
  )
}
