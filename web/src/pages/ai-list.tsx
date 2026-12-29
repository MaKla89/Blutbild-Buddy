import { type CSSProperties, useEffect, useMemo, useRef, useState } from 'react'
import { Navigate } from 'react-router'
import { type Finding, get, put, remove, type Report, type Result } from '../api'
import type { AreaId } from '../BodyMap'
import { useLoad, usePerson } from '../data'
import { useWords } from '../i18n'
import { Button, LinkButton, Message, onSubmit, PageTitle, TextField, useAction } from '../ui'
import { Dot, useValues } from '../values'
import { useFollowUp } from './finding-card'
import { FindingFields, type FindingText } from './findings'
import { reportName } from './reports'
import { type Detail, Doubts, FORM, Printed, ResultFields, type ResultText, TimeField, useSave } from './result-form'
import { today } from './risks'

type Item = { report_id: string | null; page: number | null; column: string } & (
  | { kind: 'result'; item: Result; printed: Detail['printed'] }
  | { kind: 'finding'; item: Finding; printed: null }
)
/** Where something stands on its page, as parts of its width and height. */
type Place = {
  shape: number
  left: number
  right: number
  strip: [number, number]
  heading: [number, number] | null
  mark: [number, number]
  cell: [number, number] | null
}
type Outcome = 'confirmed' | 'corrected' | 'unused'
type Group = { key: string; report: Report | undefined; page: number | null; items: Item[] }

/** Everything that only the AI has read, each beside its row in the report. */
export function AiList() {
  const { t, problem } = useWords()
  const { base, canEdit, reload, to } = usePerson()
  const { data, error } = useLoad<Item[]>(canEdit ? `${base}/unconfirmed` : null)
  const [done, setDone] = useState<Record<string, Outcome>>({})
  const [editing, setEditing] = useState<string | null>(null)
  const places = usePlaces(data)
  const groups = useGroups(data)
  // The other pages learn about the answers when this one is left.
  const answers = useRef(false)
  useEffect(() => () => {
    if (answers.current) void reload()
  }, [reload])
  if (!canEdit) return <Navigate replace to={to('results')} />
  const all = data?.length ?? 0
  const left = all - Object.keys(done).length
  const finish = (id: string, outcome: Outcome) => {
    answers.current = true
    setDone((before) => ({ ...before, [id]: outcome }))
    setEditing(null)
  }
  return (
    <>
      <LinkButton to={to('results')}>{t.aiList.back}</LinkButton>
      <PageTitle>{t.aiList.title}</PageTitle>
      {error ? <p role="alert" className="mt-4">{problem(error)}</p>
        : !data ? <p className="mt-4 text-quiet">{t.common.loading}</p>
        : (
          <>
            {all > 0 && <p className="mt-2 max-w-[72ch] text-quiet">{t.aiList.text}</p>}
            <p role="status" className="sticky top-0 z-3 mt-2 border-b border-line bg-bg py-2.5 font-semibold">
              {all === 0 ? t.aiList.none : left === 0 ? t.aiList.allDone : t.aiList.left(left, all)}
            </p>
            {groups.map((group, index) => (
              <PageGroup
                key={group.key}
                group={group}
                first={group.report?.id !== groups[index - 1]?.report?.id || index === 0}
                places={group.report ? places[group.report.id] : {}}
                done={done}
                editing={editing}
                onEdit={setEditing}
                onDone={finish}
              />
            ))}
            {all > 0 && left === 0 && <LinkButton look="primary" className="mt-6" to={to('results')}>{t.aiList.back}</LinkButton>}
          </>
        )}
    </>
  )
}

/** By report and page. The server has sorted them. */
function useGroups(data: Item[] | null): Group[] {
  const { reports } = usePerson()
  return useMemo(() => {
    const found = new Map<string, Group>()
    for (const one of data ?? []) {
      const key = `${one.report_id} ${one.page}`
      const group = found.get(key) ?? { key, report: reports.find((each) => each.id === one.report_id), page: one.page, items: [] }
      group.items.push(one)
      found.set(key, group)
    }
    return [...found.values()]
  }, [data, reports])
}

/** One report after the other, because the server opens each PDF for it. */
function usePlaces(data: Item[] | null) {
  const { base } = usePerson()
  const [places, setPlaces] = useState<Record<string, Record<string, Place>>>({})
  useEffect(() => {
    let current = true
    const load = async () => {
      for (const id of new Set((data ?? []).flatMap((one) => one.report_id ?? []))) {
        // Without them, the whole page is shown.
        const found = await get<Record<string, Place>>(`${base}/reports/${id}/places`).catch(() => ({}))
        if (!current) return
        setPlaces((before) => ({ ...before, [id]: found }))
      }
    }
    void load()
    return () => { current = false }
  }, [data, base])
  return places
}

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
  const { base, to } = usePerson()
  const { group: { report, page, items }, places } = props
  const source = report && page ? `/api${base}/reports/${report.id}/pages/${page}` : null
  const whole = source && places && items.some((one) => !places[one.item.id])
  return (
    <section className={props.first ? 'mt-7' : 'mt-5'}>
      {props.first && report && (
        <h2 className="text-[17px] font-semibold break-words">{t.reports.titleOf(reportName(report, date), Boolean(report.date))}</h2>
      )}
      <div className="flex flex-wrap items-center gap-x-5 text-[13px] text-quiet">
        {page && <span>{t.review.pageOf(page, report?.pages ?? page)}</span>}
        {report && <LinkButton to={to(`reports/${report.id}${page ? `?page=${page}` : ''}`)}>{t.results.openReport}</LinkButton>}
      </div>
      <div className="flex flex-wrap items-start gap-x-8 gap-y-4">
        {whole && <WholePage source={source} page={page!} report={report!} />}
        <ul className="grid min-w-0 max-w-[800px] grid-cols-[minmax(0,1fr)] flex-[1_1_min(400px,100%)] gap-4">
          {items.map((one) => (
            <Card
              key={one.item.id}
              one={one}
              place={places?.[one.item.id]}
              searching={places === undefined}
              source={source}
              outcome={props.done[one.item.id]}
              editing={props.editing === one.item.id}
              onEdit={(open) => props.onEdit(open ? one.item.id : null)}
              onDone={(outcome) => props.onDone(one.item.id, outcome)}
            />
          ))}
        </ul>
      </div>
    </section>
  )
}

/** For photos and scans, where nobody but a person can find the row. */
function WholePage(props: { source: string; page: number; report: Report }) {
  const { t, date } = useWords()
  const [large, setLarge] = useState(false)
  const { page, report } = props
  return (
    <div className="min-w-0 flex-[1_1_min(440px,100%)] lg:sticky lg:top-14">
      <p className="mb-1.5 text-[13px] text-quiet">{t.aiList.noPlace}</p>
      <div tabIndex={0} role="region" aria-label={t.review.pageOf(page, report.pages ?? page)} className="max-h-[45dvh] overflow-auto rounded bg-white outline-offset-2 focus-visible:outline-2 focus-visible:outline-accent lg:max-h-[78dvh]">
        <img
          src={props.source}
          alt={t.review.pageAlt(page, reportName(report, date), Boolean(report.date))}
          className={`block h-auto ${large ? 'w-[200%] max-w-none' : 'w-full'}`}
        />
      </div>
      <Button look="link" aria-pressed={large} onClick={() => setLarge(!large)}>{large ? t.review.smaller : t.review.larger}</Button>
    </div>
  )
}

const percent = (part: number) => `${part * 100}%`

/** The row with its neighbours, cut out of the picture of the page, below the headings. */
function Cutout(props: { source: string; place: Place; alt: string }) {
  const { place } = props
  const width = place.right - place.left
  const strip = ([top, bottom]: [number, number], marked: boolean) => {
    const high = bottom - top
    const inside = (left: number, right: number, [from, until]: [number, number]): CSSProperties => ({
      left: percent((left - place.left) / width), width: percent((right - left) / width),
      top: percent((from - top) / high), height: percent((until - from) / high),
    })
    return (
      <div className="relative overflow-hidden" style={{ aspectRatio: `${(width * place.shape) / high}` }}>
        <img
          src={props.source}
          alt={marked ? props.alt : ''}
          className="absolute max-w-none"
          style={{ width: percent(1 / width), left: percent(-place.left / width), top: percent(-top / high) }}
        />
        {marked && <span aria-hidden="true" className="absolute bg-[#ffe08a]/45 mix-blend-multiply" style={inside(place.left, place.right, place.mark)} />}
        {marked && place.cell && <span aria-hidden="true" className="absolute bg-[#ffd050] mix-blend-multiply" style={inside(...place.cell, place.mark)} />}
      </div>
    )
  }
  return (
    // On a phone the row would be too small to read, so it can be moved.
    <div tabIndex={0} role="region" aria-label={props.alt} className="max-w-[760px] overflow-x-auto rounded bg-white outline-offset-2 focus-visible:outline-2 focus-visible:outline-accent">
      <div className="min-w-[520px]">
        {place.heading && <div className="border-b border-[#d5d5d5]">{strip(place.heading, false)}</div>}
        {strip(place.strip, true)}
      </div>
    </div>
  )
}

function Card(props: {
  one: Item
  place: Place | undefined
  searching: boolean
  source: string | null
  outcome: Outcome | undefined
  editing: boolean
  onEdit: (open: boolean) => void
  onDone: (outcome: Outcome) => void
}) {
  const { t, date } = useWords()
  const { base, knowledge, to } = usePerson()
  const values = useValues()
  const followUp = useFollowUp()
  const { busy, error, run } = useAction()
  const card = useRef<HTMLLIElement>(null)
  const { one, outcome, place } = props
  const { id } = one.item
  const path = `${base}/${one.kind === 'result' ? 'results' : 'findings'}/${id}`
  const name = one.kind === 'result' ? values.name(one.item) : one.item.title
  const about = one.kind === 'result' ? `${name}, ${values.withUnit({ ...one.item, ai: false })}` : name
  const settle = async (action: () => Promise<unknown>, how: Outcome) => {
    if (!(await run(action))) return
    finished(how)
  }
  const finished = (how: Outcome) => {
    props.onDone(how)
    // The keyboard goes on with the next one. Nothing moves, so that a second click hits nothing.
    const cards = [...document.querySelectorAll<HTMLElement>('[data-open-card]')]
    const next = cards[cards.indexOf(card.current!) + 1] ?? cards.find((each) => each !== card.current)
    next?.focus({ preventScroll: true })
  }
  return (
    <li
      ref={card}
      tabIndex={-1}
      data-open-card={outcome ? undefined : ''}
      aria-label={about}
      className={`rounded-lg border px-4 py-3 outline-offset-2 focus-visible:outline-2 focus-visible:outline-accent ${outcome ? 'border-line' : 'border-ai'}`}
    >
      <div className="flex flex-wrap items-baseline justify-between gap-x-5">
        <h3 className="min-w-0 font-semibold break-words">{name}</h3>
        <span className="text-[13px] text-quiet">{one.kind === 'result' ? values.when(one.item) : date(one.item.date)}</span>
      </div>
      {one.kind === 'result' ? (
        <p className="mt-0.5 flex flex-wrap items-baseline gap-x-3">
          <strong className="text-lg font-semibold break-words tabular-nums">{values.withUnit({ ...one.item, ai: false })}</strong>
          <span className="flex items-center gap-1.5 text-[13px] text-quiet">
            <Dot one={one.item} /> {values.status(one.item)}
          </span>
          {one.printed.range && <span className="text-[13px] text-quiet">{t.aiList.range(one.printed.range)}</span>}
        </p>
      ) : (
        <>
          <p className="text-[13px] text-quiet">{t.areas[one.item.area as AreaId] ?? knowledge.area(one.item.area)}. {followUp(one.item)}</p>
          {one.item.quote && <blockquote className="mt-1 max-w-[64ch] break-words whitespace-pre-line">{one.item.quote}</blockquote>}
        </>
      )}
      <div className="mt-2.5">
        {place && props.source ? <Cutout source={props.source} place={place} alt={t.aiList.row(name)} />
          : props.searching ? <p className="text-[13px] text-quiet">{t.aiList.searching}</p>
          : one.printed && <Printed text={one.printed} />}
        {one.column && !place?.cell && <p className="mt-1 text-[13px] break-words text-quiet">{t.aiList.column(one.column)}</p>}
      </div>
      <Message text={props.editing ? null : error} />
      {outcome ? (
        <div className="mt-1 flex flex-wrap items-center gap-x-5">
          <p className="font-semibold"><span aria-hidden="true" className={outcome === 'unused' ? 'text-quiet' : 'text-ok'}>{outcome === 'unused' ? '–' : '✓'}</span> {t.aiList.done[outcome]}</p>
          <LinkButton
            aria-label={`${t.aiList.change}: ${name}`}
            to={to(one.kind === 'result' ? `results?value=${id}` : outcome === 'unused' ? 'results/check' : `results/findings/${id}`)}
          >
            {t.aiList.change}
          </LinkButton>
        </div>
      ) : props.editing ? (
        one.kind === 'result'
          ? <CorrectValue path={path} onClose={() => props.onEdit(false)} onDone={() => finished('corrected')} />
          : <CorrectFinding path={path} finding={one.item} onClose={() => props.onEdit(false)} onDone={() => finished('corrected')} />
      ) : (
        <div className="mt-2.5 flex flex-wrap gap-2.5">
          <Button look="primary" disabled={busy} aria-label={`${t.review.ai.right}: ${about}`} onClick={() => void settle(() => put(`${path}/confirm`, {}), 'confirmed')}>{t.review.ai.right}</Button>
          <Button disabled={busy} aria-label={`${t.aiList.correct}: ${about}`} onClick={() => props.onEdit(true)}>{t.aiList.correct}</Button>
          <Button
            disabled={busy}
            aria-label={`${t.results.leaveOut}: ${about}`}
            onClick={() => void settle(() => (one.kind === 'result' ? put(`${path}/used`, { used: false }) : remove(path)), 'unused')}
          >
            {t.results.leaveOut}
          </Button>
        </div>
      )}
    </li>
  )
}

function CorrectValue(props: { path: string; onClose: () => void; onDone: () => void }) {
  const { t, problem } = useWords()
  const { data, error: missing } = useLoad<Detail>(props.path)
  const [changed, setChanged] = useState<Partial<ResultText & { date: string; time: string | null }>>({})
  const { busy, error, save, doubts, forget } = useSave()
  if (!data) return <p className="mt-3 text-quiet">{missing ? problem(missing) : t.common.loading}</p>
  const { value, unit, range } = data.printed
  const text = { marker_id: data.marker_id, name: data.name, value, unit, range, note: data.note, date: data.date, time: data.time, ...changed }
  const change = (part: typeof changed) => setChanged({ ...changed, ...part })
  const send = async (confirmed: boolean) => {
    if (await save((sure) => put(props.path, { ...text, date_source: data.date_source, seen: data, confirmed: sure }), confirmed)) props.onDone()
  }
  return (
    <form className={FORM} onSubmit={onSubmit(() => send(false))} onChange={forget}>
      <ResultFields text={text} onChange={change} />
      <TextField label={t.results.day} type="date" required max={today()} value={text.date} onChange={(event) => change({ date: event.target.value })} />
      <TimeField value={text.time} onChange={(time) => change({ time })} />
      <div className="col-span-full grid gap-3">
        <Message text={error} />
        <Doubts doubts={doubts} value={text.value} busy={busy} onSave={() => void send(true)} />
        <FormButtons busy={busy} onClose={props.onClose} />
      </div>
    </form>
  )
}

function CorrectFinding(props: { path: string; finding: Finding; onClose: () => void; onDone: () => void }) {
  const { t } = useWords()
  const { finding } = props
  const [text, setText] = useState<FindingText>(finding)
  const [day, setDay] = useState(finding.date)
  const { busy, error, run } = useAction()
  const send = async () => {
    const { title, quote, area, follow_up, due, note } = text
    if (await run(() => put(props.path, { title, quote, area, follow_up, due, note, date: day, seen: finding }))) props.onDone()
  }
  return (
    <form className={FORM} onSubmit={onSubmit(() => void send())}>
      <FindingFields text={text} onChange={setText} withQuote />
      <TextField className="col-span-full" label={t.findings.day} type="date" required max={today()} value={day} onChange={(event) => setDay(event.target.value)} />
      <div className="col-span-full grid gap-3">
        <Message text={error} />
        <FormButtons busy={busy} onClose={props.onClose} />
      </div>
    </form>
  )
}

function FormButtons(props: { busy: boolean; onClose: () => void }) {
  const { t } = useWords()
  return (
    <div className="flex flex-wrap gap-2.5">
      <Button type="submit" look="primary" disabled={props.busy}>{t.results.save}</Button>
      <Button disabled={props.busy} onClick={props.onClose}>{t.common.cancel}</Button>
    </div>
  )
}
