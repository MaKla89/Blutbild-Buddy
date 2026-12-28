import { type ReactNode, useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { isIncomplete, post, remove, type TaskState } from '../api'
import type { AreaId } from '../BodyMap'
import { useLoad, usePerson, useTasks } from '../data'
import { reason, useWords } from '../i18n'
import { Button, FormDialog, LinkButton, Message, Notice, onSubmit, PageTitle, useAction } from '../ui'
import { Dot, trendPage, useValues } from '../values'

type Conversation = { id: string; title: string; areas: string[]; updated_at: string }
type Turn = {
  id: number
  role: 'user' | 'assistant'
  text: string
  sources: string[]
  state: TaskState
  error: string | null
  task_id: string | null
}
type Opened = Conversation & { messages: Turn[] }

export function Assistant() {
  const { t, dateTime } = useWords()
  const { base, everything, to } = usePerson()
  const { model, ended } = useTasks()
  const { '*': id = '' } = useParams()
  const { data: list, reload } = useLoad<Conversation[]>(`${base}/conversations`)
  const { data, error, reload: again } = useLoad<Opened>(id ? `${base}/conversations/${id}` : null)
  const { problem } = useWords()
  useEffect(() => {
    void again()
  }, [ended, again])
  const empty = !everything.results.length && !everything.findings.length && !everything.readings && !everything.glucose_readings
  return (
    <div className="flex flex-wrap items-start gap-x-12 gap-y-7">
      <nav aria-label={t.assistant.earlier} className={`min-w-0 flex-[1_1_240px] lg:max-w-[300px] ${id ? 'max-lg:hidden' : 'max-lg:order-last'}`}>
        <LinkButton look="normal" to={to('assistant')} className="w-full justify-center max-lg:hidden">{t.assistant.new}</LinkButton>
        {list && list.length > 0 && (
          <>
            <h2 className="mt-4 mb-1 px-3 text-[13px] font-medium text-quiet">{t.assistant.earlier}</h2>
            <ul>
              {list.map((one) => (
                <li key={one.id}>
                  <Link to={to(`assistant/${one.id}`)} aria-current={one.id === id ? 'page' : undefined} className={`block min-h-11 rounded-md px-3 py-2 break-words hover:bg-surface ${one.id === id ? 'bg-surface font-semibold' : ''}`}>
                    {one.title}
                    <span className="block text-[13px] font-normal text-quiet">{dateTime(one.updated_at)}</span>
                  </Link>
                </li>
              ))}
            </ul>
          </>
        )}
        <p className="mt-3 px-3 text-[13px] text-quiet">{t.assistant.private}</p>
      </nav>
      <div className="min-w-0 flex-[999_1_min(520px,100%)]">
        {id && <LinkButton to={to('assistant')} className="lg:hidden">{t.assistant.back}</LinkButton>}
        {!model && <Notice className="mb-4">{t.texts.noModel}</Notice>}
        {id && error ? <p role="alert">{problem(error)}</p>
          : id && !data ? <p className="text-quiet">{t.common.loading}</p>
          : <Talk key={id} opened={id ? data : null} locked={!model || empty} onChange={async () => void (await Promise.all([reload(), again()]))} />}
      </div>
    </div>
  )
}

function Talk(props: { opened: Opened | null; locked: boolean; onChange: () => Promise<void> }) {
  const { t, language, list } = useWords()
  const { base, everything, knowledge, person, reports, to } = usePerson()
  const { refresh } = useTasks()
  const navigate = useNavigate()
  const { opened } = props
  const [text, setText] = useState('')
  const [area, setArea] = useState('')
  const { busy, error, setError, run } = useAction()
  const [deleting, setDeleting] = useState(false)
  const end = useRef<HTMLDivElement>(null)
  const messages = opened?.messages ?? []
  const last = messages.at(-1)
  const writing = last?.role === 'assistant' && !last.text && ['waiting', 'running', 'no_model'].includes(last.state)
  useEffect(() => {
    if (messages.length > 2) end.current?.scrollIntoView({ block: 'nearest' })
  }, [messages.length])
  const areaName = (id: string) => t.areas[id as AreaId] ?? knowledge.area(id)

  const ask = (question: string) =>
    run(async () => {
      if (opened) {
        await post(`${base}/conversations/${opened.id}`, { text: question, language })
      } else {
        const { id } = await post<{ id: string }>(`${base}/conversations`, { text: question, language, areas: area ? [area] : [] })
        navigate(to(`assistant/${id}`))
      }
      setText('')
      await Promise.all([refresh(), props.onChange()])
    })
  const filled = everything.areas.filter((one) => one.results || one.findings.length)
  const waiting = reports.filter(isIncomplete).length
  return (
    <>
      <div className="flex flex-wrap items-start justify-between gap-x-6">
        <PageTitle>{opened?.title ?? t.assistant.title}</PageTitle>
        {opened && (
          <Button look="link" disabled={busy} onClick={() => { setError(null); setDeleting(true) }}>
            {t.assistant.delete}
          </Button>
        )}
      </div>
      {deleting && opened && (
        <FormDialog
          open
          danger
          onClose={() => setDeleting(false)}
          title={t.assistant.deleteTitle}
          text={t.assistant.deleteText}
          button={t.assistant.delete}
          busy={busy}
          error={error}
          onSubmit={() => run(async () => { await remove(`${base}/conversations/${opened.id}`); navigate(to('assistant'), { replace: true }); await props.onChange() })}
        />
      )}
      <Notice className="mt-3.5 flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
        <p className="min-w-0 flex-[1_1_260px]">
          {opened ? t.assistant.uses(opened.areas.length ? list(opened.areas.map(areaName)) : t.assistant.everything, person.name) : t.assistant.scope(person.name)}{' '}
          {waiting > 0 && t.assistant.notReviewed(waiting)}
        </p>
        {!opened && (
          <select aria-label={t.assistant.choose} value={area} onChange={(event) => setArea(event.target.value)} className="field sm:max-w-[260px]">
            <option value="">{t.assistant.all}</option>
            {filled.map((one) => <option key={one.id} value={one.id}>{areaName(one.id)}</option>)}
          </select>
        )}
      </Notice>
      <div aria-live="polite" className="mt-5 grid gap-5">
        {messages.map((one) =>
          one.role === 'user' ? (
            <p key={one.id} className="max-w-[60ch] justify-self-end rounded-xl bg-surface px-4 py-2.5 break-words whitespace-pre-line">
              <span className="sr-only">{t.assistant.you}: </span>
              {one.text}
            </p>
          ) : one.text ? (
            <Answer key={one.id} turn={one} />
          ) : (
            <div key={one.id}>
              <p className="text-quiet">
                {one.state === 'no_model' ? t.texts.waits : writing ? t.assistant.writing : `${t.assistant.failed} ${one.error ? reason(t, one.error) : ''}`}
              </p>
              {writing ? (
                <Button look="link" onClick={() => run(async () => { await post(`/tasks/${one.task_id}/stop`); await Promise.all([refresh(), props.onChange()]) })}>{t.tasks.stop}</Button>
              ) : (
                <Button look="link" disabled={busy || props.locked} onClick={() => run(async () => { await post(`${base}/conversations/${opened!.id}/again`, { language }); await Promise.all([refresh(), props.onChange()]) })}>{t.common.retry}</Button>
              )}
            </div>
          ),
        )}
      </div>
      <div ref={end} />
      {!opened && (
        <>
          <p className="max-w-[66ch]">{t.assistant.intro}</p>
          <div className="mt-3 flex flex-wrap gap-2">
            {t.assistant.examples.map((one) => (
              <button key={one} type="button" disabled={props.locked} onClick={() => setText(one)} className="min-h-11 rounded-full border border-line px-4 text-left disabled:opacity-50">
                {one}
              </button>
            ))}
          </div>
        </>
      )}
      <form className="mt-5" onSubmit={onSubmit(() => { if (text.trim()) void ask(text.trim()) })}>
        <div className="flex items-end gap-2.5">
          <textarea
            aria-label={t.assistant.question}
            placeholder={t.assistant.question}
            rows={2}
            maxLength={2000}
            value={text}
            disabled={props.locked}
            onChange={(event) => setText(event.target.value)}
            onKeyDown={(event) => {
              if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return
              event.preventDefault()
              if (text.trim() && !writing && !busy) void ask(text.trim())
            }}
            className="field min-h-[60px] resize-y py-2"
          />
          <Button type="submit" look="primary" disabled={busy || writing || props.locked || !text.trim()}>{t.assistant.ask}</Button>
        </div>
        <Message text={deleting ? null : error} />
        <p className="mt-2 text-[13px] text-quiet">{t.assistant.warning}</p>
      </form>
    </>
  )
}

/** The answer. [1] leads to the first result under it, and {below 30} is no value of the person. */
function Answer(props: { turn: Turn }) {
  const { t, date } = useWords()
  const { everything, to } = usePerson()
  const values = useValues()
  const { turn } = props
  const known = turn.sources.map((id) => everything.results.find((one) => one.id === id))
  const findings = turn.sources.map((id) => everything.findings.find((one) => `finding:${one.id}` === id))
  const parts = (text: string): ReactNode[] =>
    text.split(/(\[\d+(?:, ?\d+)*\]|\{[^{}\n]+\})/).map((part, index) =>
      index % 2 === 0 ? part
        : part.startsWith('{') ? <span key={index} className="text-quiet">({part.slice(1, -1)}*)</span>
          : <sup key={index} className="px-0.5 text-[11px] text-quiet">{part}</sup>,
    )
  return (
    <article className="max-w-[72ch]">
      <span className="sr-only">{t.assistant.answer}: </span>
      <div className="grid gap-2.5 text-base leading-[1.55] break-words">
        {turn.text.split(/\n+/).filter(Boolean).map((one, index) => <p key={index}>{parts(one)}</p>)}
      </div>
      {/\{[^{}\n]+\}/.test(turn.text) && <p className="mt-2.5 text-[13px] text-quiet">{t.assistant.general}</p>}
      {known.length > 0 && (
        <details className="mt-2.5 border-t border-line" open={known.length <= 4}>
          <summary className="min-h-11 cursor-pointer content-center text-[13px] text-quiet">{t.assistant.sources(known.length)}</summary>
          <ol>
            {known.map((one, index) => (
              <li key={turn.sources[index]} className="flex min-h-11 items-center gap-3 border-b border-line py-1">
                <span className="text-[13px] text-quiet">[{index + 1}]</span>
                {one ? (
                  <>
                    <span className="min-w-0 flex-1 break-words">
                      {values.name(one)}
                      <span className="flex items-center gap-1.5 text-[13px] text-quiet"><Dot one={one} />{values.status(one)}, {values.when(one)}</span>
                    </span>
                    <Link to={to(one.average ? trendPage(one) : `results?value=${one.id}`)} className="inline-flex min-h-11 items-center font-medium text-accent">{values.withUnit(one)}</Link>
                  </>
                ) : findings[index] ? (
                  <>
                    <span className="min-w-0 flex-1 break-words">
                      {findings[index].title}
                      <span className="block text-[13px] text-quiet">{t.assistant.finding}, {date(findings[index].date)}</span>
                    </span>
                    <Link to={to(`results/findings/${findings[index].id}`)} aria-label={t.assistant.openFinding(findings[index].title)} className="inline-flex min-h-11 items-center font-medium text-accent">{t.assistant.open}</Link>
                  </>
                ) : <span className="text-quiet">{/^(average|glucose):/.test(turn.sources[index]!) ? t.pressure.newer : t.assistant.gone}</span>}
              </li>
            ))}
          </ol>
        </details>
      )}
    </article>
  )
}
