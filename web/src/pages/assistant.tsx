import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { isIncomplete, post, remove, type Suggestion, type TaskState } from '../api'
import type { AreaId } from '../BodyMap'
import { Cited, GeneralNote, Sources } from '../cited'
import { useLoad, usePerson, useTasks } from '../data'
import { reason, useWords } from '../i18n'
import { Button, FormDialog, LinkButton, Message, Notice, onSubmit, PageTitle, useAction } from '../ui'
import { useRiskWords } from './risks'
import { SuggestionCard } from './suggestion'

type Turn = {
  id: number
  role: 'user' | 'assistant'
  text: string
  sources: string[]
  suggestions: Suggestion[]
  /** How much of the conversation had no room when this answer was written. */
  forgotten: { questions: number; answers: number } | null
  state: TaskState
  error: string | null
  task_id: string | null
}
/** The risk or the analysis where the conversation began. */
type About = { kind: 'risk' | 'holistic'; key: string }
type Conversation = { id: string; title: string; areas: string[]; about: About | null; updated_at: string }
type Opened = Conversation & { messages: Turn[] }

export function Assistant() {
  const { t, dateTime } = useWords()
  const { base, everything, to } = usePerson()
  const { model, ended } = useTasks()
  const { '*': id = '' } = useParams()
  const [search] = useSearchParams()
  const about = search.get('about')
  const begins = about === 'risk' || about === 'holistic' ? { kind: about, key: search.get('key') ?? '' } as const : null
  const { data: list, reload } = useLoad<Conversation[]>(`${base}/conversations`)
  const { data, error, reload: again } = useLoad<Opened>(id ? `${base}/conversations/${id}` : null)
  const { problem } = useWords()
  const topicOf = useTopic()
  useEffect(() => {
    void again()
  }, [ended, again])
  const empty = !everything.results.length && !everything.findings.length && !everything.readings && !everything.glucose_readings && !everything.weight_readings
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
                    {one.about && topicOf(one.about) && <span className="block text-[13px] font-normal">{topicOf(one.about)!.name}</span>}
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
          : <Talk key={id || `${search}`} opened={id ? data : null} begins={id ? null : begins} locked={!model || empty} onChange={async () => void (await Promise.all([reload(), again()]))} />}
      </div>
    </div>
  )
}

/** Its name and its page, as long as it is there. */
function useTopic() {
  const { t } = useWords()
  const { everything, text, to } = usePerson()
  const { title } = useRiskWords()
  return (about: About | null, begins = false) => {
    if (about?.kind === 'holistic')
      return !begins || text('holistic', '') ? { kind: about.kind, name: t.holistic.title, to: to('risks/holistic') } : null
    const risk = about && [...everything.risks, ...everything.settled].find((one) => one.key === about.key)
    return risk ? { kind: about.kind, name: title(risk), to: to(`risks/${encodeURIComponent(risk.key)}`) } : null
  }
}

function Talk(props: { opened: Opened | null; begins: About | null; locked: boolean; onChange: () => Promise<void> }) {
  const { t, language, list } = useWords()
  const { base, everything, knowledge, person, reports, to } = usePerson()
  const { refresh } = useTasks()
  const navigate = useNavigate()
  const { opened, begins } = props
  const about = opened?.about ?? begins
  const topic = useTopic()(about, !opened)
  const [text, setText] = useState('')
  const [area, setArea] = useState('')
  const { busy, error, setError, run } = useAction()
  const [deleting, setDeleting] = useState(false)
  const end = useRef<HTMLDivElement>(null)
  const messages = opened?.messages ?? []
  const last = messages.at(-1)
  const forgotten = messages.findLast((one) => one.role === 'assistant' && one.text)?.forgotten
  const writing = last?.role === 'assistant' && !last.text && ['waiting', 'running', 'no_model'].includes(last.state)
  useEffect(() => {
    if (messages.length > 2) end.current?.scrollIntoView({ block: 'nearest' })
  }, [messages.length])
  // The button that leads here stands far down on long pages.
  useEffect(() => {
    if (begins) scrollTo(0, 0)
  }, [])
  const areaName = (id: string) => t.areas[id as AreaId] ?? knowledge.area(id)

  const ask = (question: string) =>
    run(async () => {
      if (opened) {
        await post(`${base}/conversations/${opened.id}`, { text: question, language })
      } else {
        const { id } = await post<{ id: string }>(`${base}/conversations`, { text: question, language, areas: area ? [area] : [], about: topic ? about : null })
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
        <PageTitle>{opened?.title ?? (topic ? t.assistant.titleAbout(topic.name) : t.assistant.title)}</PageTitle>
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
          {opened && about && `${topic ? t.assistant.about(topic.name) : t.assistant.aboutGone} `}
          {opened ? t.assistant.uses(opened.areas.length ? list(opened.areas.map(areaName)) : t.assistant.everything, person.name) : t.assistant.scope(person.name)}{' '}
          {waiting > 0 && t.assistant.notReviewed(waiting)}
        </p>
        {topic && <LinkButton to={topic.to}>{t.assistant.toTopic[topic.kind]}</LinkButton>}
        {!opened && !topic && (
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
            <Answer key={one.id} turn={one} path={`${base}/conversations/${opened!.id}/messages/${one.id}/suggestions`} onChange={props.onChange} />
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
      {forgotten && <p className="mt-4 max-w-[72ch] text-[13px] text-quiet">{t.assistant.forgotten(forgotten.questions, forgotten.answers)}</p>}
      <div ref={end} />
      {!opened && (
        <>
          <p className="max-w-[66ch]">{topic ? t.assistant[topic.kind === 'risk' ? 'introRisk' : 'introHolistic'] : t.assistant.intro}</p>
          <div className="mt-3 flex flex-wrap gap-2">
            {(topic ? t.assistant[topic.kind === 'risk' ? 'examplesRisk' : 'examplesHolistic'] : t.assistant.examples).map((one) => (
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

/** The answer. [1] leads to the first result under it. */
function Answer(props: { turn: Turn; path: string; onChange: () => Promise<void> }) {
  const { t } = useWords()
  const { canEdit } = usePerson()
  const { turn } = props
  return (
    <article className="max-w-[72ch]">
      <span className="sr-only">{t.assistant.answer}: </span>
      <Cited text={turn.text} className="text-base leading-[1.55]" />
      <GeneralNote texts={[turn.text]} />
      {canEdit && turn.suggestions.map((one, index) => (
        <SuggestionCard key={index} one={one} path={`${props.path}/${index}`} onChange={props.onChange} />
      ))}
      <Sources ids={turn.sources} label={t.assistant.sources(turn.sources.length)} />
    </article>
  )
}
