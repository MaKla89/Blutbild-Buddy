import { type DragEvent, useRef, useState } from 'react'
import { useNavigate, useParams } from 'react-router'
import { getFile, isActive, post, type Report } from '../api'
import { usePerson, useTasks, useUploads } from '../data'
import { reason, useWords } from '../i18n'
import { UPLOAD_FILES, useSendFiles } from '../Shell'
import { Button, LinkButton, Message, Notice, PageTitle, useAction } from '../ui'
import { AiToReview } from './ai-notice'
import { ReportPage } from './review'

export function Reports() {
  const { '*': id } = useParams()
  const { reports } = usePerson()
  const report = reports.find((one) => one.id === id)
  return report ? <ReportPage key={report.id} report={report} /> : <ReportList />
}

const NOT_NOW = 'bb-skipped'
const skipped = (): string[] => JSON.parse(sessionStorage.getItem(NOT_NOW) ?? '[]') as string[]
export function skip(ids: string[]) {
  sessionStorage.setItem(NOT_NOW, JSON.stringify([...new Set([...skipped(), ...ids])]))
}

export const reportName = (report: Report, date: (iso: string) => string) =>
  report.date ? date(report.date) : report.file_name

function ReportList() {
  const { t, date } = useWords()
  const { reports, canEdit, to } = usePerson()
  const [, redraw] = useState(0)
  const ready = reports.filter((one) => one.state === 'review' && !skipped().includes(one.id))
  const running = reports.filter((one) => one.task)
  const next = ready[0]
  const fromHome = reports.filter((one) => one.state === 'home' && !one.task)
  const forAi = reports.filter((one) => one.state === 'review' && !one.task && !one.live && one.open > 0)
  return (
    <>
      <PageTitle>{t.nav.reports}</PageTitle>
      {next && canEdit && (
        <section className="mt-4.5 flex flex-wrap items-center justify-between gap-x-6 gap-y-3 rounded-lg border border-accent px-5 py-4">
          <div className="min-w-0 flex-[1_1_300px]">
            <h2 className="text-[17px] font-semibold break-words">
              {ready.length === 1 ? t.reports.ready(reportName(next, date), Boolean(next.date)) : t.reports.readyMany(ready.length)}
            </h2>
            <p className="text-quiet">
              {t.reports.found(ready.reduce((sum, one) => sum + one.entries, 0), ready.reduce((sum, one) => sum + one.open, 0))}{' '}
              {ready.some((one) => one.live) ? t.reports.someLive : t.reports.nothingYet}
            </p>
          </div>
          <div className="flex flex-wrap gap-2.5">
            <LinkButton look="primary" to={to(`reports/${next.id}`)}>{t.reports.reviewNow}</LinkButton>
            <Button onClick={() => { skip(ready.map((one) => one.id)); redraw((count) => count + 1) }}>{t.reports.later}</Button>
          </div>
        </section>
      )}
      {canEdit && fromHome.map((one) => <FromHome key={one.id} report={one} named />)}
      {canEdit && forAi.length > 0 && <AiReviewOfAll count={forAi.length} questions={forAi.reduce((sum, one) => sum + one.open, 0)} />}
      <AiToReview className="mt-4.5" />
      <div className="mt-4.5 flex flex-wrap gap-4">
        {canEdit && <DropZone />}
        {running.map((one) => <Progress key={one.id} report={one} />)}
      </div>
      <Uploading />
      {canEdit && reports.some((one) => one.state === 'done') && (
        <p className="mt-5 flex flex-wrap items-center gap-x-3 text-quiet">
          {t.recheck.fromReports} <LinkButton to={to('results/check')}>{t.recheck.title}</LinkButton>
        </p>
      )}
      {reports.length > 0 ? (
        <ul className="mt-3 border-t border-edge">
          {reports.map((one) => (
            <li key={one.id} className="flex min-h-16 flex-wrap items-center gap-x-6 gap-y-1 border-b border-line py-2">
              <span className="min-w-0 flex-[2_1_200px] break-words">
                <span className="font-medium">{reportName(one, date)}</span>
                <span className="block text-[13px] text-quiet">{one.date ? one.file_name : t.reports.noDate}</span>
              </span>
              <span className="min-w-0 flex-[1_1_140px] break-words text-quiet max-sm:hidden">{one.lab}</span>
              <span className={`flex-[1_1_180px] ${one.state === 'review' ? 'font-semibold' : ''}`}>
                {t.reports.states[one.task?.state === 'no_model' ? 'no_model' : one.state]}
                <span className="block text-[13px] font-normal text-quiet">
                  {one.state === 'done' ? t.reports.saved(one.results)
                    : one.state === 'review' ? t.reports.open(one.open)
                    : one.state === 'home' ? one.home.map((kind) => t.results.tabs[kind]).join(', ')
                    : one.state === 'failed' && one.error ? reason(t, one.error) : ''}
                </span>
                {one.by_ai > 0 && <span className="block text-[13px] font-normal text-ai">{t.reports.aiCounts(one.by_ai)}</span>}
              </span>
              <LinkButton className="min-w-16" to={to(`reports/${one.id}`)} aria-label={`${one.state === 'review' && canEdit ? t.reports.review : t.reports.openIt}: ${reportName(one, date)}`}>
                {one.state === 'review' && canEdit ? t.reports.review : t.reports.openIt}
              </LinkButton>
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-6 text-quiet">{t.reports.none}</p>
      )}
    </>
  )
}

/** Readings from home have their own import. A person decides whether the file belongs there. */
export function FromHome(props: { report: Report; named?: boolean }) {
  const { t } = useWords()
  const { base, person, reload, to } = usePerson()
  const { refresh, model } = useTasks()
  const { moveToImport } = useUploads()
  const navigate = useNavigate()
  const { busy, error, run } = useAction()
  const { report } = props
  const path = `${base}/reports/${report.id}`
  const kinds = report.home.map((kind) => t.results.tabs[kind])
  const open = () => run(async () => {
    const file = await getFile(`${path}/file`, report.file_name)
    moveToImport(person.id, report.id, file, report.home)
    navigate(to(`results/${report.home[0]}`))
  })
  const read = () => run(async () => {
    await post(`${path}/read?as_report=true`)
    await Promise.all([refresh(), reload()])
  })
  return (
    <section className="mt-4.5 rounded-lg border border-accent px-5 py-4">
      <h2 className="text-[17px] font-semibold break-words">{t.reports.home.title(props.named ? report.file_name : '')}</h2>
      <p className="mt-1 max-w-[80ch] text-quiet">{t.reports.home.text(kinds)}</p>
      <Message text={error} />
      <div className="mt-3 flex flex-wrap gap-2.5">
        <Button look="primary" disabled={busy} onClick={() => void open()}>{t.reports.home.open}</Button>
        <Button disabled={busy || !model} onClick={() => void read()}>{t.reports.home.read}</Button>
      </div>
    </section>
  )
}

/** One sentence, and the rest for whoever wants to know. */
export function AiReviewText() {
  const { t } = useWords()
  return (
    <>
      <p className="mt-1 max-w-[80ch] text-quiet">{t.review.ai.short}</p>
      <details className="max-w-[80ch] text-quiet">
        <summary className="min-h-11 w-fit cursor-pointer content-center text-[13px]">{t.review.ai.how}</summary>
        <p>{t.review.ai.text}</p>
      </details>
    </>
  )
}

/** Starts one AI review for each report. Without a model there is nothing to offer. */
function AiReviewOfAll(props: { count: number; questions: number }) {
  const { t } = useWords()
  const { base, reload } = usePerson()
  const { model, refresh } = useTasks()
  const { busy, error, run } = useAction()
  if (!model) return null
  return (
    <section className="mt-4.5 rounded-lg border border-ai px-5 py-4">
      <h2 className="font-semibold">{t.review.ai.titleAll(props.count, props.questions)}</h2>
      <AiReviewText />
      <Message text={error} />
      <Button className="mt-3" disabled={busy} onClick={() => run(async () => { await post(`${base}/reports/ai_review`); await Promise.all([refresh(), reload()]) })}>
        {props.count === 1 ? t.review.ai.start : t.review.ai.startAll}
      </Button>
    </section>
  )
}

function DropZone() {
  const { t } = useWords()
  const { person } = usePerson()
  const send = useSendFiles(person.id)
  const { model } = useTasks()
  const input = useRef<HTMLInputElement>(null)
  const [over, setOver] = useState(false)
  const drag = (inside: boolean) => (event: DragEvent) => {
    event.preventDefault()
    setOver(inside)
  }
  return (
    <section
      onDragOver={drag(true)}
      onDragLeave={drag(false)}
      onDrop={(event) => {
        event.preventDefault()
        setOver(false)
        send([...event.dataTransfer.files])
      }}
      className={`min-w-0 flex-[1_1_320px] rounded-lg border border-dashed px-5 py-4.5 ${over ? 'border-accent bg-surface' : 'border-edge'}`}
    >
      <h2 className="font-semibold">{t.reports.drop}</h2>
      <p className="mt-0.5 max-w-[56ch] text-quiet">{t.reports.dropText}</p>
      {!model && <p className="mt-1.5 max-w-[56ch] text-[13px]">{t.reports.noModel}</p>}
      <Button className="mt-3" onClick={() => input.current?.click()}>{t.reports.choose}</Button>
      <input
        ref={input}
        type="file"
        multiple
        hidden
        accept={UPLOAD_FILES}
        onChange={(event) => {
          send([...(event.target.files ?? [])])
          event.target.value = ''
        }}
      />
    </section>
  )
}

function Uploading() {
  const { t, problem } = useWords()
  const { person, to } = usePerson()
  const { uploads, forget } = useUploads()
  const mine = uploads.filter((one) => one.personId === person.id && one.state !== 'done')
  return (
    <div role="status" className="grid gap-3">
      {mine.map((one) => (
        <Notice key={one.id} className="mt-3 flex flex-wrap items-center justify-between gap-x-6">
          <p className="min-w-0 break-words">
            <strong className="font-semibold">{one.name}</strong>{' '}
            {one.state === 'sending' ? t.reports.sending : <span className="text-bad">{problem(one.error)}</span>}
          </p>
          {one.state === 'failed' && (
            <span className="flex gap-x-5">
              {one.error?.code === 'file_unknown' && (
                <>
                  <LinkButton to={to('results/pressure')}>{t.pressure.import}</LinkButton>
                  <LinkButton to={to('results/glucose')}>{t.glucose.import}</LinkButton>
                </>
              )}
              {one.error?.details.report && <LinkButton to={to(`reports/${one.error.details.report}`)}>{t.reports.openIt}</LinkButton>}
              <Button look="link" onClick={() => forget(one.id)}>{t.common.close}</Button>
            </span>
          )}
        </Notice>
      ))}
    </div>
  )
}

/** What the worker does with a report right now. */
export function Progress(props: { report: Report }) {
  const { t, dateTime } = useWords()
  const { base, canEdit, reload } = usePerson()
  const { tasks, refresh } = useTasks()
  const { busy, error, run } = useAction()
  const { report } = props
  // The list of tasks is newer than the list of reports.
  const task = tasks.find((one) => one.report_id === report.id && isActive(one)) ?? report.task
  if (!task) return null
  const then = async () => void (await Promise.all([refresh(), reload()]))
  const total = task.total ?? 0
  const ai = task.kind === 'review'
  return (
    <section className="min-w-0 flex-[1_1_320px] rounded-lg bg-surface px-5 py-4.5">
      <h2 className="font-semibold break-words">{ai ? t.reports.aiReviewing(report.file_name) : t.reports.reading(report.file_name)}</h2>
      <p role="status" className="mt-0.5 text-quiet">
        {task.state === 'no_model'
          ? `${reason(t, task.error ?? 'unreachable')} ${task.next_try_at ? t.tasks.nextTry(dateTime(task.next_try_at)) : ''}`
          : task.state === 'waiting' ? t.reports.waits
          : total ? (ai ? t.reports.aiQuestion : t.reports.page)(Math.min(task.done + 1, total), total)
          : ai ? t.reports.aiPreparing : t.reports.preparing}
      </p>
      {total > 0 && (
        <div className="mt-2.5 h-1 overflow-hidden rounded bg-line" aria-hidden="true">
          <div className="h-full bg-text" style={{ width: `${(task.done / total) * 100}%` }} />
        </div>
      )}
      <Message text={error} />
      {canEdit && (
        <div className="mt-1 flex flex-wrap gap-x-5">
          {task.state === 'no_model' && task.error !== 'not_configured' && (
            <Button look="link" disabled={busy} onClick={() => run(() => post('/tasks/try').then(then))}>{t.tasks.tryNow}</Button>
          )}
          {task.state === 'no_model' && !ai && (
            <Button look="link" disabled={busy} onClick={() => run(() => post(`${base}/reports/${report.id}/by_hand`).then(then))}>{t.reports.byHand}</Button>
          )}
          <Button look="link" disabled={busy || task.stop} onClick={() => run(() => post(`${base}/reports/${report.id}/stop`).then(then))}>
            {task.stop ? t.tasks.stopping : t.tasks.stop}
          </Button>
        </div>
      )}
    </section>
  )
}
