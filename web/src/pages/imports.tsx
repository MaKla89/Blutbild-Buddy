/** What the imports of blood pressure, blood glucose and weight from home have in common. */
import { type ReactNode, useEffect, useRef, useState } from 'react'
import { get, isActive, type ImportedFile, type ImportPreview, post, remove } from '../api'
import { type TableKind, usePerson, useTasks, useUploads } from '../data'
import { useWords } from '../i18n'
import { Button, FormDialog, LinkButton, Message, Row, Section, SelectField, useAction } from '../ui'

export type First = '' | 'day' | 'month'
export type Again = 'skip' | 'keep'
/** Does the work and loads everything again. */
export type Changed = (work: () => Promise<unknown>) => Promise<void>

/** The shared language-model task for unknown table headings. A person can always override it. */
export function useColumnTask(
  page: 'readings' | 'glucose' | 'weight',
  file: File | null,
  onAnswer: (columns: (string | null)[]) => void,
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
  const answer = task?.state === 'done' ? (task.outcome?.columns as (string | null)[] | undefined) : undefined
  useEffect(() => {
    if (!answer || !file || source) return
    setSource('model')
    onAnswer(answer)
  }, [answer])
  const reset = () => { setAsked(null); setSource('') }
  return { model, ask, task, working, source, setSource, reset }
}

/** The frame of an import, with the button for the file. Takes what was chosen with "Upload report". */
export function ImportBox(props: {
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
    <section ref={box} aria-label={props.label} className="mt-7 rounded-lg border border-edge px-5 py-4.5">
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

/** Readings that somebody deleted here before. */
export function RemovedBefore(props: { count: number; value: Again; busy: boolean; onPick: (value: Again) => void }) {
  const { t } = useWords()
  if (!props.count) return null
  return (
    <SelectField
      className="mt-3 max-w-[60ch]"
      label={t.imports.removed(props.count)}
      value={props.value}
      disabled={props.busy}
      onPick={props.onPick}
      options={[['skip', t.imports.removedSkip], ['keep', t.imports.removedKeep]]}
    />
  )
}

/** Only asked if the file itself does not say it. */
export function DayOrder(props: { seen: ImportPreview<string>; value: First; busy: boolean; onPick: (value: First) => void }) {
  const { t } = useWords()
  if (props.seen.order !== 'either' && !props.value) return null
  return (
    <SelectField
      className="mt-3 max-w-[320px]"
      label={t.imports.order}
      value={props.value || 'day'}
      disabled={props.busy}
      onPick={props.onPick}
      options={[['day', t.imports.dayFirst], ['month', t.imports.monthFirst]]}
    />
  )
}

/** The first rows of the file. A person can say what each column holds. */
export function Columns<Role extends string>(props: {
  seen: ImportPreview<Role>
  roles: (readonly [Role, string])[]
  open: boolean
  busy: boolean
  onPick: (columns: (Role | null)[]) => void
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
                      place === index ? (event.target.value as Role) : one))}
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
export function LeftOut(props: { seen: ImportPreview<string> }) {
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

export function SaveImport(props: { cancel?: string; count: number; busy: boolean; waiting?: boolean; onSave: () => void; onClose: () => void }) {
  const { t } = useWords()
  return (
    <div className="mt-3 flex flex-wrap gap-2.5">
      <Button look="primary" disabled={props.busy || props.waiting || props.count === 0} onClick={props.onSave}>
        {props.count > 0 ? t.imports.save(props.count) : t.imports.nothingNew}
      </Button>
      <Button disabled={props.busy} onClick={props.onClose}>{props.cancel ?? t.common.cancel}</Button>
    </div>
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
            {canEdit && <Button look="link" aria-label={`${t.common.remove}: ${one.name}`} onClick={() => { setError(null); setGoing(one) }}>{t.common.remove}</Button>}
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
              {canEdit && <Button look="link" disabled={busy} aria-label={`${t.results.delete}: ${name}`} onClick={() => drop(one)}>{t.results.delete}</Button>}
            </Row>
          )
        })}
      </ul>
      <Message text={error} />
      {more && rows.length > 0 && <Button className="mt-3" disabled={busy} onClick={load}>{t.imports.more}</Button>}
    </details>
  )
}
