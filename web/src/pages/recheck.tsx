import { useEffect, useMemo, useRef, useState } from 'react'
import { Navigate } from 'react-router'
import { isActive, post, put, type Task } from '../api'
import { useLoad, usePerson, useTasks } from '../data'
import { reason, useWords } from '../i18n'
import { Button, LinkButton, Message, onSubmit, PageTitle, TextField, useAction } from '../ui'
import { CorrectValue, Cutout, FormButtons, type Place, TWO, usePlaces, WholePage } from './ai-list'
import { reportName } from './reports'
import { Doubts, FORM, ResultFields, type ResultText, useSave } from './result-form'
import { today } from './risks'

type Texts = { value: string; unit: string; range: string }
type Found = {
  key: string
  report_id: string
  page: number
  column: string
  name: string
  marker: string | null
  results: string[]
  /** Whether two of three readings agree, or the text of the PDF says the same. */
  sure: boolean
} & (
  | { kind: 'differs'; saved: Texts; read: Texts; other: Texts | null }
  | { kind: 'not_found'; saved: Texts; read: null; other: null }
  | { kind: 'missed'; read: Texts; other: Texts | null; undated: boolean; content: ResultText & { date: string | null; time: string | null } }
  | { kind: 'day'; was: string; day: string }
)
type State = {
  task: Task | null
  reports: number
  due: number
  /** Reports with pages that the model could not read. */
  unread: string[]
  last: string | null
  values: number
  in_review: number
  without_report: number
  items: Found[]
}
type Outcome = 'accepted' | 'added' | 'kept' | 'corrected' | 'unused' | 'not_added'

export function useRecheck() {
  const { base, everything } = usePerson()
  const found = useLoad<State>(`${base}/recheck`)
  // Loaded again after every task, and after every answer or correction.
  const seen = useRef(everything)
  useEffect(() => {
    if (seen.current === everything) return
    seen.current = everything
    void found.reload()
  }, [everything, found.reload])
  return found
}

/** Starts the check, shows how far it is, and leads to what it has found. */
export function RecheckBox(props: { check: ReturnType<typeof useRecheck> }) {
  const { t, date, dateTime, problem } = useWords()
  const { canEdit, base, person, reports, to } = usePerson()
  const { tasks, model, refresh } = useTasks()
  const { busy, error, run } = useAction()
  const { data, reload, error: missing } = props.check
  if (!data) return missing ? <p role="alert" className="mb-6">{problem(missing)}</p> : null
  const mine = tasks.find((one) => one.kind === 'recheck' && one.id === data.task?.id)
  const task = mine ?? data.task
  const running = task && isActive(task) ? task : null
  // Only the last one says something about now.
  const last = tasks.find((one) => one.kind === 'recheck' && one.person_id === person.id)
  const start = (all: boolean) => run(async () => {
    await post(`${base}/recheck`, { all })
    await Promise.all([refresh(), reload()])
  })
  const then = async () => void (await Promise.all([refresh(), reload()]))
  const total = running?.total ?? 0
  const left = [
    data.in_review > 0 && t.recheck.inReview(data.in_review),
    data.without_report > 0 && t.recheck.withoutReport(data.without_report),
  ].filter(Boolean)
  const unread = reports.filter((one) => data.unread.includes(one.id))
  return (
    <section aria-labelledby="recheck" className="mb-6 rounded-lg border border-line px-5 py-4">
      <h2 id="recheck" className="text-[17px] font-semibold">{t.recheck.title}</h2>
      <p className="mt-1 max-w-[72ch] text-quiet">{t.recheck.short}</p>
      <details className="max-w-[72ch] text-quiet">
        <summary className="min-h-11 w-fit cursor-pointer content-center text-[13px]">{t.review.ai.how}</summary>
        <p>{t.recheck.how}</p>
      </details>
      {data.items.length > 0 && (
        <div className="mt-2 mb-3 flex flex-wrap items-center justify-between gap-x-6 gap-y-2 rounded-lg bg-surface px-4 py-2.5">
          <p className="font-semibold">{t.recheck.found(data.items.length)}</p>
          <LinkButton look={running ? 'normal' : 'primary'} to={to('results/compared')}>{t.recheck.look}</LinkButton>
        </div>
      )}
      {running ? (
        <>
          <p role="status" className="mt-1">
            {running.state === 'no_model'
              ? `${reason(t, running.error ?? 'unreachable')} ${running.next_try_at ? t.tasks.nextTry(dateTime(running.next_try_at)) : ''}`
              : running.state === 'waiting' && !running.done ? t.reports.waits
              : t.recheck.page(Math.min(running.done + 1, total), total)}
          </p>
          <div className="mt-2.5 h-1 overflow-hidden rounded bg-line" aria-hidden="true">
            <div className="h-full bg-text" style={{ width: `${total ? (running.done / total) * 100 : 0}%` }} />
          </div>
          <Message text={error} />
          {canEdit && mine && (
            <div className="mt-1 flex flex-wrap gap-x-5">
              {running.state === 'no_model' && running.error !== 'not_configured' && (
                <Button look="link" disabled={busy} onClick={() => run(() => post('/tasks/try').then(then))}>{t.tasks.tryNow}</Button>
              )}
              <Button look="link" disabled={busy || running.stop} onClick={() => run(() => post(`/tasks/${running.id}/stop`).then(then))}>
                {running.stop ? t.tasks.stopping : t.tasks.stop}
              </Button>
            </div>
          )}
        </>
      ) : (
        <>
          <p role="status">
            {data.reports === 0 ? t.recheck.nothing
              : data.due === 0 ? t.recheck.allDone(data.values, date(data.last!.slice(0, 10)))
              : data.last ? t.recheck.someDue(data.due, data.reports) : t.recheck.allDue(data.reports)}
          </p>
          {last?.state === 'failed' && last.error && <p className="mt-1 text-bad">{reason(t, last.error)}</p>}
          {unread.length > 0 && <p className="mt-1">{t.recheck.unread(unread.map((one) => reportName(one, date)))}</p>}
          <Message text={error} />
          {canEdit && data.reports > 0 && (
            <div className="mt-3 flex flex-wrap gap-2.5">
              {data.due > 0 && (
                <Button look={data.items.length ? undefined : 'primary'} disabled={busy || !model} onClick={() => start(false)}>
                  {data.due < data.reports ? t.recheck.startDue(data.due) : t.recheck.startAll}
                </Button>
              )}
              {data.due < data.reports && <Button disabled={busy || !model} onClick={() => start(true)}>{t.recheck.again}</Button>}
            </div>
          )}
          {canEdit && !model && data.reports > 0 && <p className="mt-1.5 text-[13px]">{t.recheck.noModel}</p>}
        </>
      )}
      {left.length > 0 && <p className="mt-2 max-w-[72ch] text-[13px] text-quiet">{left.join(' ')}</p>}
    </section>
  )
}

type Group = { key: string; report_id: string; page: number; items: Found[] }

/** Every difference, beside its page. Nothing moves while a person answers. */
export function Compared() {
  const { t, problem } = useWords()
  const { base, canEdit, reload, to } = usePerson()
  const { data, error } = useLoad<State>(`${base}/recheck`)
  const [done, setDone] = useState<Record<string, Outcome>>({})
  const [editing, setEditing] = useState<string | null>(null)
  const items = data?.items
  const reports = useMemo(() => [...new Set((items ?? []).map((one) => one.report_id))], [items])
  const places = usePlaces(reports)
  const groups = useMemo(() => {
    const found = new Map<string, Group>()
    for (const one of items ?? []) {
      const key = `${one.report_id} ${one.page}`
      const group = found.get(key) ?? { key, report_id: one.report_id, page: one.page, items: [] }
      group.items.push(one)
      found.set(key, group)
    }
    return [...found.values()]
  }, [items])
  const answers = useRef(false)
  useEffect(() => () => {
    if (answers.current) void reload()
  }, [reload])
  if (!canEdit) return <Navigate replace to={to('results/check')} />
  const all = items?.length ?? 0
  const left = all - Object.keys(done).length
  const back = <LinkButton to={to('results/check')}>{t.recheck.back}</LinkButton>
  return (
    <>
      {back}
      <PageTitle>{t.recheck.listTitle}</PageTitle>
      {error ? <p role="alert" className="mt-4">{problem(error)}</p>
        : !data ? <p className="mt-4 text-quiet">{t.common.loading}</p>
        : (
          <>
            {all > 0 && <p className="mt-2 max-w-[72ch] text-quiet">{t.recheck.listText}</p>}
            <p role="status" className="sticky top-0 z-3 mt-2 border-b border-line bg-bg py-2.5 font-semibold">
              {all === 0 ? t.recheck.none : left === 0 ? t.recheck.answered : t.aiList.left(left, all)}
            </p>
            {groups.map((group, index) => (
              <PageGroup
                key={group.key}
                group={group}
                first={group.report_id !== groups[index - 1]?.report_id}
                places={places[group.report_id]}
                done={done}
                editing={editing}
                onEdit={setEditing}
                onDone={(key, outcome) => {
                  answers.current = true
                  setDone((before) => ({ ...before, [key]: outcome }))
                  setEditing(null)
                }}
              />
            ))}
            {all > 0 && left === 0 && <LinkButton look="primary" className="mt-6" to={to('results/check')}>{t.recheck.back}</LinkButton>}
          </>
        )}
    </>
  )
}

/** The same value can only be asked about once in a report. */
const idOf = (one: Found) => `${one.report_id} ${one.key}`

function PageGroup(props: {
  group: Group
  first: boolean
  /** Undefined while the server looks for them. */
  places: Record<string, Place> | undefined
  done: Record<string, Outcome>
  editing: string | null
  onEdit: (id: string | null) => void
  onDone: (id: string, outcome: Outcome) => void
}) {
  const { t, date } = useWords()
  const { base, reports, to } = usePerson()
  const { group: { report_id, page, items }, places } = props
  const report = reports.find((one) => one.id === report_id)
  if (!report) return null
  const source = `/api${base}/reports/${report_id}/pages/${page}`
  const placeOf = (one: Found) => (one.kind === 'differs' || one.kind === 'not_found' ? places?.[one.results[0]!] : undefined)
  const whole = places && items.some((one) => !placeOf(one))
  return (
    <section className={props.first ? 'mt-7' : 'mt-5'}>
      {props.first && <h2 className="text-[17px] font-semibold break-words">{t.reports.titleOf(reportName(report, date), Boolean(report.date))}</h2>}
      <div className="flex flex-wrap items-center gap-x-5 text-[13px] text-quiet">
        <span>{t.review.pageOf(page, report.pages ?? page)}</span>
        <LinkButton to={to(`reports/${report_id}?page=${page}`)}>{t.results.openReport}</LinkButton>
      </div>
      <div className="flex flex-wrap items-start gap-x-8 gap-y-4">
        {whole && <WholePage source={source} page={page} report={report} text={t.recheck.noPlace} />}
        <ul className={`grid min-w-0 flex-[1_1_min(400px,100%)] grid-cols-[minmax(0,1fr)] items-start gap-4 ${whole ? 'max-w-[800px]' : TWO}`}>
          {items.map((one) => (
            <Card
              key={one.key}
              one={one}
              place={placeOf(one)}
              source={source}
              day={report.date}
              outcome={props.done[idOf(one)]}
              editing={props.editing === idOf(one)}
              onEdit={(open) => props.onEdit(open ? idOf(one) : null)}
              onDone={(outcome) => props.onDone(idOf(one), outcome)}
            />
          ))}
        </ul>
      </div>
    </section>
  )
}

function Card(props: {
  one: Found
  place: Place | undefined
  source: string
  day: string | null
  outcome: Outcome | undefined
  editing: boolean
  onEdit: (open: boolean) => void
  onDone: (outcome: Outcome) => void
}) {
  const { t, date } = useWords()
  const { base, knowledge, to } = usePerson()
  const { busy, error, run } = useAction()
  const card = useRef<HTMLLIElement>(null)
  const { one, outcome, place } = props
  const name = one.kind === 'day' ? t.recheck.day(one.results.length) : knowledge.marker(one.marker, one.name)
  const result = one.results[0]
  const finished = (how: Outcome) => {
    props.onDone(how)
    // The keyboard goes on with the next one.
    const cards = [...document.querySelectorAll<HTMLElement>('[data-open-card]')]
    const next = cards[cards.indexOf(card.current!) + 1] ?? cards.find((each) => each !== card.current)
    next?.focus({ preventScroll: true })
  }
  const send = async (work: () => Promise<unknown>, how: Outcome) => {
    if (await run(work)) finished(how)
  }
  const answer = (action: 'accept' | 'keep') => post(`${base}/recheck/answer`, { report_id: one.report_id, key: one.key, action })
  const button = (text: string, onClick: () => void, primary = false) => (
    <Button look={primary ? 'primary' : undefined} disabled={busy} aria-label={`${text}: ${name}`} onClick={onClick}>{text}</Button>
  )
  return (
    <li
      ref={card}
      tabIndex={-1}
      data-open-card={outcome ? undefined : ''}
      aria-label={name}
      className={`rounded-lg border px-4 py-3 outline-offset-2 focus-visible:outline-2 focus-visible:outline-accent ${outcome ? 'border-line' : 'border-edge'}`}
    >
      <h3 className="font-semibold break-words">{name}</h3>
      <p className="max-w-[64ch] text-quiet">
        {one.kind === 'differs' ? (one.sure ? t.recheck.differs : t.recheck.unsure)
          : one.kind === 'missed' ? (one.sure ? t.recheck.missed : t.recheck.missedUnsure)
          : one.kind === 'not_found' ? t.recheck.notFound : t.recheck.dayText}
      </p>
      <dl className="mt-2.5 flex flex-wrap gap-x-8 gap-y-2 rounded-lg bg-surface px-4 py-3">
        {one.kind === 'day' ? (
          <>
            <Reading title={t.recheck.saved} text={date(one.was)} />
            <Reading title={t.recheck.read} text={date(one.day)} strong />
          </>
        ) : (
          <>
            {one.kind !== 'missed' && <Reading title={t.recheck.saved} text={one.saved} />}
            {one.read && <Reading title={t.recheck.read} text={one.read} strong={one.sure} />}
            {one.other && <Reading title={t.recheck.third} text={one.other} />}
          </>
        )}
      </dl>
      {one.kind !== 'day' && one.name !== name && <p className="mt-1.5 text-[13px] break-words text-quiet">{t.recheck.printed(one.name)}</p>}
      {one.column && !place?.cell && <p className="mt-1 text-[13px] break-words text-quiet">{t.aiList.column(one.column)}</p>}
      {place && <div className="mt-2.5"><Cutout source={props.source} place={place} alt={t.aiList.row(name)} /></div>}
      <Message text={props.editing ? null : error} />
      {outcome ? (
        <div className="mt-1 flex flex-wrap items-center gap-x-5">
          <p className="font-semibold"><span aria-hidden="true" className={outcome === 'unused' || outcome === 'not_added' ? 'text-quiet' : 'text-ok'}>{outcome === 'unused' || outcome === 'not_added' ? '–' : '✓'}</span> {t.recheck.done[outcome]}</p>
          {result && one.kind !== 'day' && <LinkButton aria-label={`${t.aiList.change}: ${name}`} to={to(`results?value=${result}`)}>{t.aiList.change}</LinkButton>}
        </div>
      ) : props.editing ? (
        one.kind === 'missed'
          ? <AddMissed one={one} day={props.day} onClose={() => props.onEdit(false)} onDone={() => finished('added')} />
          : <CorrectValue path={`${base}/results/${result}`} onClose={() => props.onEdit(false)} onDone={() => finished('corrected')} />
      ) : (
        <div className="mt-2.5 flex flex-wrap gap-2.5">
          {one.kind === 'day' ? (
            <>
              {button(t.recheck.takeDay, () => void send(() => answer('accept'), 'accepted'), true)}
              {button(t.recheck.keepDay, () => void send(() => answer('keep'), 'kept'))}
            </>
          ) : one.kind === 'missed' ? (
            <>
              {!one.undated && button(t.recheck.add, () => void send(() => answer('accept'), 'added'), one.sure)}
              {button(one.undated ? t.recheck.add : t.aiList.correct, () => props.onEdit(true))}
              {button(t.recheck.dontAdd, () => void send(() => answer('keep'), 'not_added'))}
            </>
          ) : (
            <>
              {one.read && button(t.recheck.take, () => void send(() => answer('accept'), 'accepted'), one.sure)}
              {button(t.recheck.keep, () => void send(() => answer('keep'), 'kept'))}
              {button(t.aiList.correct, () => props.onEdit(true))}
              {one.kind === 'not_found' && button(t.results.leaveOut, () => void send(() => put(`${base}/results/${result}/used`, { used: false }), 'unused'))}
            </>
          )}
        </div>
      )}
    </li>
  )
}

function Reading(props: { title: string; text: Texts | string; strong?: boolean }) {
  const { t } = useWords()
  const { text } = props
  return (
    <div className="min-w-0">
      <dt className="text-[13px] text-quiet">{props.title}</dt>
      <dd className="break-words">
        <span className={props.strong ? 'font-semibold' : ''}>{typeof text === 'string' ? text : [text.value, text.unit].filter(Boolean).join(' ')}</span>
        {typeof text !== 'string' && <span className="block text-[13px] text-quiet">{text.range ? t.aiList.range(text.range) : t.recheck.noRange}</span>}
      </dd>
    </div>
  )
}

/** A value that was missed, as it really stands on the page. */
function AddMissed(props: { one: Extract<Found, { kind: 'missed' }>; day: string | null; onClose: () => void; onDone: () => void }) {
  const { t } = useWords()
  const { base } = usePerson()
  const { one } = props
  const [text, setText] = useState<ResultText>(one.content)
  const [day, setDay] = useState(one.content.date ?? (one.undated ? '' : props.day ?? ''))
  const { busy, error, save, doubts, forget } = useSave()
  const send = async (confirmed: boolean) => {
    const { marker_id, name, value, unit, range, note } = text
    if (await save((sure) => post(`${base}/recheck/answer`, {
      report_id: one.report_id, key: one.key, action: 'accept', confirmed: sure,
      value: { marker_id, name, value, unit, range, note, date: day || null, time: one.content.time },
    }), confirmed)) props.onDone()
  }
  return (
    <form className={FORM} onSubmit={onSubmit(() => void send(false))} onChange={forget}>
      <ResultFields text={text} onChange={(part) => setText({ ...text, ...part })} />
      <TextField className="col-span-full" label={t.results.day} type="date" required max={today()} value={day} onChange={(event) => setDay(event.target.value)} />
      <div className="col-span-full grid gap-3">
        <Message text={error} />
        <Doubts doubts={doubts} value={text.value} busy={busy} onSave={() => void send(true)} />
        <FormButtons busy={busy} onClose={props.onClose} />
      </div>
    </form>
  )
}
