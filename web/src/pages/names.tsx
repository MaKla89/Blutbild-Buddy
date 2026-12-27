import { useEffect, useState } from 'react'
import { isActive, post, put, Refusal, type Task } from '../api'
import type { AreaId } from '../BodyMap'
import { usePerson, useTasks } from '../data'
import { reason, useWords } from '../i18n'
import { useSignedIn } from '../session'
import { Button, FormDialog, LinkButton, Message, Notice, SelectField, TextField, useAction } from '../ui'
import { readNumber } from './people'
import { MarkerField, type ResultText } from './result-form'

type Answer = {
  name: string
  marker: string | null
  same_as: string | null
  en: string
  de: string
  area: string
  low: number | null
  high: number | null
  unit: string
  /** The printed range is far from the one of the model. */
  far: boolean
}
type Unknown = {
  key: string
  name: string
  spellings: string[]
  count: number
  newest: string
  kind: 'number' | 'words' | 'titer' | 'none'
  value: string
  unit: string
  range: string
  low: number | null
  high: number | null
  answer: Answer | null
}
export type Names = { asked_at: string | null; names: Unknown[] }

export function useBounds() {
  const { t, number } = useWords()
  return (low: number | null, high: number | null, unit: string | null): string | null => {
    const text =
      low !== null && high !== null ? t.values.between(number(low), number(high))
      : high !== null ? t.values.upTo(number(high))
      : low !== null ? t.values.from(number(low)) : null
    return text && [text, unit].filter(Boolean).join(' ')
  }
}

/** Follows one task that this page started. */
function useAnswer(id: string | null) {
  const { t } = useWords()
  const { tasks } = useTasks()
  const task: Task | undefined = tasks.find((one) => one.id === id)
  return {
    task,
    working: id !== null && (!task || isActive(task)),
    waiting: task?.state === 'no_model',
    failed: task?.state === 'failed' ? `${t.names.failed} ${reason(t, task.error ?? 'failed')}` : null,
  }
}

/** All markers without an entry in the medical knowledge, above the questions of the check. */
export function UnknownNames(props: {
  data: Names | null
  reload: () => Promise<void>
  /** Suggestions about names that wait for an answer. */
  open: number
  busy: boolean
  onAll: () => void
}) {
  const { t, dateTime } = useWords()
  const { base, canEdit } = usePerson()
  const { model, tasks, refresh } = useTasks()
  const { busy, error, run } = useAction()
  const { data } = props
  const running = tasks.find((one) => one.kind === 'names' && isActive(one))
  const [asked, setAsked] = useState<string | null>(null)
  const answer = useAnswer(asked ?? running?.id ?? null)
  if (!data?.names.length) return null
  const n = t.names
  return (
    <section className="mt-5 mb-6 rounded-lg border border-line px-5 py-4">
      <h2 className="font-semibold">{n.title(data.names.length)}</h2>
      <p className="mt-1 max-w-[72ch] text-quiet">{n.text}</p>
      <p role="status" className="mt-1 text-[13px] text-quiet">
        {answer.working ? (answer.waiting ? n.waiting : n.asking) : data.asked_at ? n.asked(dateTime(data.asked_at)) : !model ? n.noModel : ''}
      </p>
      <Message text={error ?? answer.failed} />
      {canEdit && (
        <div className="mt-2 flex flex-wrap gap-2.5">
          {props.open > 1 && (
            <Button look="primary" disabled={props.busy} onClick={props.onAll}>{n.acceptAll(props.open)}</Button>
          )}
          {model && (
            <Button
              look={props.open > 1 ? 'normal' : data.asked_at ? 'normal' : 'primary'}
              disabled={busy || answer.working}
              onClick={() => run(async () => { setAsked((await post<{ task: string }>(`${base}/names/ask`)).task); await refresh() })}
            >
              {data.asked_at ? n.askAgain : n.ask}
            </Button>
          )}
        </div>
      )}
      <details className="mt-1">
        <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{n.list}</summary>
        <ul>{data.names.map((one) => <Line key={one.key} one={one} onChange={props.reload} />)}</ul>
      </details>
    </section>
  )
}

function Line(props: { one: Unknown; onChange: () => Promise<void> }) {
  const { t, list } = useWords()
  const { base, canEdit, reload, to } = usePerson()
  const { me } = useSignedIn()
  const bounds = useBounds()
  const { one } = props
  const n = t.names
  const [step, setStep] = useState<'' | 'assign' | 'create'>('')
  const [marker, setMarker] = useState<string | null>(null)
  const { busy, error, run } = useAction()
  const usual = one.answer && bounds(one.answer.low, one.answer.high, one.answer.unit)
  const others = one.spellings.filter((name) => name !== one.name)
  return (
    <li className="border-b border-line py-3">
      <p className="break-words"><strong className="font-semibold">{one.name}</strong> <span className="text-quiet">{n.values(one.count)}</span></p>
      <p className="text-[13px] break-words text-quiet">
        {n.newest([one.value, one.unit].filter(Boolean).join(' '), one.range)}
        {others.length > 0 && <span className="block">{n.also(list(others))}</span>}
        {usual && <span className="block">{n.usual(usual)}</span>}
      </p>
      {one.answer?.far && <p className="max-w-[64ch]">{n.far}</p>}
      <div className="flex flex-wrap items-center gap-x-5">
        {canEdit && <Button look="link" aria-expanded={step === 'assign'} aria-label={`${n.belongs}: ${one.name}`} onClick={() => setStep(step === 'assign' ? '' : 'assign')}>{n.belongs}</Button>}
        {canEdit && me.is_admin && <Button look="link" aria-label={`${n.create}: ${one.name}`} onClick={() => setStep('create')}>{n.create}</Button>}
        <LinkButton to={to(`results?value=${one.newest}`)} aria-label={`${n.open}: ${one.name}`}>{n.open}</LinkButton>
      </div>
      {canEdit && !me.is_admin && <p className="text-[13px] text-quiet">{n.admin}</p>}
      {step === 'assign' && (
        <form
          className="mt-1 grid max-w-[460px] gap-3"
          onSubmit={(event) => {
            event.preventDefault()
            void run(async () => { await post(`${base}/names/assign`, { key: one.key, marker_id: marker }); await Promise.all([reload(), props.onChange()]) })
          }}
        >
          <MarkerField value={marker} onPick={setMarker} none={n.pick} />
          <Message text={error} />
          <div><Button type="submit" look="primary" disabled={busy || !marker}>{n.assign}</Button></div>
        </form>
      )}
      {step === 'create' && <NewMarker one={one} onClose={() => setStep('')} onSaved={props.onChange} />}
    </li>
  )
}

const slug = (text: string) =>
  text.normalize('NFKD').toLowerCase().replace(/ß/g, 'ss').replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 40)

/** Adds the marker to the medical knowledge and moves the values to it. */
function NewMarker(props: { one: Unknown; onClose: () => void; onSaved: () => Promise<void> }) {
  const { t, number, language, problem } = useWords()
  const { base, knowledge, reload, reloadKnowledge } = usePerson()
  const bounds = useBounds()
  const { one } = props
  const n = t.names
  const { answer } = one
  const { units } = knowledge.catalog
  const isNumber = one.kind === 'number'
  const printed = one.low !== null || one.high !== null
  const [low0, high0] = printed ? [one.low, one.high] : [answer?.low ?? null, answer?.high ?? null]
  const usual = answer && bounds(answer.low, answer.high, answer.unit)
  const show = (value: number | null) => (value === null ? '' : number(value))
  const [en, setEn] = useState(answer?.en || one.name)
  const [de, setDe] = useState(answer?.de || one.name)
  const [area, setArea] = useState(answer?.area ?? 'other')
  const [unit, setUnit] = useState(units.includes(one.unit) ? one.unit : '')
  const [low, setLow] = useState(show(low0))
  const [high, setHigh] = useState(show(high0))
  const [wrong, setWrong] = useState<string | null>(null)
  const { busy, error, run } = useAction()
  const [from, to] = [readNumber(low), readNumber(high)]
  const empty = from === null && to === null
  const origin = empty ? 'none' : from !== low0 || to !== high0 ? 'hand' : printed ? 'printed' : 'model'

  async function save() {
    setWrong(null)
    if (typeof from === 'number' && typeof to === 'number' && from >= to) return setWrong(n.order)
    let id = `own_${slug(en) || 'marker'}`
    for (let count = 2; knowledge.markers.has(id); count++) id = `own_${slug(en) || 'marker'}_${count}`
    const content = {
      id, name: { de, en }, area, results: [one.kind === 'none' ? 'words' : one.kind],
      spellings: one.spellings.filter((name) => name !== de && name !== en),
      unit: unit || null, units: unit ? [unit] : [],
      ranges: isNumber && !empty && origin !== 'none'
        ? [{ low: from, high: to, unit: unit || null, review: { source: n.source[origin] } }] : [],
    }
    const done = await run(async () => {
      try {
        await put(`/admin/knowledge/markers/${id}`, { content })
      } catch (caught) {
        const code = caught instanceof Refusal ? caught.details.faults?.[0]?.code : null
        if (code) setWrong(code === 'spelling_twice' ? n.taken : t.knowledge.faults[code as 'wrong_field'] ?? problem(caught))
        throw caught
      }
      await post(`${base}/names/assign`, { key: one.key, marker_id: id })
      await reloadKnowledge()
      await Promise.all([reload(), props.onSaved()])
    })
    if (done) props.onClose()
  }
  return (
    <FormDialog open onClose={props.onClose} title={n.createTitle(one.name)} text={n.createText} button={n.save} busy={busy} error={wrong ?? error} onSubmit={() => void save()}>
      <TextField label={n.nameEn} required maxLength={100} value={en} onChange={(event) => setEn(event.target.value)} />
      <TextField label={n.nameDe} required maxLength={100} value={de} onChange={(event) => setDe(event.target.value)} />
      <SelectField label={t.values.area} value={area} onPick={setArea} options={knowledge.catalog.areas.map((each) => [each.id, t.areas[each.id as AreaId] ?? each.name[language]] as const)} />
      {isNumber && (
        <>
          <SelectField label={t.values.unit} value={unit} onPick={setUnit} options={[['', n.noUnit] as const, ...units.map((each) => [each, each] as const)]} />
          <div className="grid grid-cols-2 gap-3">
            <TextField label={n.low} inputMode="decimal" value={low} error={from === undefined ? t.people.numberWrong : undefined} onChange={(event) => setLow(event.target.value)} />
            <TextField label={n.high} inputMode="decimal" value={high} error={to === undefined ? t.people.numberWrong : undefined} onChange={(event) => setHigh(event.target.value)} />
          </div>
          <p className="text-[13px] text-quiet">{n.origin[origin]}</p>
          {origin === 'printed' && answer?.far && usual && <p>{n.usual(usual)} {n.far}</p>}
        </>
      )}
    </FormDialog>
  )
}

type Look = {
  marker: string | null
  same: string | null
  usual: { low: number | null; high: number | null; unit: string } | null
  far: boolean
}

/** While a value is typed in: whether the name is known already, and the range is possible. */
export function NameHint(props: { text: ResultText; onChange: (part: Partial<ResultText>) => void }) {
  const { t } = useWords()
  const { base, knowledge, canEdit } = usePerson()
  const { model, refresh } = useTasks()
  const bounds = useBounds()
  const { marker_id, name, value, unit, range } = props.text
  const about = JSON.stringify({ marker_id, name: marker_id ? '' : name.trim(), value, unit, range })
  const useful = canEdit && (marker_id ? range.trim() !== '' : name.trim().length > 1)
  const [look, setLook] = useState<{ about: string; found: Look } | null>(null)
  const [asked, setAsked] = useState<{ about: string; id: string } | null>(null)
  const { busy, error, run } = useAction()
  useEffect(() => {
    if (!useful) return
    let old = false
    const timer = setTimeout(() => {
      // Only a hint: without an answer, there is just nothing to show.
      post<Look>(`${base}/names/look`, JSON.parse(about)).then((found) => { if (!old) setLook({ about, found }) }, () => {})
    }, 500)
    return () => { old = true; clearTimeout(timer) }
  }, [about, useful, base])
  const mine = asked?.about === about ? asked.id : null
  const task = useAnswer(mine)
  if (!useful) return null
  const n = t.names.hint
  const found = look?.about === about ? look.found : null
  const [answer] = mine && task.task?.state === 'done' ? ((task.task.outcome?.names ?? []) as Answer[]) : []
  const marker = found?.marker ?? answer?.marker ?? null
  const same = found?.same ?? answer?.same_as ?? null
  const usual = found?.usual ? bounds(found.usual.low, found.usual.high, found.usual.unit)
    : answer ? bounds(answer.low, answer.high, answer.unit) : null
  const far = found?.far || answer?.far
  const use = (text: string, part: Partial<ResultText>) => (
    <div className="flex flex-wrap items-center justify-between gap-x-5">
      <span className="min-w-0 break-words">{text}</span>
      <Button look="link" onClick={() => props.onChange(part)}>{n.use}</Button>
    </div>
  )
  const lines = (
    <>
      {marker && !marker_id
        ? use((found?.marker ? n.marker : n.model)(knowledge.marker(marker)), { marker_id: marker, name: knowledge.marker(marker) })
        : same && !marker_id ? use(n.same(same), { name: same }) : null}
      {answer && !marker && !same && <p>{usual ? n.newName : n.nothing}</p>}
      {usual && (far || !marker_id) && <p>{answer ? t.names.usual(usual) : n.usual(usual)}</p>}
      {far && <p className="font-medium">{n.far}</p>}
      {mine && task.working && <p>{task.waiting ? t.names.waiting : t.names.asking}</p>}
    </>
  )
  const something = Boolean((marker && !marker_id) || same || answer || far || (mine && task.working))
  return (
    <div className="col-span-full" aria-live="polite">
      {something && <Notice>{lines}</Notice>}
      <Message text={error ?? task.failed} />
      {model && !marker_id && !found?.marker && !answer && !task.working && (
        <Button
          look="link"
          disabled={busy}
          onClick={() => run(async () => {
            const { task: id } = await post<{ task: string }>(`${base}/names/look/ask`, JSON.parse(about))
            setAsked({ about, id })
            await refresh()
          })}
        >
          {n.ask}
        </Button>
      )}
    </div>
  )
}
