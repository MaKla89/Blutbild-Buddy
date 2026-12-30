/** Readings that the language model copied from a photo or a file the rules cannot read. */
import { useEffect, useState } from 'react'
import { get, type Copied, type CopiedRow, type ImportPreview, isActive, post, remove } from '../api'
import { cameFrom, type TableKind, usePerson, useTasks } from '../data'
import { reason, useWords } from '../i18n'
import {
  Button, FormDialog, Message, Notice, SelectField, TextField, useAction,
} from '../ui'

export type Table = { rows: string[][] }
type Cells = Record<string, string>
type Checked = CopiedRow & { use: boolean }

/** What a row consists of: its name, what the rules call it, and a heading that they know. */
const FIELDS: Record<TableKind, [string, string, string][]> = {
  pressure: [
    ['day', 'date', 'Date'], ['time', 'time', 'Time'], ['systolic', 'systolic', 'Systolic'],
    ['diastolic', 'diastolic', 'Diastolic'], ['pulse', 'pulse', 'Pulse'],
    ['irregular', 'irregular', 'Irregular'], ['note', 'note', 'Note'],
  ],
  glucose: [
    ['day', 'date', 'Date'], ['time', 'time', 'Time'], ['value', 'value', 'Glucose'],
    ['unit', 'unit', 'Unit'], ['context', 'context', 'Context'], ['note', 'note', 'Note'],
  ],
  weight: [
    ['day', 'date', 'Date'], ['time', 'time', 'Time'], ['value', 'value', 'Weight'],
    ['unit', 'unit', 'Unit'], ['note', 'note', 'Note'],
  ],
}
const UNITS: Partial<Record<TableKind, string[]>> = { glucose: ['mmol/l', 'mg/dl'], weight: ['kg', 'lb'] }
const SHOWN = 100

const hasYear = (day: string) => /\d{4}|\d{1,2}\s?[./-]\s?\d{1,2}\s?[./-]\s?\d{2}(?!\d)/.test(day)
/** Handwritten lists often leave out the year. */
function withYear(day: string, year: string) {
  if (!day || !year || hasYear(day)) return day
  const plain = day.trim().replace(/[./-]$/, '')
  const sign = plain.match(/\d\s?([./-])\s?\d{1,2}$/)?.[1]
  return `${plain}${sign ?? ' '}${year}`
}

function tableOf(kind: TableKind, rows: Checked[], year: string): Table {
  const fields = FIELDS[kind]
  return {
    rows: [
      fields.map(([, , heading]) => heading),
      ...rows.filter((one) => one.use).map(({ cells }) => fields.map(([name]) =>
        name === 'day' ? withYear(cells.day ?? '', year) : (cells[name] ?? ''))),
    ],
  }
}

export type Copy = ReturnType<typeof useCopy>

/** `onTable` shows the preview of these rows, and says whether that worked. */
export function useCopy(kind: TableKind, onTable: (table: Table) => Promise<boolean>) {
  const { base, person } = usePerson()
  const { model, refresh, tasks } = useTasks()
  const [asked, setAsked] = useState<string | null>(null)
  const [open, setOpen] = useState<{ id: string; found: Copied; rows: Checked[]; year: string } | null>(null)
  // Also those from before, if somebody looked at another page in the meantime.
  const mine = tasks.filter((one) => one.kind === 'readings' && one.person_id === person.id)
  const running = mine.find((one) => isActive(one) && one.outcome?.table === kind)
  const done = mine.find((one) => one.state === 'done' && one.outcome?.table === kind)
  const failed = mine.find((one) => one.id === asked && one.state === 'failed')
  const change = async (rows: Checked[], year: string, from = open) => {
    // The preview has to show exactly what would be saved, so a change only counts once it has it.
    if (from && await onTable(tableOf(kind, rows, year))) setOpen({ ...from, rows, year })
  }
  const show = async (id: string) => {
    const found = await get<Copied>(`${base}/tables/copy/${id}`)
    await change(found.rows.map((one) => ({ ...one, use: !one.doubts.length })), '', { id, found, rows: [], year: '' })
  }
  return {
    kind, model, running, done, failed, asked, open, change, show,
    table: open && tableOf(kind, open.rows, open.year),
    columns: FIELDS[kind].map(([, role]) => role),
    start: async (file: File) => {
      const more = new URLSearchParams({ table: kind, name: file.name, report: cameFrom(file) ?? '' })
      const { task } = await post<{ task: string }>(`${base}/tables/copy?${more}`, file)
      setAsked(task)
      await refresh()
    },
    /** It waits on the server until somebody opens it again. */
    hide: () => { setAsked(null); setOpen(null) },
    /** Saved, not wanted, or stopped. */
    drop: async (id: string) => {
      setAsked(null)
      setOpen(null)
      await remove(`${base}/tables/copy/${id}`).catch(() => null)
      await refresh()
    },
  }
}

/** Refusals after which the language model may still be able to read the file. */
const READABLE = ['sheet_unknown', 'sheet_picture', 'sheet_no_text', 'file_too_large']

/** Everything around the reading by the language model, before its rows are shown. */
export function CopyPart(props: {
  copy: Copy
  file: File | null
  seen: ImportPreview<string> | null
  /** Why the file could not be read as a table. */
  code: string | null
  /** The language model still looks at the columns, or something is loading. */
  busy: boolean
}) {
  const { t } = useWords()
  const { copy, file, seen } = props
  const { busy, error, run } = useAction()
  const { running, done } = copy
  useEffect(() => {
    if (done && done.id === copy.asked && !copy.open) void run(() => copy.show(done.id))
  }, [done?.id])
  if (copy.open) return null
  if (running)
    return (
      <Notice className="mt-3">
        <p role="status">
          {running.state === 'no_model' ? t.texts.waits : t.copied.working}
          {(running.total ?? 0) > 1 && running.state === 'running' && ` ${t.copied.progress(running.done, running.total!)}`}
        </p>
        <p className="text-[13px] text-quiet">{t.copied.leave}</p>
        <Button look="link" disabled={busy || running.stop} onClick={() => run(() => copy.drop(running.id))}>
          {running.stop ? t.tasks.stopping : t.tasks.stop}
        </Button>
      </Notice>
    )
  const offer = file !== null && !props.busy
    && (seen ? !seen.certain || !seen.readings || seen.problem_count > 0 : READABLE.includes(props.code ?? ''))
  return (
    <>
      <Message text={error} />
      {copy.failed && <p className="mt-2">{reason(t, copy.failed.error ?? '')}</p>}
      {done && !file && (
        <Notice className="mt-3">
          <p>{t.copied.ready(Number(done.outcome?.count ?? 0))}</p>
          <div className="flex flex-wrap gap-x-5">
            <Button look="link" disabled={busy} onClick={() => run(() => copy.show(done.id))}>{t.copied.check}</Button>
            <Button look="link" disabled={busy} onClick={() => run(() => copy.drop(done.id))}>{t.copied.discard}</Button>
          </div>
        </Notice>
      )}
      {offer && (
        <Notice className="mt-3">
          <p className="max-w-[68ch]">{copy.model ? seen ? t.copied.offerTable : t.copied.offer : t.copied.noModel}</p>
          {copy.model && (
            <Button className="mt-2.5" disabled={busy} onClick={() => run(() => copy.start(file))}>{t.copied.start}</Button>
          )}
        </Notice>
      )}
    </>
  )
}

/** Every row beside the photo, or with the line that it comes from. */
export function CopiedRows(props: { copy: Copy; seen: ImportPreview<string>; busy: boolean }) {
  const { t } = useWords()
  const { copy, seen, busy } = props
  const [editing, setEditing] = useState<number | null>(null)
  const [shown, setShown] = useState(SHOWN)
  const { found, rows, year } = copy.open!
  const used = rows.flatMap((one, index) => (one.use ? [index] : []))
  // The rules count the row with the headings as well.
  const problems = new Map(seen.problems.map((one) => [used[one.row - 2], t.imports.problem[one.code]]))
  // Rows without any number are not even counted by the rules.
  for (const index of used) {
    const { cells } = rows[index]!
    const values = copy.kind === 'pressure' ? [cells.systolic, cells.diastolic] : [cells.value]
    if (!problems.has(index) && values.some((one) => !/\d/.test(one ?? ''))) problems.set(index, t.imports.problem.numbers)
  }
  const set = (index: number, part: Partial<Checked>) =>
    copy.change(rows.map((one, place) => (place === index ? { ...one, ...part } : one)), year)
  const doubtful = rows.filter((one) => one.doubts.length).length
  const open = rows.filter((one) => one.doubts.length && !one.use).length
  let order = rows.map((_one, index) => index)
  if (rows.length > SHOWN) {
    // In a long list, nobody should have to look for what needs a decision.
    const first = (index: number) => rows[index]!.doubts.length > 0 || problems.has(index)
    order = [...order.filter(first), ...order.filter((one) => !first(one))]
  }
  const list = (indexes: number[]) => (
    <ul className="min-w-0 flex-[1_1_min(360px,100%)]">
      {indexes.map((index) => (
        <OneRow
          key={index} kind={copy.kind} row={rows[index]!} year={year} problem={problems.get(index)} busy={busy}
          onUse={(use) => set(index, { use })} onEdit={() => setEditing(index)}
        />
      ))}
    </ul>
  )
  return (
    <div className="mt-4">
      <p className="max-w-[72ch]">{found.pages ? t.copied.compare : t.copied.compareText}</p>
      {doubtful > 0 && <p className="mt-1.5 max-w-[72ch] font-semibold">{t.copied.doubtful(doubtful, open)}</p>}
      {rows.some((one) => one.cells.day && !hasYear(one.cells.day)) && (
        <Year value={year} busy={busy} onPick={(picked) => void copy.change(rows, picked)} />
      )}
      {found.pages > 0 ? Array.from({ length: found.pages }, (_one, place) => place + 1).map((page) => (
        <div key={page} className="mt-3 flex flex-wrap items-start gap-x-7 gap-y-3">
          <Picture id={copy.open!.id} page={page} pages={found.pages} />
          {list(rows.flatMap((one, index) => (one.page === page ? [index] : [])))}
        </div>
      )) : <div className="mt-2">{list(order.slice(0, shown))}</div>}
      {!found.pages && shown < rows.length && (
        <Button className="mt-3" onClick={() => setShown(shown + SHOWN)}>{t.imports.more}</Button>
      )}
      {found.left_count > 0 && (
        <details className="mt-2">
          <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{t.copied.left(found.left_count)}</summary>
          <ul className="text-[13px]">
            {found.left.map((one) => (
              <li key={one.line} className="border-b border-line py-1.5 break-words">{t.imports.row(one.line, '')}: <span className="text-quiet">{one.text}</span></li>
            ))}
          </ul>
        </details>
      )}
      {editing !== null && (
        <Edit
          kind={copy.kind} row={rows[editing]!} busy={busy} onClose={() => setEditing(null)}
          onSave={async (cells) => {
            await set(editing, { cells, doubts: [], other: null, use: true })
            setEditing(null)
          }}
        />
      )}
    </div>
  )
}

function useShow(kind: TableKind) {
  const { t } = useWords()
  return (cells: Cells) => {
    const value = kind === 'pressure'
      ? `${cells.systolic || '?'}/${cells.diastolic || '?'}${cells.pulse ? `, ${t.pressure.pulse} ${cells.pulse}` : ''}`
      : `${cells.value || '?'} ${cells.unit ?? ''}`.trim()
    const time = cells.time === 'morning' || cells.time === 'evening' ? t.pressure.parts[cells.time] : cells.time
    const context = cells.context && t.glucose.contexts[cells.context as keyof typeof t.glucose.contexts]
    return {
      value, when: [cells.day || t.copied.noDay, time].filter(Boolean).join(', '),
      more: [context, cells.irregular && t.pressure.irregularShort, cells.note].filter(Boolean).join(' · '),
    }
  }
}

function OneRow(props: {
  kind: TableKind; row: Checked; year: string; problem?: string; busy: boolean
  onUse: (use: boolean) => void; onEdit: () => void
}) {
  const { t } = useWords()
  const { row, problem } = props
  const show = useShow(props.kind)
  const cells = { ...row.cells, day: withYear(row.cells.day ?? '', props.year) }
  const { value, when, more } = show(cells)
  const other = row.other && show(row.other)
  return (
    <li className="flex items-start justify-between gap-x-4 border-b border-line py-1.5">
      <label className="flex min-h-11 min-w-0 flex-1 cursor-pointer items-start gap-3 py-1.5">
        <input type="checkbox" className="mt-1 size-4.5 shrink-0 accent-[var(--ac)]" checked={row.use} disabled={props.busy} onChange={(event) => props.onUse(event.target.checked)} />
        <span className="min-w-0 break-words">
          <span className="tabular-nums">{when}: <span className="font-semibold">{value}</span></span>
          {more && <span className="block text-[13px] text-quiet">{more}</span>}
          {row.source && <span className="block text-[13px] text-quiet">{t.imports.row(row.line, '')}: {row.source}</span>}
          {row.doubts.map((one) => (
            <span key={one} className="block text-[13px]">
              {one === 'differs' && other ? t.copied.differs([other.when, other.value, other.more].filter(Boolean).join(', ')) : t.copied.doubts[one]}
            </span>
          ))}
          {row.use && problem && <span className="block text-[13px] text-bad">{t.copied.leftOut} {problem}</span>}
        </span>
      </label>
      <Button look="link" disabled={props.busy} aria-label={`${t.copied.edit}: ${when}, ${value}`} onClick={props.onEdit}>{t.copied.edit}</Button>
    </li>
  )
}

function Year(props: { value: string; busy: boolean; onPick: (year: string) => void }) {
  const { t } = useWords()
  const [text, setText] = useState(props.value)
  return (
    <TextField
      className="mt-3 max-w-[320px]" label={t.copied.year} help={t.copied.yearHelp} inputMode="numeric" maxLength={4}
      value={text} disabled={props.busy}
      onChange={(event) => {
        setText(event.target.value)
        if (/^(19|20)\d\d$/.test(event.target.value)) props.onPick(event.target.value)
      }}
    />
  )
}

function Picture(props: { id: string; page: number; pages: number }) {
  const { t } = useWords()
  const { base } = usePerson()
  const [large, setLarge] = useState(false)
  return (
    <div className="min-w-0 flex-[1_1_min(360px,100%)] lg:sticky lg:top-14">
      <div tabIndex={0} role="region" aria-label={t.review.pageOf(props.page, props.pages)} className="max-h-[45dvh] overflow-auto rounded bg-white outline-offset-2 focus-visible:outline-2 focus-visible:outline-accent lg:max-h-[78dvh]">
        <img
          src={`/api${base}/tables/copy/${props.id}/pages/${props.page}`}
          alt={t.copied.picture}
          className={`block h-auto ${large ? 'w-[200%] max-w-none' : 'w-full'}`}
        />
      </div>
      <Button look="link" aria-pressed={large} onClick={() => setLarge(!large)}>{large ? t.review.smaller : t.review.larger}</Button>
    </div>
  )
}

function Edit(props: {
  kind: TableKind; row: Checked; busy: boolean
  onClose: () => void; onSave: (cells: Cells) => Promise<void>
}) {
  const { t } = useWords()
  const { kind } = props
  const [cells, setCells] = useState(props.row.cells)
  const set = (name: string) => (value: string) => setCells((now) => ({ ...now, [name]: value }))
  const names: Cells = t[kind].roles
  const part = cells.time === 'morning' || cells.time === 'evening' ? cells.time : ''
  const text = (name: string, more = {}) => (
    <TextField key={name} label={names[name]!} maxLength={name === 'note' ? 200 : 40} value={cells[name] ?? ''} onChange={(event) => set(name)(event.target.value)} {...more} />
  )
  const units = UNITS[kind] ?? []
  return (
    <FormDialog open onClose={props.onClose} title={t.copied.editTitle} text={props.row.source || undefined} button={t.copied.apply} busy={props.busy} error={null} onSubmit={() => void props.onSave(cells)}>
      <TextField label={names.date!} help={t.copied.dayHelp} required maxLength={60} value={cells.day ?? ''} onChange={(event) => set('day')(event.target.value)} />
      <TextField label={names.time!} type="time" value={part ? '' : (cells.time ?? '')} onChange={(event) => set('time')(event.target.value)} />
      {kind === 'pressure' && (part || !cells.time) && (
        <SelectField label={t.copied.part} value={part} onPick={set('time')} options={[['', '–'], ['morning', t.pressure.parts.morning], ['evening', t.pressure.parts.evening]]} />
      )}
      {kind === 'pressure'
        ? [text('systolic', { required: true }), text('diastolic', { required: true }), text('pulse')]
        : text('value', { required: true })}
      {units.length > 0 && (
        <SelectField label={names.unit!} value={cells.unit ?? ''} onPick={set('unit')} options={[...new Set(['', ...units, cells.unit ?? ''])].map((one) => [one, one || '–'] as const)} />
      )}
      {kind === 'glucose' && (
        <SelectField label={names.context!} value={cells.context ?? ''} onPick={set('context')} options={[['', '–'], ...Object.entries(t.glucose.contexts)]} />
      )}
      {kind === 'pressure' && (
        <label className="flex min-h-11 items-center gap-3">
          <input type="checkbox" className="size-4.5 accent-[var(--ac)]" checked={cells.irregular === 'yes'} onChange={(event) => set('irregular')(event.target.checked ? 'yes' : '')} />
          {names.irregular}
        </label>
      )}
      {text('note')}
    </FormDialog>
  )
}
