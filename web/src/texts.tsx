/** Texts by the language model: showing them, and asking for new ones. */
import { useState } from 'react'
import { isActive, post, type SavedText, type Task } from './api'
import { usePerson, useTasks } from './data'
import { reason, useWords } from './i18n'
import { Button, LinkButton, Message, useAction } from './ui'

type Kind = Exclude<SavedText['kind'], 'explanation'>

export function useWriting() {
  const { t, language } = useWords()
  const { base, canEdit, person } = usePerson()
  const { model, tasks, refresh } = useTasks()
  const action = useAction()
  const start = (path: string, body: object) =>
    action.run(async () => {
      await post(path, { language, ...body })
      await refresh()
    })
  // The same kind and key also exist for other people. Explanations belong to nobody.
  const about = (one: Task, kind: SavedText['kind']) =>
    one.kind === 'texts' && one.person_id === (kind === 'explanation' ? null : person.id)
  return {
    ...action,
    model,
    canWrite: canEdit && model,
    write: (kinds: Kind[], key?: string, all = false) =>
      start(`${base}/texts`, { kinds, key, only_needed: !all }),
    explain: (markers: string[], all = false) =>
      start('/explanations', { markers, only_needed: !all }),
    task: (kind: SavedText['kind'], key: string) =>
      tasks.find(
        (one) => isActive(one) && about(one, kind) && one.items?.some(([k, name]) => k === kind && name === key),
      ),
    /** Why the last attempt failed, unless a newer text is there. */
    failure: (kind: SavedText['kind'], key: string, saved: SavedText | undefined) => {
      for (const one of tasks) {
        if (isActive(one) || !about(one, kind)) continue
        const failed = (one.outcome?.failed ?? []) as [string, string, string][]
        const found = failed.find(([k, name]) => k === kind && name === key)
        if (found)
          return saved && saved.created_at > (one.finished_at ?? '') ? null
            : `${t.texts.failed} ${reason(t, found[2])}`
      }
      return null
    },
  }
}

/** One text with its date, its state and the button to write it. */
export function ModelText(props: {
  kind: SavedText['kind']
  name: string
  saved: SavedText | undefined
  textKey: string
  /** The person may not write or change this text. */
  locked?: boolean
  large?: boolean
  /** Words of the button for the first text. */
  start?: string
}) {
  const { t, date } = useWords()
  const writing = useWriting()
  const { saved, kind, textKey } = props
  const task = writing.task(kind, textKey)
  const mayWrite = (kind === 'explanation' ? writing.model : writing.canWrite) && !props.locked
  const go = () =>
    kind === 'explanation' ? writing.explain([textKey], true) : writing.write([kind], textKey, true)
  const content = saved?.content
  const size = props.large ? 'text-base leading-[1.55]' : ''
  return (
    <div>
      {content?.text && (
        <Paragraphs text={content.text} className={`max-w-[72ch] ${size}`} />
      )}
      {(['meaning', 'consequences', 'symptoms', 'next_step'] as const).map(
        (part) =>
          content?.[part] && (
            <div key={part} className="mt-3 first:mt-0">
              <h3 className="font-semibold">{t.risks[part]}</h3>
              <Paragraphs text={content[part]} className="max-w-[68ch]" />
            </div>
          ),
      )}
      {content?.sources && (
        <p className="mt-3 max-w-[72ch] text-[13px] text-quiet">{t.texts.sources(content.sources.join('; '))}</p>
      )}
      <div className="flex flex-wrap items-center justify-between gap-x-5">
        <p role="status" className="mt-1.5 flex-[1_1_220px] text-[13px] text-quiet">
          {task
            ? task.state === 'no_model' ? t.texts.waits : t.texts.writing
            : saved
              ? `${t.texts.by(date(saved.created_at))} ${saved.outdated ? t.texts.outdated : ''}`
              : writing.model ? t.texts.none : t.texts.noModel}
        </p>
        {mayWrite && !task && (
          <Button
            look={!saved && props.start ? 'primary' : 'link'}
            disabled={writing.busy}
            onClick={go}
            aria-label={`${saved ? t.texts.update : props.start ?? t.texts.write}: ${props.name}`}
          >
            {saved ? t.texts.update : props.start ?? t.texts.write}
          </Button>
        )}
      </div>
      <Message text={writing.error ?? (task ? null : writing.failure(kind, textKey, saved))} />
    </div>
  )
}

/** Begins a conversation about a risk or the Holistic Analysis. See pages/assistant.tsx. */
export function TalkButton(props: { about: 'risk' | 'holistic'; textKey?: string; className?: string }) {
  const { t } = useWords()
  const { to } = usePerson()
  const { model } = useTasks()
  if (!model) return null
  const search = new URLSearchParams({ about: props.about, ...(props.textKey && { key: props.textKey }) })
  return <LinkButton look="normal" className={props.className} to={to(`assistant?${search}`)}>{t.assistant.talk}</LinkButton>
}

export function Paragraphs(props: { text: string; className?: string }) {
  return (
    <div className={`grid gap-2.5 ${props.className ?? ''}`}>
      {props.text.split(/\n+/).filter(Boolean).map((one, index) => (
        <p key={index}>{one}</p>
      ))}
    </div>
  )
}

/** How far a batch is, and the button that stops it. Finished texts are kept. */
export function BatchState(props: { batch: Task; className?: string }) {
  const { t } = useWords()
  const { refresh } = useTasks()
  const { busy, error, run } = useAction()
  const { batch } = props
  return (
    <div className={props.className}>
      <div className="flex flex-wrap items-center gap-x-5">
        <p role="status">{batch.state === 'no_model' ? t.texts.waits : t.texts.batch(batch.done, batch.total ?? 0)}</p>
        <Button
          look="link"
          disabled={busy || batch.stop}
          onClick={() => run(async () => { await post(`/tasks/${batch.id}/stop`); await refresh() })}
        >
          {batch.stop ? t.tasks.stopping : t.tasks.stop}
        </Button>
      </div>
      <Message text={error} />
    </div>
  )
}

/** Writes all missing or outdated texts of some kinds. Shows how far it is while they are written. */
export function WriteTexts(props: { kinds: Kind[]; label: (count: number) => string; className?: string }) {
  const { person, texts } = usePerson()
  const { tasks } = useTasks()
  const writing = useWriting()
  const batch = tasks.find((one) => one.kind === 'texts' && one.person_id === person.id && isActive(one) && (one.total ?? 0) > 1)
  const missing = texts.missing.filter((one) => props.kinds.some((kind) => kind === one.kind)).length
  if (batch) return <BatchState batch={batch} className={`mt-1 text-[13px] text-quiet ${props.className ?? ''}`} />
  if (!writing.canWrite || missing < 2) return null
  return (
    <div className={props.className}>
      <Button look="link" disabled={writing.busy} onClick={() => writing.write(props.kinds)}>
        {props.label(missing)}
      </Button>
      <Message text={writing.error} />
    </div>
  )
}

/** Shows long text shortened on phones. */
export function Folded(props: { children: React.ReactNode }) {
  const { t } = useWords()
  const [open, setOpen] = useState(false)
  return (
    <>
      <div className={open ? '' : 'max-md:max-h-[7.5em] max-md:overflow-hidden'}>{props.children}</div>
      <Button look="link" className="md:hidden" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? t.common.less : t.common.more}
      </Button>
    </>
  )
}
