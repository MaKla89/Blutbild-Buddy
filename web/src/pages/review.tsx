import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import { post, put, remove, type Report } from '../api'
import { useLoad, usePerson, useTasks } from '../data'
import { reason, useWords } from '../i18n'
import { SCROLL } from '../scroll'
import {
  Button, FormDialog, LinkButton, Message, Notice, onSubmit, PageTitle, SelectField,
  TextField, useAction,
} from '../ui'
import { FindingFields, type FindingText } from './findings'
import { AiReviewText, FromHome, Progress, reportName, skip } from './reports'
import { WriteTexts } from './write-texts'
import { Doubts, FORM, Printed, ResultFields, type ResultText, TimeField, useSave } from './result-form'
import { today } from './risks'

type Printing = { name?: string; value: string; unit: string; range: string; quote?: string; column?: string; sample?: string; meant?: { value?: string; range?: string } }
type Blood = 'arterial' | 'venous'
type Question = {
  code: string
  suggest?: { value: string }
  usual?: number | string | null
  unit?: string | null
  similar?: string[]
  same?: boolean
  here?: boolean
  text?: string
  other?: [string, string, string] | null
  header?: string
  missing?: boolean
  reversed?: boolean
  /** Other rows or columns, and not other numbers. */
  rows?: boolean
  column?: string
  unreadable?: boolean
  printed?: string
  confirmed?: boolean
  /** Settled by the AI review. */
  by_ai?: boolean
  /** With "accept all suggestions". */
  accepted?: boolean
  page?: number
  count?: number
  saved?: Printing
  marker?: string
  value?: string
  range?: string
  /** The same sample in another report, with another day. */
  report?: string
  day?: string
  other_day?: string
  use?: string
  samples?: {
    id: string; header: string; examples?: string[]; date?: string | null
    said?: Blood | null; ranges?: Blood | null; values?: Blood | null
  }[]
}
/** What an AI review found out about an entry, and what it read. */
type AiAnswer = {
  state: 'answered' | 'unsure' | 'fine'
  why?: 'differs' | 'not_clear' | 'rules' | 'no_answer' | 'general' | 'date' | 'no_day'
  value?: string
  unit?: string
  range?: string
  marker?: string | null
  word?: string
  quote?: string
  confirmed?: boolean
  /** With "accept all suggestions", and nobody has checked it. */
  accepted?: boolean
}
type Entry = {
  id: string
  page: number
  kind: 'value' | 'finding'
  printed: Printing
  content: (ResultText | FindingText) & { date: string | null; time?: string | null }
  questions: Question[]
  decision: 'use' | 'skip' | null
  edited: boolean
  item_id: string | null
  by_hand: boolean
  /** Neither the report nor the medical knowledge has a range. */
  no_range: boolean
  ai: AiAnswer | null
  /** It counts because of the AI, and no person has confirmed it yet. */
  by_ai: boolean
}
type Detail = Report & {
  head: { person: string; birth_date: string | null; questions: Question[]; columns?: Record<string, { header: string; role: 'result' | 'range' }[]> } | null
  empty_pages: number[]
  /** How many questions "accept all suggestions" would answer. */
  suggestions: number
  items: Entry[]
}

const isOpen = (one: Entry) => one.questions.length > 0 && one.decision === null
/** Not if it was left out since, because the value is saved from another report. */
const answeredByAi = (one: Entry) => one.by_ai && one.decision === 'use' && one.ai?.state === 'answered'
/** Nobody has said yet whether the person was fasting. Another marker answers it as well. */
const asksFasting = (one: Entry, now: ResultText) =>
  one.decision === null && one.questions.some((each) => each.code === 'fasting') &&
  ['glucose', 'glucose_fasting'].includes(now.marker_id ?? '') && now.name === (one.content as ResultText).name
const accepted = (one: Entry) => one.by_ai && one.decision !== 'skip' && Boolean(one.ai?.accepted)
/** A person was asked. What is saved already is left out without asking. */
const wasAsked = (one: Entry) =>
  one.questions.length > 0 && !(one.decision === 'skip' && one.questions.every((q) => q.code === 'duplicate' && q.same))
/** Sentences with nothing unclear about them. If there are several, one list asks about all. */
const listed = (report: Detail) => {
  const found = report.items.filter((one) => one.questions.length > 0 && one.questions.every((q) => q.code === 'finding'))
  return found.length > 1 ? found : []
}
const openHead = (one: Detail) =>
  !one.date || (one.head?.questions ?? []).some((q) => q.code !== 'date_missing' && !q.confirmed)

export function ReportPage(props: { report: Report }) {
  const { t, date, problem } = useWords()
  const { base, canEdit, to } = usePerson()
  const { report } = props
  // The state in the list changes when the background work is done.
  const { data, error, reload } = useLoad<Detail>(`${base}/reports/${report.id}?v=${report.state}${report.task?.id ?? ''}`)
  const [seen, setSeen] = useState<Detail | null>(null)
  if (data && data !== seen) setSeen(data)
  const shown = data ?? seen
  return (
    <>
      <LinkButton to={to('reports')} state={SCROLL.back}>{t.reports.back}</LinkButton>
      {error ? <p role="alert">{problem(error)}</p>
        : !shown ? <p className="text-quiet">{t.common.loading}</p>
        : report.task ? (
          <>
            <PageTitle>{t.reports.titleOf(reportName(report, date), Boolean(report.date))}</PageTitle>
            <div className="mt-5 max-w-[640px]"><Progress report={report} /></div>
          </>
        )
        : shown.state === 'review' && canEdit ? <Review report={shown} reload={reload} />
        : <Saved report={shown} />}
    </>
  )
}

// Reports that need no review

function Saved(props: { report: Detail }) {
  const { t, date } = useWords()
  const { base, canEdit, reports, to } = usePerson()
  const { report } = props
  const next = reports.find((one) => one.state === 'review' && one.id !== report.id)
  const { busy, error, run } = useAction()
  const { refresh } = useTasks()
  const { reload } = usePerson()
  return (
    <>
      <PageTitle>{t.reports.titleOf(reportName(report, date), Boolean(report.date))}</PageTitle>
      <p className="mt-2 text-quiet">
        {[report.lab, report.date && report.file_name].filter(Boolean).join(', ')}
      </p>
      <p className="mt-1">
        {report.state === 'done' && report.imported_at
          ? `${t.reports.saved(report.results)}. ${t.reports.importedBy(report.imported_by ?? '', date(report.imported_at))}`
          : report.state === 'failed' ? `${t.reports.states.failed}. ${report.error ? reason(t, report.error) : ''}`
          : t.reports.states[report.state]}
      </p>
      {report.state === 'home' && canEdit && <FromHome report={report} />}
      <div className="mt-2 flex flex-wrap gap-x-6">
        {report.state === 'done' && <LinkButton to={to('overview')}>{t.reports.toOverview}</LinkButton>}
        {next && canEdit && <LinkButton to={to(`reports/${next.id}`)}>{t.reports.nextReport}</LinkButton>}
      </div>
      {report.state === 'done' && (
        <WriteTexts kinds={['interpretation', 'area', 'risk', 'overall']} label={t.texts.writeEverything} />
      )}
      <Message text={error} />
      {report.state === 'failed' && canEdit && (
        <div className="mt-2 flex flex-wrap gap-2.5">
          <Button look="primary" disabled={busy} onClick={() => run(async () => { await post(`${base}/reports/${report.id}/read`); await Promise.all([refresh(), reload()]) })}>
            {t.reports.readAgain}
          </Button>
          <Button disabled={busy} onClick={() => run(async () => { await post(`${base}/reports/${report.id}/by_hand`); await reload() })}>
            {t.reports.byHand}
          </Button>
        </div>
      )}
      <div className="mt-5 flex flex-wrap items-start gap-x-10 gap-y-7">
        <Pages report={report} className="lg:whole-page" />
        <div className="min-w-0 flex-[1_1_min(400px,100%)]">
          {report.items.length > 0 && report.state !== 'home' && <Entries report={report} selected={null} />}
          <Manage report={report} />
        </div>
      </div>
    </>
  )
}

function Manage(props: { report: Detail }) {
  const { t, date } = useWords()
  const { base, canEdit, reload, to } = usePerson()
  const { refresh, model } = useTasks()
  const navigate = useNavigate()
  const [deleting, setDeleting] = useState(false)
  const { busy, error, run } = useAction()
  const { report } = props
  const path = `${base}/reports/${report.id}`
  return (
    <section className="mt-6 border-t border-line pt-3">
      <h2 className="font-semibold">{t.reports.file}</h2>
      <div className="flex flex-wrap gap-x-6">
        <a href={`/api${path}/file`} className="inline-flex min-h-11 items-center font-medium text-accent">{t.reports.download}</a>
        {canEdit && report.state !== 'failed' && report.state !== 'home' && (
          <Button look="link" disabled={busy || !model} title={t.reports.readAgainHelp} onClick={() => run(async () => { await post(`${path}/read`); await Promise.all([refresh(), reload()]) })}>
            {t.reports.readAgain}
          </Button>
        )}
      </div>
      {canEdit && report.state === 'done' && model && <p className="text-[13px] text-quiet">{t.reports.readAgainHelp}</p>}
      {canEdit && <Button look="remove" onClick={() => setDeleting(true)}>{t.reports.delete}</Button>}
      <Message text={deleting ? null : error} />
      {deleting && (
        <FormDialog
          open
          danger
          onClose={() => setDeleting(false)}
          title={t.reports.deleteTitle(reportName(report, date), Boolean(report.date))}
          text={t.reports.deleteText(report.results)}
          button={t.reports.delete}
          busy={busy}
          error={error}
          onSubmit={() => run(async () => { await remove(path); navigate(to('reports'), { replace: true }); await Promise.all([refresh(), reload()]) })}
        />
      )}
    </section>
  )
}

/** The pages as pictures. */
function Pages(props: { report: Detail; page?: number; onPage?: (page: number) => void; className?: string }) {
  const { t, date } = useWords()
  const { base } = usePerson()
  const [search] = useSearchParams()
  const [own, setOwn] = useState(Number(search.get('page')) || 1)
  const [large, setLarge] = useState(false)
  const { report } = props
  const pages = report.pages ?? 0
  const page = Math.min(Math.max(props.page ?? own, 1), pages || 1)
  const go = props.onPage ?? setOwn
  if (!pages) return null
  const columns = report.head?.columns?.[page] ?? []
  return (
    <section aria-label={t.review.pages} className={`min-w-0 flex-[1_1_min(520px,100%)] ${props.className ?? ''}`}>
      <div tabIndex={0} role="region" aria-label={t.review.pageOf(page, pages)} className={`rounded bg-white outline-offset-2 focus-visible:outline-2 focus-visible:outline-accent ${large ? 'max-h-[85dvh] overflow-auto' : ''}`}>
        <img
          src={`/api${base}/reports/${report.id}/pages/${page}`}
          alt={t.review.pageAlt(page, reportName(report, date), Boolean(report.date))}
          className={`block h-auto rounded ${large ? 'w-[200%] max-w-none' : 'w-full'}`}
        />
      </div>
      <div className="flex flex-wrap items-center justify-between gap-x-5">
        <span className="text-[13px] text-quiet">{t.review.pageOf(page, pages)}</span>
        <span className="flex flex-wrap gap-x-5">
          <Button look="link" aria-pressed={large} onClick={() => setLarge(!large)}>{large ? t.review.smaller : t.review.larger}</Button>
          {pages > 1 && (
            <>
              <Button look="link" disabled={page <= 1} onClick={() => go(page - 1)}>{t.review.pageBefore}</Button>
              <Button look="link" disabled={page >= pages} onClick={() => go(page + 1)}>{t.review.pageAfter}</Button>
            </>
          )}
        </span>
      </div>
      {columns.filter((one) => one.role === 'result').length > 1 && (
        <div className="text-[13px] text-quiet">
          <p>{t.review.columnsRead}:</p>
          <ul>
            {(['result', 'range'] as const).map((role) => {
              const mine = columns.filter((one) => one.role === role)
              return mine.length > 0 && <li key={role} className="break-words">{t.review.roles[role]}: {mine.map((one) => one.header || '–').join('; ')}</li>
            })}
          </ul>
        </div>
      )}
      {report.empty_pages.length > 0 && <p className="text-[13px]">{t.review.emptyPages(report.empty_pages)}</p>}
    </section>
  )
}

function useEntryName() {
  const { knowledge } = usePerson()
  return (one: Entry) =>
    'marker_id' in one.content
      ? asksFasting(one, one.content) ? one.content.name : knowledge.marker(one.content.marker_id, one.content.name)
      : (one.content as FindingText).title
}

function Entries(props: { report: Detail; selected: string | null; onPick?: (id: string) => void }) {
  const { t } = useWords()
  const nameOf = useEntryName()
  const { report, selected, onPick } = props
  return (
    <section className="mt-6">
      <h2 className="border-b border-edge pb-1.5 font-semibold">{t.review.all(report.items.length)}</h2>
      <ul>
        {report.items.map((one) => {
          const open = isOpen(one)
          const answered = Boolean(onPick) && one.decision !== null
          const unseen = accepted(one)
          const ai = answeredByAi(one) || unseen
          const state = open ? t.review.state.open : unseen ? t.review.acceptAll.mark : ai ? t.review.state.ai : one.decision === 'skip' ? t.review.state.skip : one.decision === 'use' || report.state === 'done' ? t.review.state.use : t.review.state.fine
          const content = (
            <>
              <span aria-hidden="true" className={`w-4 text-center font-semibold ${open ? 'text-accent' : ai ? 'text-ai' : answered && one.decision === 'use' ? 'text-ok' : 'text-quiet'}`}>
                {open ? '?' : one.decision === 'skip' ? '–' : '✓'}
              </span>
              <span className="min-w-0 flex-1 break-words">
                <span className={one.decision === 'skip' ? 'text-quiet line-through' : ''}>{nameOf(one)}</span>
                <span className="sr-only">, </span>
                <span className={open || answered || ai ? `block text-[13px] font-normal ${ai ? 'text-ai' : 'text-quiet'}` : 'sr-only'}>{state}</span>
              </span>
              {one.content.time && <span className="text-[13px] text-quiet tabular-nums">{one.content.time}</span>}
              {'value' in one.content && (
                <span className="text-right tabular-nums">
                  {one.content.value} <span className="text-[13px] text-quiet">{one.content.unit}</span>
                  {one.no_range && one.decision !== 'skip' && <span className="block text-[13px] text-quiet">{t.review.noRangeShort}</span>}
                </span>
              )}
            </>
          )
          const line = 'flex min-h-11 w-full items-center gap-2.5 border-b border-line px-2 py-1 text-left'
          return (
            <li key={one.id}>
              {onPick ? (
                <button type="button" aria-pressed={one.id === selected} onClick={() => onPick(one.id)} className={`${line} hover:bg-surface ${one.id === selected ? 'chosen-row font-semibold' : ''}`}>
                  {content}
                </button>
              ) : (
                <div className={line}>{content}</div>
              )}
            </li>
          )
        })}
      </ul>
    </section>
  )
}

// The review itself

const HEAD = 'head'
const FINDINGS = 'findings'
const NEW = { value: 'new-value', finding: 'new-finding' }

function Review(props: { report: Detail; reload: () => Promise<void> }) {
  const { t, date } = useWords()
  const { base, person, reload, update, to } = usePerson()
  // Answers change what the other pages say about this report. They learn it when this one is left.
  const answers = useRef(false)
  const again = async () => {
    answers.current = true
    await props.reload()
  }
  useEffect(() => () => {
    if (answers.current) void reload()
  }, [reload])
  const { report } = props
  const findings = useMemo(() => listed(report), [report])
  const placeOf = (one: Entry) => (findings.includes(one) ? FINDINGS : one.id)
  const queue = useMemo(
    () => [...new Set([...(openHead(report) ? [HEAD] : []), ...report.items.filter(isOpen).map((one) => (findings.includes(one) ? FINDINGS : one.id))])],
    [report, findings],
  )
  // The questions from the start keep their numbers while they are answered.
  const [asked, setAsked] = useState(() => [
    ...(openHead(report) || report.head?.questions.length ? [HEAD] : []),
    ...new Set(report.items.filter(wasAsked).map(placeOf)),
  ])
  useEffect(() => {
    setAsked((before) => [...before, ...queue.filter((one) => !before.includes(one))])
  }, [queue])
  const [selected, setSelected] = useState(queue[0] ?? report.items[0]?.id ?? HEAD)
  const entry = report.items.find((one) => one.id === selected)
  const [page, setPage] = useState((selected === FINDINGS ? findings[0] : entry)?.page || 1)
  const { busy, error, run } = useAction()
  const path = `${base}/reports/${report.id}`
  const order = [...new Set([HEAD, ...report.items.map(placeOf)])]

  // On a phone the next question would else open somewhere in its middle, or out of sight.
  const top = useRef<HTMLDivElement>(null)
  const panel = useRef<HTMLDivElement>(null)
  const [jump, setJump] = useState<{ to: 'top' | 'question' } | null>(null)
  useEffect(() => {
    const target = jump && (jump.to === 'top' ? top : panel).current
    if (!target) return
    const { top: place } = target.getBoundingClientRect()
    if (place < 0 || place > innerHeight / 2) target.scrollIntoView()
  }, [jump])

  function select(id: string) {
    setSelected(id)
    setJump({ to: 'question' })
    const found = id === FINDINGS ? findings[0] : report.items.find((one) => one.id === id)
    if (found?.page) setPage(found.page)
  }
  /** After an answer: to the next open question, else stay. */
  async function answered() {
    await again()
    setMoveOn('open')
  }
  /** After an answer of the AI was confirmed: to the next one of them. */
  async function confirmed() {
    await again()
    setMoveOn('ai')
  }
  const step = (by: number) => {
    const list = asked.length ? asked : order
    const now = list.indexOf(spot)
    select(list[(now + by + list.length) % list.length] ?? HEAD)
  }
  // A sentence that was opened from the list still belongs to its question.
  const spot = entry && !asked.includes(entry.id) ? placeOf(entry) : selected
  const place = asked.indexOf(spot)
  const answeredNow = place >= 0 && (entry ? !isOpen(entry) : !queue.includes(selected))
  const aiNow = answeredNow && (entry ? answeredByAi(entry) : selected === HEAD && Boolean(report.head?.questions.some((one) => one.by_ai)))
  const acceptedNow = entry ? accepted(entry) : Boolean(report.head?.questions.some((one) => one.by_ai && one.accepted))
  const rest = queue.filter((one) => one !== selected)
  const goOn = rest.length > 0
    ? () => select(order.slice(order.indexOf(spot) + 1).find((one) => rest.includes(one)) ?? rest[0]!)
    : undefined
  // Not in `answered`: one answer can settle other questions, and only the new report says which.
  const [moveOn, setMoveOn] = useState<'open' | 'ai' | null>(null)
  useEffect(() => {
    if (!moveOn) return
    setMoveOn(null)
    const nextAi = moveOn === 'ai' && report.items.slice(report.items.findIndex((one) => one.id === selected) + 1).concat(report.items).find(answeredByAi)
    if (nextAi) select(nextAi.id)
    else if (goOn) goOn()
    else setJump({ to: 'top' })  // where the button for the import is
  }, [moveOn, goOn])
  const used = report.items.filter((one) => one.decision !== 'skip' && !isOpen(one)).length
  return (
    <>
      <div ref={top} className="flex scroll-mt-4 flex-wrap items-end justify-between gap-x-8 gap-y-3">
        <div className="min-w-0 flex-[1_1_360px]">
          <PageTitle>{queue.length ? t.review.title(queue.length) : !report.items.length ? t.review.byHand : report.live ? t.review.readyLive : t.review.ready}</PageTitle>
          <p className="mt-2 break-words text-quiet">
            {t.reports.titleOf(reportName(report, date), Boolean(report.date))}, {t.review.for(person.name)}. {t.review.counts(report.items.length)}
          </p>
          <p className="mt-1 text-[13px] text-quiet">{report.live && report.by_ai > 0 ? t.review.keptLive : t.review.kept}</p>
          <AcceptAll report={report} path={path} open={queue.length} onDone={answered} />
        </div>
        <div className="flex flex-wrap items-center gap-2.5">
          <LinkButton look="normal" to={to('reports')} onClick={() => skip([report.id])}>{t.reports.later}</LinkButton>
          <Button
            look="primary"
            disabled={busy || queue.length > 0 || report.items.length === 0}
            onClick={() => run(async () => {
              try {
                await update(() => post(`${path}/import`))
              } catch (caught) {
                await again()  // there may be new questions
                throw caught
              }
              answers.current = false
              await props.reload()
              scrollTo(0, 0)
            })}
          >
            {report.live ? (report.items.some(accepted) ? t.review.finishSome : t.review.finishLive) : t.review.finish(used)}
          </Button>
        </div>
      </div>
      {(queue.length > 0 || report.items.length === 0) && (
        <p className="mt-1.5 text-[13px] text-quiet lg:text-right">{queue.length ? t.review.finishFirst : t.review.finishEmpty}</p>
      )}
      <Message text={error} />
      <AiReview report={report} path={path} open={queue.length} onDone={again} />
      <Meanings report={report} path={path} onPick={select} onDone={again} />
      <div className="mt-5 flex flex-wrap items-start gap-x-10 gap-y-7">
        <Pages report={report} page={page} onPage={setPage} className="max-lg:order-1 lg:sticky lg:top-4 lg:whole-page" />
        {/* On a phone the page comes right after the question about it, and the list after both. */}
        <div className="min-w-0 flex-[1_1_min(400px,100%)] max-lg:contents">
          <div ref={panel} className="scroll-mt-4 max-lg:w-full">
            <div className="flex items-center justify-between gap-3">
              <span className="text-quiet" role="status">
                {place >= 0 ? t.review.question(place + 1, asked.length) : selected.startsWith('new') ? t.review.adding : t.review.noQuestion}
                {answeredNow && <span className={`font-semibold ${aiNow ? 'text-ai' : 'text-ok'}`}>, {aiNow ? (acceptedNow ? t.review.acceptAll.mark : t.review.ai.answered) : t.review.answered}</span>}
              </span>
              {asked.length > 1 && (
                <span className="flex gap-x-5">
                  <Button look="link" onClick={() => step(-1)}>{t.review.before}</Button>
                  <Button look="link" onClick={() => step(1)}>{t.review.after}</Button>
                </span>
              )}
            </div>
            {selected === HEAD ? <Head key={`${HEAD}${answeredNow}${report.date}`} byAi={aiNow} accepted={acceptedNow} report={report} path={path} answered={answeredNow} onNext={goOn} onDone={answered} />
              : selected === FINDINGS && findings.length ? <Findings key={`${FINDINGS}${answeredNow}`} entries={findings} path={path} onPick={select} onPage={setPage} onNext={goOn} onDone={answered} />
              : entry ? <EntryPanel key={`${entry.id}${entry.decision}`} onConfirmed={confirmed} entry={entry} report={report} path={path} answered={answeredNow} onNext={goOn} onDone={answered} onKept={again} />
              : <NewEntry key={selected} kind={selected === NEW.finding ? 'finding' : 'value'} page={page} path={path} onDone={again} />}
            <div className="mt-5 flex flex-wrap gap-x-6">
              <Button look="link" onClick={() => select(NEW.value)}>{t.review.addValue}</Button>
              <Button look="link" onClick={() => select(NEW.finding)}>{t.review.addFinding}</Button>
              <Button look="link" onClick={() => select(HEAD)}>{t.review.dateAndLab}</Button>
            </div>
          </div>
          <div className="max-lg:order-2 max-lg:w-full">
            {report.items.length > 0 && <Entries report={report} selected={selected} onPick={select} />}
            <Manage report={report} />
          </div>
        </div>
      </div>
    </>
  )
}

/** The shortcut for all questions with a suggested answer. It says first what it does. */
function AcceptAll(props: { report: Detail; path: string; open: number; onDone: () => Promise<void> }) {
  const { t } = useWords()
  const { busy, error, setError, run } = useAction()
  const [asking, setAsking] = useState(false)
  const count = props.report.suggestions
  const rest = Math.max(props.open - count, 0)
  if (!count) return null
  return (
    <>
      <Button look="link" onClick={() => { setError(null); setAsking(true) }}>{t.review.acceptAll.open}</Button>
      {asking && (
        <FormDialog
          open
          onClose={() => setAsking(false)}
          title={t.review.acceptAll.title(count)}
          text={t.review.acceptAll.text}
          button={t.review.acceptAll.button(count)}
          busy={busy}
          error={error}
          onSubmit={async () => {
            if (!(await run(() => post(`${props.path}/suggestions`)))) return
            setAsking(false)
            await props.onDone()
          }}
        >
          <p>{rest > 0 && `${t.review.acceptAll.rest(rest)} `}{t.review.acceptAll.never}</p>
          <p>{props.report.live ? t.review.acceptAll.afterLive : t.review.acceptAll.after}</p>
        </FormDialog>
      )}
    </>
  )
}

/** Hands the open questions to the language model, or shows what it has done. */
function AiReview(props: { report: Detail; path: string; open: number; onDone: () => Promise<void> }) {
  const { t } = useWords()
  const { reload } = usePerson()
  const { model, refresh } = useTasks()
  const { busy, error, setError, run } = useAction()
  const [undoing, setUndoing] = useState(false)
  const { report, open } = props
  const start = () => run(async () => {
    await post(`${props.path}/ai_review`)
    await Promise.all([refresh(), reload()])
  })
  if (!report.live && (!model || !open)) return null
  const count = report.items.filter((one) => answeredByAi(one) && !accepted(one)).length
  return (
    <section className={`mt-5 rounded-lg border border-ai px-5 py-4 ${report.live ? 'bg-ai-bg' : ''}`}>
      <h2 className="font-semibold">{report.live ? t.review.ai.done(count) : t.review.ai.title}</h2>
      {!report.live ? <AiReviewText /> : <p className="mt-1 max-w-[80ch] text-quiet">{openHead(report) && !report.by_ai ? t.review.ai.waits : t.review.ai.doneText(report.by_ai, report.items.filter(accepted).length)}</p>}
      <Message text={undoing ? null : error} />
      {report.live ? (
        <div className="flex flex-wrap gap-x-6">
          {open > 0 && model && <Button look="link" disabled={busy} onClick={start}>{t.review.ai.again}</Button>}
          <Button look="link" disabled={busy} onClick={() => { setError(null); setUndoing(true) }}>{t.review.ai.undo}</Button>
        </div>
      ) : (
        <Button className="mt-3" disabled={busy} onClick={start}>{t.review.ai.start}</Button>
      )}
      {undoing && (
        <FormDialog
          open
          onClose={() => setUndoing(false)}
          title={t.review.ai.undoTitle}
          text={t.review.ai.undoText}
          button={t.review.ai.undo}
          busy={busy}
          error={error}
          onSubmit={() => run(async () => { await post(`${props.path}/ai_review/undo`); setUndoing(false); await props.onDone() })}
        />
      )}
    </section>
  )
}

/** What the AI read, in words. */
function useAiRead() {
  const { t } = useWords()
  const { knowledge } = usePerson()
  return (one: AiAnswer & { noMarker?: string }): string => [
    one.marker !== undefined && `${t.values.marker}: ${one.marker ? knowledge.marker(one.marker) : one.noMarker ?? t.review.ai.noMarker}`,
    one.word && knowledge.word(one.word),
    (one.value || one.unit || one.range) && printedText(one.value, one.unit, one.range),
    one.quote && `“${one.quote}”`,
  ].filter(Boolean).join('; ')
}

/** What was read before the AI review, with the same parts as its answer. */
const firstReading = (answer: AiAnswer, { printed, content }: Entry, noMarker: string) => ({
  state: answer.state,
  noMarker,
  ...(answer.marker !== undefined && 'marker_id' in content && { marker: content.marker_id }),
  ...(answer.word !== undefined && { word: [printed.meant?.value, printed.meant?.range].filter(Boolean).join(', ') }),
  ...(answer.value !== undefined && { value: printed.value, unit: printed.unit, range: printed.range }),
  ...(answer.quote !== undefined && { quote: printed.quote }),
})

/** The AI could not settle it. What it read may still help. */
function AiHint(props: { answer: AiAnswer; entry: Entry; content: Entry['content']; onUse: (part: Partial<ResultText>) => void }) {
  const { t } = useWords()
  const { knowledge } = usePerson()
  const read = useAiRead()
  const { answer, entry, content } = props
  const part: Partial<ResultText> = 'value' in content ? {
    ...(answer.value && { value: answer.value, unit: answer.unit ?? '', range: answer.range ?? '' }),
    ...(answer.marker && { marker_id: answer.marker, name: knowledge.marker(answer.marker) }),
  } : {}
  // The first reading has its own button.
  const differs = answer.why !== 'rules' && Object.entries(part).some(([name, value]) => name !== 'name' && content[name as 'note' & keyof typeof content] !== value)
  const text = read(answer)
  const before = firstReading(answer, entry, t.review.ai.notRecognised)
  const second = answer.value !== undefined && entry.questions.find((one) => one.code === 'readings_differ')?.other
  // Side by side, so that everybody sees what is different.
  const readings = ([
    [t.review.ai.first, read(before)],
    [t.review.ai.second, second && printedText(...second)],
    [t.review.ai.now, text],
  ] as const).filter(([, one]) => one !== undefined && one !== false && one !== null)
  const both = answer.why !== 'no_answer' && read(before) !== text
  return (
    <div className="mt-3.5 rounded-lg border border-ai bg-ai-bg px-4 py-3">
      <p className="font-semibold text-ai">{t.review.ai.notSure}</p>
      {answer.why && <p>{t.review.ai.why[answer.why]}</p>}
      {both ? (
        <dl className="mt-1.5 grid gap-x-4 gap-y-1 sm:grid-cols-[auto_1fr]">
          {readings.map(([label, one]) => (
            <div key={label} className="sm:contents">
              <dt>{label}</dt>
              <dd className="min-w-0 font-semibold break-words tabular-nums">{one || t.review.ai.nothing}</dd>
            </div>
          ))}
        </dl>
      ) : text && <p className="break-words">{t.review.ai.read} <strong className="font-semibold tabular-nums">{text}</strong></p>}
      {differs && <Button className="mt-2" onClick={() => props.onUse(part)}>{t.review.ai.use}</Button>}
    </div>
  )
}

/** What unknown names and codes probably mean, to be confirmed together. */
function Meanings(props: { report: Detail; path: string; onPick: (id: string) => void; onDone: () => Promise<void> }) {
  const { t } = useWords()
  const nameOf = useEntryName()
  const { busy, error, run } = useAction()
  const open = props.report.items.filter(
    (one) => isOpen(one) && one.questions.every((q) => ['marker_meant', 'marker_likely', 'word_meant'].includes(q.code)),
  )
  if (open.length < 2) return null
  return (
    <section className="mt-5 rounded-lg border border-accent px-5 py-4">
      <h2 className="font-semibold">{t.review.meanings.title(open.length)}</h2>
      <p className="mt-1 max-w-[72ch] text-quiet">{t.review.meanings.text}</p>
      <ul className="mt-3 gap-x-10 md:columns-2">
        {open.map((one) => (
          <li key={one.id} className="flex min-h-11 break-inside-avoid items-center justify-between gap-4 border-b border-line py-1">
            <span className="min-w-0 break-words">
              <span className="block text-[13px] text-quiet">
                {one.printed.name}{one.printed.value && `, ${one.printed.value} ${one.printed.unit}`.trimEnd()}
              </span>
              <strong className="font-semibold">{nameOf(one)}</strong>
              {one.questions.some((q) => q.code === 'word_meant') && 'value' in one.content && `: ${one.content.value}`}
            </span>
            <Button look="link" onClick={() => props.onPick(one.id)} aria-label={`${t.review.meanings.change}: ${one.printed.name ?? ''}`}>
              {t.review.meanings.change}
            </Button>
          </li>
        ))}
      </ul>
      <Message text={error} />
      <Button
        look="primary"
        className="mt-3.5"
        disabled={busy}
        onClick={async () => {
          await run(async () => { await post(`${props.path}/meanings`, { entries: open.map((one) => one.id) }); await props.onDone() })
        }}
      >
        {t.review.meanings.confirm(open.length)}
      </Button>
    </section>
  )
}

/** All sentences of the report in one list, instead of one question for each. */
function Findings(props: { entries: Entry[]; path: string; onPick: (id: string) => void; onPage: (page: number) => void; onNext?: () => void; onDone: () => Promise<void> }) {
  const { t } = useWords()
  const { busy, error, run } = useAction()
  const open = props.entries.filter(isOpen)
  const [without, setWithout] = useState<string[]>([])
  const use = open.filter((one) => !without.includes(one.id)).map((one) => one.id)
  const text = (one: Entry) => (
    <>
      <span className="block break-words">{one.printed.quote}</span>
      {(one.content as FindingText).follow_up === 'needed' && <span className="block text-[13px] text-quiet">{t.review.findings.followUp}</span>}
    </>
  )
  return (
    <>
      <h2 className={TITLE}>{t.review.findings.title(props.entries.length)}</h2>
      <p className="mt-1.5 max-w-[60ch]">{open.length ? t.review.findings.text : t.review.answeredHead}</p>
      <ul className="mt-3 border-t border-line">
        {props.entries.map((one) => (
          <li key={one.id} className="flex items-start justify-between gap-4 border-b border-line py-2">
            {isOpen(one) ? (
              <label className="flex min-h-11 min-w-0 flex-1 cursor-pointer items-start gap-3 py-1.5">
                <input
                  type="checkbox"
                  className="mt-1 size-4 shrink-0 accent-accent"
                  checked={!without.includes(one.id)}
                  onFocus={() => one.page && props.onPage(one.page)}
                  onChange={(event) => setWithout(event.target.checked ? without.filter((id) => id !== one.id) : [...without, one.id])}
                />
                <span className="min-w-0">{text(one)}</span>
              </label>
            ) : (
              <span className="min-w-0 flex-1 py-1.5">
                {text(one)}
                <span className={`block text-[13px] ${answeredByAi(one) ? 'text-ai' : 'text-quiet'}`}>{accepted(one) ? t.review.acceptAll.mark : answeredByAi(one) ? t.review.state.ai : one.decision === 'use' ? t.review.state.use : t.review.state.skip}</span>
              </span>
            )}
            <Button look="link" className="shrink-0" onClick={() => props.onPick(one.id)} aria-label={`${t.review.meanings.change}: ${(one.content as FindingText).title}`}>
              {t.review.meanings.change}
            </Button>
          </li>
        ))}
      </ul>
      <Message text={error} />
      <div className="mt-3.5 flex flex-wrap gap-2.5">
        {open.length > 0 ? (
          <Button
            look="primary"
            disabled={busy}
            onClick={async () => {
              await run(async () => { await post(`${props.path}/findings`, { use, skip: without }); await props.onDone() })
            }}
          >
            {t.review.findings.confirm(use.length, open.length)}
          </Button>
        ) : props.onNext && <Button look="primary" onClick={props.onNext}>{t.review.nextOpen}</Button>}
      </div>
    </>
  )
}

/** In place of the form, so that nobody takes an answered question for an open one. */
function Answered(props: { title: string; good?: boolean; ai?: boolean; accepted?: boolean; text?: string; busy?: boolean; onChange: () => void; onNext?: () => void; onConfirm?: () => void }) {
  const { t } = useWords()
  return (
    <div className={`mt-4 rounded-lg border-2 px-4 py-3 ${props.ai ? 'border-ai bg-ai-bg' : props.good ? 'border-ok' : 'border-edge'}`}>
      <p className="flex gap-2 font-semibold">
        <span aria-hidden="true" className={props.ai ? 'text-ai' : props.good ? 'text-ok' : 'text-quiet'}>{props.good ? '✓' : '–'}</span>
        <span className={props.ai ? 'text-ai' : ''}>{props.title}</span>
      </p>
      {props.text && <p className="mt-0.5 pl-5.5 break-words tabular-nums">{props.ai && !props.accepted && `${t.review.ai.picked} `}{props.ai ? <strong className="font-semibold">{props.text}</strong> : props.text}</p>}
      <div className="mt-2.5 flex flex-wrap gap-2.5">
        {props.onConfirm && <Button look="primary" disabled={props.busy} onClick={props.onConfirm}>{t.review.ai.confirm}</Button>}
        {props.onNext && <Button look={props.onConfirm ? undefined : 'primary'} onClick={props.onNext}>{t.review.nextOpen}</Button>}
        <Button disabled={props.busy} onClick={props.onChange}>{t.review.changeAnswer}</Button>
      </div>
    </div>
  )
}

/** Questions that are answered when a person types in the value. */
const ABOUT_THE_VALUE = ['decimal_point', 'not_in_text', 'not_in_row', 'hard_to_read', 'readings_differ', 'duplicate', 'differs_from_saved', 'new_in_report', 'correction']

const ABOUT_THE_NAME = ['marker_unknown', 'marker_unclear', 'marker_meant', 'marker_likely']

const TITLE = 'mt-1 text-2xl leading-tight font-semibold tracking-tight break-words'

function Head(props: { byAi: boolean; accepted: boolean; report: Detail; path: string; answered: boolean; onNext?: () => void; onDone: () => Promise<void> }) {
  const { t, date } = useWords()
  const { person, reports } = usePerson()
  const { report } = props
  const [day, setDay] = useState(report.date ?? '')
  const [source, setSource] = useState(report.date_source)
  const [lab, setLab] = useState(report.lab)
  const [changing, setChanging] = useState(false)
  const { busy, error, run, save, doubts: typing, forget } = useSave()
  const doubts = (report.head?.questions ?? []).filter((one) => one.code !== 'date_missing' && !one.confirmed)
  const of = (code: string) => doubts.flatMap((one) => (one.code === code ? (one.samples ?? []) : []))
  const [samples, doubtful, gases] = [of('same_day'), of('column_role'), of('blood_kind')]
  const [blood, setBlood] = useState<Record<string, Blood | 'unsure' | ''>>({})
  const [references, setReferences] = useState<string[]>([])
  const [times, setTimes] = useState<Record<string, string>>({})
  // Two samples with the same values: each one can be compared with the page and corrected here.
  const twins = doubts.filter((one) => one.code === 'same_values')
  const [typed, setTyped] = useState<Record<string, string>>({})
  const twinValues = (question: Question) => report.items.filter((one) =>
    one.page === question.page && 'value' in one.content && (one.decision !== 'skip' || one.questions.length > 0) &&
    (question.samples ?? []).some((sample) => sample.id === one.printed.sample))
  const correctTwins = async (confirmed: boolean) => {
    for (const one of twins.flatMap(twinValues)) {
      const value = typed[one.id]?.trim()
      if (!value || !('value' in one.content) || value === one.content.value || references.includes(one.printed.sample ?? '')) continue
      // A question about something else, such as the marker, stays open.
      const answers = one.item_id || one.questions.every((question) => ABOUT_THE_VALUE.includes(question.code))
      await put(`${props.path}/entries/${one.id}`, { decision: answers ? 'use' : null, value: { ...one.content, value }, confirmed })
    }
  }
  // Samples whose own day cannot be right, and reports that may be of the same sample.
  const odd = of('day_odd')
  const [days, setDays] = useState<Record<string, string>>({})
  const oddKey = (one: { id: string; date?: string | null }) => `${one.id} ${one.date}`
  // Columns without a day, or with one that can be read in two ways. That one is filled in.
  const undated = of('column_day')
  const dayOf = (one: { id: string }) => days[one.id] ?? undated.find((each) => each.id === one.id)?.date ?? ''
  const same = doubts.filter((one) => one.code === 'same_sample')
  const [dateToo, setDateToo] = useState(false)
  const answerSame = (one: Question, isSame: boolean) => run(async () => {
    await put(`${props.path}/same_sample`, { report: one.report, day: one.day, other_day: one.other_day, same: isSame })
    await props.onDone()
  })
  const send = async (confirmed: boolean) => {
    await save(async (sure) => {
      await correctTwins(sure)
      await put(props.path, {
        date: day, date_source: source, lab, confirmed: true, no_results: references,
        times: Object.fromEntries(Object.entries(times).filter(([, time]) => time)),
        blood: Object.fromEntries(Object.entries(blood).filter(([, kind]) => kind === 'arterial' || kind === 'venous')),
        days: [
          ...odd.flatMap((one) => (days[oddKey(one)] ? [{ id: one.id, was: one.date, date: days[oddKey(one)] }] : [])),
          ...undated.flatMap((one) => (dayOf(one) && !references.includes(one.id) ? [{ id: one.id, was: null, date: dayOf(one) }] : [])),
        ],
      })
    }, confirmed, async () => {
      setChanging(false)
      await props.onDone()
    })
  }
  const wrongPerson = doubts.some((one) => !['date_order', 'text_differs', 'same_values', 'same_day', 'column_role', 'blood_kind', 'day_odd', 'column_day', 'same_sample'].includes(one.code))
  const compare = !wrongPerson && doubts.some((one) => one.code === 'text_differs')
  const onlySame = same.length > 0 && same.length === doubts.length && Boolean(report.date) && !dateToo
  if (props.answered && !changing)
    return (
      <>
        <h2 className={TITLE}>{t.review.dateAndLab}</h2>
        <Answered good ai={props.byAi} accepted={props.accepted} title={props.byAi ? (props.accepted ? t.review.acceptAll.markTitle : t.review.ai.answeredTitle) : t.review.answeredHead} text={[report.date && date(report.date), report.lab].filter(Boolean).join(', ')} onChange={() => setChanging(true)} onNext={props.onNext} />
      </>
    )
  return (
    <>
      <h2 className={TITLE}>{wrongPerson ? t.review.whose(person.name) : compare ? t.review.compare : twins.length ? t.review.sameValues : gases.length ? t.review.blood.title : doubtful.length ? t.review.columnRole : samples.length ? t.review.sameDay(samples.length) : odd.length ? t.review.dayOdd : undated.length ? t.review.columnDay(undated.length) : same.length ? t.review.sameSample : t.review.dateAndLab}</h2>
      {same.map((one) => {
        const other = reports.find((each) => each.id === one.report)
        return (
          <div key={`${one.report}${one.day}${one.other_day}`} className="mt-3 rounded-lg border border-edge px-4 py-3">
            <p className="max-w-[60ch]">{t.review.sameSampleText(one.count ?? 0, other?.file_name ?? '', date(one.day!), date(one.other_day!))}</p>
            <div className="mt-2.5 flex flex-wrap gap-2.5">
              <Button look="primary" disabled={busy} onClick={() => void answerSame(one, true)}>{t.review.sameSampleYes(date(one.use!))}</Button>
              <Button disabled={busy} onClick={() => void answerSame(one, false)}>{t.review.sameSampleNo}</Button>
            </div>
          </div>
        )
      })}
      {onlySame && (
        <>
          <Message text={error} />
          <Button look="link" onClick={() => setDateToo(true)}>{t.review.dayWrong}</Button>
        </>
      )}
      {doubts.filter((one) => one.code !== 'same_sample').map((one) => (
        <p key={`${one.code}${one.page ?? ''}`} className="mt-1.5 max-w-[60ch]">
          {one.code === 'name_differs' ? t.review.nameDiffers(one.printed ?? '') : one.code === 'date_order' ? t.review.dateOrder : one.code === 'same_values' ? t.review.sameValuesText(one.page ?? 1) : one.code === 'same_day' ? t.review.sameDayText : one.code === 'day_odd' ? t.review.dayOddText : one.code === 'column_day' ? t.review.columnDayText : one.code === 'column_role' ? t.review.columnRoleText : one.code === 'blood_kind' ? t.review.blood.text : one.code === 'text_differs' ? (one.rows ? t.review.textDiffersRows : t.review.textDiffers)(one.page ?? 1, one.count ?? 0) : t.review.birthDiffers(one.printed ? date(one.printed) : '')}
        </p>
      ))}
      {wrongPerson && <p className="mt-1.5 max-w-[60ch] text-[13px] text-quiet">{t.review.wrongPerson}</p>}
      {!report.date && <p className="mt-1.5 max-w-[60ch]">{t.review.noDate}</p>}
      {!onlySame && <form className={FORM} onSubmit={onSubmit(() => send(false))} onChange={forget}>
        {twins.map((question) => {
          const entries = twinValues(question)
          const [first, ...others] = (question.samples ?? []).map((sample) => entries.filter((one) => one.printed.sample === sample.id))
          const all = [first ?? [], ...others]
          // The same test can stand in several rows: the second one of a column belongs to the second row.
          const place = (list: Entry[], one: Entry) => `${one.printed.name} ${list.filter((other) => other.printed.name === one.printed.name).indexOf(one)}`
          const rows = [...new Set(all.flatMap((list) => list.map((one) => place(list, one))))]
          return (
            <div key={question.page} className="col-span-full overflow-x-auto">
              <table className="w-full">
                <thead>
                  <tr className="text-left text-[13px] text-quiet">
                    <th scope="col" className="py-1.5 pr-3 font-medium">{t.values.marker}</th>
                    {(question.samples ?? []).map((sample, index) => (
                      <th key={sample.id} scope="col" className="py-1.5 pr-2 font-medium">{t.review.sampleName(index + 1, sample.header)}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => {
                    const cells = all.map((list) => list.find((one) => place(list, one) === row))
                    const name = cells.find(Boolean)?.printed.name ?? ''
                    return (
                      <tr key={row} className="border-t border-line">
                        <th scope="row" className="min-w-[92px] py-1.5 pr-3 text-left font-normal break-words">
                          {name} <span className="text-[13px] text-quiet">{cells.find(Boolean)?.printed.unit}</span>
                        </th>
                        {cells.map((one, index) => (
                          <td key={index} className="py-1.5 pr-2">
                            {one && 'value' in one.content && (
                              <input
                                aria-label={`${name}, ${t.review.sampleName(index + 1, '')}`}
                                className="field min-w-[84px]"
                                autoComplete="off"
                                maxLength={200}
                                required
                                disabled={references.includes(one.printed.sample ?? '')}
                                value={typed[one.id] ?? one.content.value}
                                onChange={(event) => setTyped({ ...typed, [one.id]: event.target.value })}
                              />
                            )}
                          </td>
                        ))}
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )
        })}
        {[...new Map(twins.flatMap((one) => one.samples ?? []).map((one) => [one.id, one])).values()].map((one, index) => (
          <SelectField
            key={one.id}
            className="max-sm:col-span-full"
            label={t.review.sampleName(index + 1, one.header)}
            value={references.includes(one.id) ? 'skip' : 'use'}
            onPick={(role) => setReferences(role === 'skip' ? [...references, one.id] : references.filter((id) => id !== one.id))}
            options={[['use', t.review.sampleThere], ['skip', t.review.sampleNotThere]]}
          />
        ))}
        {gases.some((one) => one.values === 'venous') && <p className="col-span-full max-w-[60ch]">{t.review.blood.low}</p>}
        {gases.map((one, index) => (
          <div key={one.id} className="col-span-full">
            {gases.length > 1 && <h3 className="font-semibold">{t.review.blood.sample(index + 1, one.header)}</h3>}
            <p className="break-words tabular-nums">{one.examples?.join('; ')}</p>
            <ul className="mt-1 mb-2 max-w-[60ch] list-disc pl-5">
              <li>{t.review.blood.said[one.said ?? 'nothing']}</li>
              {one.ranges && <li>{t.review.blood.ranges[one.ranges]}</li>}
              {one.values && <li>{t.review.blood.values[one.values]}</li>}
            </ul>
            <SelectField
              label={gases.length > 1 ? t.review.blood.which(one.header || `${index + 1}`) : t.review.blood.label}
              required
              value={blood[one.id] ?? ''}
              onPick={(kind) => setBlood({ ...blood, [one.id]: kind })}
              options={[['', t.review.blood.choose], ['arterial', t.review.blood.arterial], ['venous', t.review.blood.venous], ['unsure', t.review.blood.unsure]]}
            />
          </div>
        ))}
        {doubtful.map((one) => (
          <SelectField
            key={one.id}
            className="col-span-full"
            label={t.review.columnHolds(one.header || '–', (one.examples ?? []).join('; '))}
            value={references.includes(one.id) ? 'range' : 'result'}
            onPick={(role) => setReferences(role === 'range' ? [...references, one.id] : references.filter((id) => id !== one.id))}
            options={[['result', t.review.roles.result], ['range', t.review.roles.rangeSkip]]}
          />
        ))}
        {odd.map((one, index) => (
          <div key={oddKey(one)} className="col-span-full grid grid-cols-2 items-start gap-3">
            <TextField
              label={t.review.sampleDayOf(index + 1, one.header)}
              help={t.review.dayRead(date(one.date!))}
              type="date"
              required={!references.includes(one.id)}
              disabled={references.includes(one.id)}
              max={today()}
              value={days[oddKey(one)] ?? ''}
              onChange={(event) => setDays({ ...days, [oddKey(one)]: event.target.value })}
            />
            {one.id && (
              <SelectField
                label={t.review.sampleName(index + 1, one.header)}
                value={references.includes(one.id) ? 'skip' : 'use'}
                onPick={(role) => setReferences(role === 'skip' ? [...references, one.id] : references.filter((id) => id !== one.id))}
                options={[['use', t.review.sampleThere], ['skip', t.review.sampleNotThere]]}
              />
            )}
          </div>
        ))}
        {undated.map((one) => (
          <div key={one.id} className="col-span-full grid grid-cols-2 items-start gap-3">
            <p className="col-span-full break-words">
              <strong className="font-semibold">{one.header || t.review.columnNoHeading}</strong>
              <span className="block text-[13px] text-quiet tabular-nums">{one.examples?.join('; ')}</span>
            </p>
            <TextField
              label={t.review.columnDayOf(one.header)}
              type="date"
              required={!references.includes(one.id)}
              disabled={references.includes(one.id)}
              max={today()}
              value={references.includes(one.id) ? '' : dayOf(one)}
              onChange={(event) => setDays({ ...days, [one.id]: event.target.value })}
            />
            {/* The question whether it holds results at all has the same answer. */}
            {!doubtful.some((each) => each.id === one.id) && (
              <SelectField
                label={t.review.columnUse}
                value={references.includes(one.id) ? 'skip' : 'use'}
                onPick={(role) => setReferences(role === 'skip' ? [...references, one.id] : references.filter((id) => id !== one.id))}
                options={[['use', t.review.columnImport], ['skip', t.review.columnSkip]]}
              />
            )}
          </div>
        ))}
        {samples.map((one, index) => (
          <TextField
            key={one.id}
            label={t.review.sampleTime(index + 1, one.header)}
            type="time"
            value={times[one.id] ?? ''}
            onChange={(event) => setTimes({ ...times, [one.id]: event.target.value })}
          />
        ))}
        <TextField label={t.values.date} type="date" required max={today()} value={day} onChange={(event) => setDay(event.target.value)} />
        <SelectField label={t.review.dateIs} value={source} onPick={setSource} options={[['sample', t.review.sampleDay], ['report', t.review.reportDay]]} />
        <TextField className="col-span-full" label={t.review.lab} maxLength={120} value={lab} onChange={(event) => setLab(event.target.value)} />
        <div className="col-span-full grid justify-items-start gap-3">
          <Message text={error} />
          <Doubts doubts={typing} busy={busy} onSave={() => void send(true)} />
          <Button type="submit" look="primary" disabled={busy}>{wrongPerson ? t.review.belongs(person.name) : compare || twins.length ? t.review.compared : t.common.save}</Button>
        </div>
      </form>}
    </>
  )
}

function useQuestionText() {
  const { t, number } = useWords()
  const { knowledge } = usePerson()
  return (one: Question, entry: Entry): string => {
    const words = t.review.questions
    const usual = typeof one.usual === 'number' ? `${number(one.usual)} ${one.unit ?? ''}`.trim() : ''
    const pair = (text: string | undefined, unit: string | null | undefined) => [text, unit].filter(Boolean).join(' ')
    switch (one.code) {
      case 'decimal_point': return usual ? words.decimal(entry.printed.value, usual) : words.decimalNew
      case 'readings_differ': return one.other ? words.readings(printedText(entry.printed.value, entry.printed.unit, entry.printed.range), printedText(...one.other)) : words.readingsOnce
      case 'unit_unknown': return one.missing ? words.unitMissing(String(one.usual ?? '')) : words.unitUnknown
      case 'unit_unusual': return words.unitUnusual(String(one.usual ?? ''))
      case 'range_odd': return one.same ? words.rangeSame : one.reversed ? words.rangeReversed : words.rangeOdd
      case 'words': return words.words
      case 'not_in_row': return words.not_in_row(one.suggest?.value ?? '', one.column ?? '')
      case 'columns': return words.columns(one.header ?? '')
      case 'hard_to_read': return one.unreadable ? words.unreadable : words.hard
      case 'duplicate': return one.here ? words.twiceHere(pair(one.text, one.unit)) : one.same ? words.duplicateSame : words.duplicateOther(pair(one.text, one.unit))
      case 'differs_from_saved': return words.differs(printedText(one.saved?.value, one.saved?.unit, one.saved?.range), printedText(entry.printed.value, entry.printed.unit, entry.printed.range))
      case 'marker_meant': return words.markerMeant(entry.printed.name ?? '', knowledge.marker(one.marker ?? null))
      case 'marker_likely': return words.markerLikely(entry.printed.name ?? '', knowledge.marker(one.marker ?? null))
      case 'word_meant': return words.wordMeant(
        [one.value && entry.printed.value, one.range && entry.printed.range].filter(Boolean).join(', '),
        [one.value, one.range].filter(Boolean).join(', '),
      )
      case 'marker_unknown': return words.marker_unknown(knowledge.marker(null, entry.printed.name))
      default: return words[one.code as 'not_in_text'] ?? one.code
    }
  }
}

const withUnit = (value: string, unit: string) => [value, unit].filter(Boolean).join(' ')

const printedText = (value = '', unit = '', range = '') => withUnit(value || '–', unit) + (range ? ` (${range})` : '')

function EntryPanel(props: { onConfirmed: () => Promise<void>; entry: Entry; report: Detail; path: string; answered: boolean; onNext?: () => void; onDone: () => Promise<void>; onKept: () => Promise<void> }) {
  const { t } = useWords()
  const { knowledge } = usePerson()
  const { entry, report } = props
  const nameOf = useEntryName()
  const explain = useQuestionText()
  const suggestion = entry.decision === null && !entry.edited ? entry.questions.find((one) => one.suggest)?.suggest : undefined
  // The form always shows what its first button saves, so a suggestion is filled in.
  const [start] = useState(() =>
    suggestion && 'value' in entry.content ? { ...entry.content, value: suggestion.value } : entry.content)
  const [content, setContent] = useState(start)
  const [changing, setChanging] = useState(false)
  const { busy, error, run, save, doubts, forget } = useSave()
  const [sent, setSent] = useState(start)
  const path = `${props.path}/entries/${entry.id}`
  const similar = entry.questions.flatMap((one) => one.similar ?? []).filter((id) => knowledge.markers.has(id))
  const changed = JSON.stringify(content) !== JSON.stringify(start)
  const decide = async (decision: Entry['decision'], now = content, confirmed = false) => {
    const body = { decision, [entry.kind]: decision === 'use' ? now : null }
    setSent(now)
    await save((sure) => put(path, { ...body, confirmed: sure }), confirmed, async () => {
      setChanging(false)
      await (!decision ? props.onKept() : ai ? props.onConfirmed() : props.onDone())
    })
  }
  const isValue = entry.kind === 'value'
  const ai = answeredByAi(entry)
  const closed = entry.decision !== null && (props.answered || entry.questions.length > 0) && !changing
  const saved = entry.content
  const showDate = Boolean(content.date) || entry.questions.some((one) => one.code === 'columns')
  return (
    <>
      <h2 className={TITLE}>{nameOf(entry)}</h2>
      {entry.decision && !closed && (
        <p className="mt-1.5 font-medium">{entry.decision === 'use' ? t.review.willBeSaved : t.review.leftOut}</p>
      )}
      {entry.questions.length ? (
        <ul className={`mt-1.5 grid max-w-[60ch] gap-1.5 ${closed ? 'text-quiet' : ''}`}>
          {entry.questions.filter((one) => !(ai && one.code === 'finding')).map((one) => <li key={one.code}>{explain(one, entry)}</li>)}
        </ul>
      ) : (
        !entry.by_hand && !closed && <p className="mt-1.5 text-quiet">{t.review.noDoubt}</p>
      )}
      {!closed && !entry.by_hand && entry.questions.some((one) => ABOUT_THE_NAME.includes(one.code)) && (
        <p className="mt-1.5 max-w-[60ch] text-[13px] text-quiet">{t.review.nameOnce}</p>
      )}
      {entry.no_range && <p className="mt-1.5 max-w-[60ch] text-[13px] text-quiet">{t.review.noRange}</p>}
      {!entry.by_hand && (
        <div className="mt-3.5">
          {isValue ? <Printed text={entry.printed} /> : <blockquote className="paper whitespace-pre-line">{entry.printed.quote}</blockquote>}
        </div>
      )}
      {suggestion && 'value' in saved && (
        <Notice className="mt-3.5">
          <span className="block text-[13px] text-quiet">{t.review.suggestion}</span>
          <strong className="font-semibold">{withUnit(suggestion.value, saved.unit)}</strong> {t.review.insteadOf(withUnit(saved.value, saved.unit))}
        </Notice>
      )}
      {closed && (
        <>
          <Answered
            good={entry.decision === 'use'}
            ai={ai}
            accepted={accepted(entry)}
            title={accepted(entry) ? t.review.acceptAll.markTitle : ai ? t.review.ai.answeredTitle : !wasAsked(entry) && !props.answered ? t.review.leftOut : entry.decision === 'use' ? t.review.answeredSaved : t.review.answeredOut}
            text={[
              ai && entry.ai?.marker !== undefined && nameOf(entry),
              entry.decision === 'use' && 'value' in saved && withUnit(saved.value, saved.unit) + (saved.range ? ` (${saved.range})` : ''),
              ai && !isValue && nameOf(entry),
            ].filter(Boolean).join(': ') || undefined}
            onConfirm={ai ? () => void decide('use', saved) : undefined}
            busy={busy}
            // As a question it comes back whole, with its suggestion.
            onChange={() => (entry.questions.length > 0 ? void decide(null) : setChanging(true))}
            onNext={props.onNext}
          />
          <Message text={error} />
        </>
      )}
      {entry.ai?.state === 'unsure' && isOpen(entry) && (
        <AiHint answer={entry.ai} entry={entry} content={content} onUse={(part) => setContent({ ...content, ...part })} />
      )}
      {!closed && similar.length > 0 && 'marker_id' in content && !content.marker_id && (
        <div className="mt-3.5 flex flex-wrap items-center gap-2">
          <span className="text-[13px] text-quiet">{t.review.similar}</span>
          {similar.map((id) => (
            <Button key={id} onClick={() => setContent({ ...content, marker_id: id, name: knowledge.marker(id) })}>{knowledge.marker(id)}</Button>
          ))}
        </div>
      )}
      {!closed && <form className={FORM} onSubmit={onSubmit(() => decide('use'))} onChange={forget}>
        {'value' in content
          ? <ResultFields text={content} openMarker={asksFasting(entry, content) ? `${content.name} (${t.values.fastingOpen})` : undefined} onChange={(one) => setContent({ ...content, ...one })} />
          : <FindingFields text={content as FindingText} onChange={(one) => setContent({ ...content, ...one })} withQuote />}
        {(showDate || !isValue) && (
          <TextField className={isValue ? '' : 'col-span-full'} label={t.review.ownDay} help={t.review.ownDayHelp} type="date" max={today()} value={content.date ?? ''} onChange={(event) => setContent({ ...content, date: event.target.value || null })} />
        )}
        {isValue && (showDate || Boolean(content.time) || entry.questions.some((one) => one.code === 'duplicate')) && (
          <TimeField value={content.time ?? null} onChange={(time) => setContent({ ...content, time })} />
        )}
        <div className="col-span-full grid gap-3">
          <Message text={error} />
          <Doubts doubts={doubts} value={'value' in sent ? sent.value : ''} busy={busy} onSave={() => void decide('use', sent, true)} />
          <div className="flex flex-wrap items-center gap-2.5">
            {'marker_id' in content && asksFasting(entry, content) ? (
              ([['glucose_fasting', t.review.fasting.yes], ['glucose', t.review.fasting.no]] as const).map(([id, label]) => (
                <Button key={id} disabled={busy} onClick={() => void decide('use', { ...content, marker_id: id, name: t.review.fasting.names[id] })}>{label}</Button>
              ))
            ) : suggestion && !changed && 'value' in saved ? (
              <>
                <Button type="submit" look="primary" disabled={busy}>{t.review.useSuggestion(withUnit(suggestion.value, saved.unit))}</Button>
                <Button disabled={busy} onClick={() => decide('use', saved)}>{t.review.asReadValue(withUnit(saved.value, saved.unit))}</Button>
              </>
            ) : (
              <Button type="submit" look="primary" disabled={busy}>
                {changed ? t.review.saveCorrection : isValue ? t.review.asRead : t.review.confirmFinding}
              </Button>
            )}
            {entry.decision !== 'skip' && <Button disabled={busy} onClick={() => decide('skip')}>{t.review.dont}</Button>}
            {entry.by_hand && !entry.item_id && (
              <Button look="danger" disabled={busy} onClick={() => run(async () => { await remove(path); await props.onDone() })}>{t.common.remove}</Button>
            )}
          </div>
          {!report.date && <p className="text-[13px] text-quiet">{t.review.dateFirst}</p>}
        </div>
      </form>}
    </>
  )
}

function NewEntry(props: { kind: 'value' | 'finding'; page: number; path: string; onDone: () => Promise<void> }) {
  const { t } = useWords()
  const empty = { marker_id: null, name: '', value: '', unit: '', range: '', note: '' }
  const [value, setValue] = useState<ResultText>(empty)
  const [finding, setFinding] = useState<FindingText>({ title: '', quote: '', area: 'other', follow_up: 'none', due: null, note: '' })
  const [saved, setSaved] = useState(false)
  const { busy, error, save, doubts, forget } = useSave()
  const isValue = props.kind === 'value'
  const send = async (confirmed: boolean) => {
    setSaved(false)
    await save((sure) => post(`${props.path}/entries`, { page: props.page, [props.kind]: isValue ? value : finding, confirmed: sure }), confirmed, async () => {
      setValue(empty)
      setFinding({ ...finding, title: '', quote: '' })
      setSaved(true)
      await props.onDone()
    })
  }
  return (
    <>
      <h2 className={TITLE}>{isValue ? t.review.addValue : t.review.addFinding}</h2>
      <p className="mt-1.5 text-quiet">{t.review.addText}</p>
      <form className={FORM} onSubmit={onSubmit(() => send(false))} onChange={forget}>
        {isValue ? <ResultFields text={value} onChange={(one) => { setValue(one); setSaved(false) }} /> : <FindingFields text={finding} onChange={setFinding} withQuote />}
        <div className="col-span-full grid justify-items-start gap-3">
          <Message text={error} />
          <Doubts doubts={doubts} value={value.value} busy={busy} onSave={() => void send(true)} />
          <Message good text={saved ? t.results.added : null} />
          <Button type="submit" look="primary" disabled={busy}>{t.review.add}</Button>
        </div>
      </form>
    </>
  )
}
