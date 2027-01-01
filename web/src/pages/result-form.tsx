import { useEffect, useMemo, useRef, useState } from 'react'
import { type Doubt, post, put, Refusal, remove, type PersonalRange, type Result } from '../api'
import type { AreaId } from '../BodyMap'
import { useLoad, usePerson } from '../data'
import { useWords } from '../i18n'
import {
  Button, Field, LinkButton, Message, Notice, onSubmit, TextField, useAction,
} from '../ui'
import { asPrinted, Dot, trendPage, useValues } from '../values'
import { AiNotice } from './ai-notice'
import { type Change, ChangeList } from './changes'
import { NameHint } from './names'
import { today } from './risks'

export type ResultText = {
  marker_id: string | null
  name: string
  value: string
  unit: string
  range: string
  note: string
}

/** Like `name_key` of the server: such differences do not make another name. */
const nameKey = (text: string) => text.normalize('NFKC').toLowerCase().replace(/[\s\-‐‑–—._]/g, '')
type Own = { key: string; name: string; unit: string }

/** Names that were entered or kept in earlier results and that the medical knowledge does not have. */
function useOwnMarkers(): Own[] {
  const { knowledge, everything } = usePerson()
  const { language } = useWords()
  return useMemo(() => {
    const found = new Map<string, Own & { date: string }>()
    for (const one of everything.results) {
      const key = nameKey(one.name)
      if (!key || (one.marker_id && knowledge.markers.has(one.marker_id))) continue
      const before = found.get(key)
      if (!before || one.date > before.date) found.set(key, { key, name: one.name, unit: one.unit ?? '', date: one.date })
    }
    return [...found.values()].sort((a, b) => a.name.localeCompare(b.name, language))
  }, [everything, knowledge, language])
}

/** All known markers by area, own names if there are any, and one entry for everything else. */
export function MarkerField(props: {
  value: string | null
  onPick: (id: string | null) => void
  help?: string
  none?: string
  /** Shown instead of a marker, as long as a question about it has no answer. */
  open?: string
  own?: { all: Own[]; now?: Own; onPick: (one: Own) => void }
}) {
  const { own } = props
  const { t, language } = useWords()
  const { knowledge } = usePerson()
  const groups = useMemo(
    () =>
      knowledge.catalog.areas.map((area) => ({
        id: area.id,
        items: knowledge.catalog.markers
          .filter((one) => one.area === area.id && one.material !== 'body')
          .map((one) => ({ id: one.id, name: knowledge.marker(one.id) }))
          .sort((a, b) => a.name.localeCompare(b.name, language)),
      })),
    [knowledge, language],
  )
  return (
    <Field label={t.values.marker} help={props.help} className="col-span-full">
      {(link) => (
        <select
          {...link}
          className="field"
          value={props.open ? ':open' : props.value ?? (own?.now ? `:${own.now.key}` : '')}
          onChange={(event) => {
            const mine = own?.all.find((one) => `:${one.key}` === event.target.value)
            if (mine) own?.onPick(mine)
            else props.onPick(event.target.value || null)
          }}
        >
          {props.open && <option value=":open" disabled>{props.open}</option>}
          <option value="">{props.none ?? t.results.otherMarker}</option>
          {own && own.all.length > 0 && (
            <optgroup label={t.results.ownMarkers}>
              {own.all.map((one) => <option key={one.key} value={`:${one.key}`}>{one.name}</option>)}
            </optgroup>
          )}
          {groups.map(
            (group) =>
              group.items.length > 0 && (
                <optgroup key={group.id} label={t.areas[group.id as AreaId] ?? knowledge.area(group.id)}>
                  {group.items.map((one) => (
                    <option key={one.id} value={one.id}>{one.name}</option>
                  ))}
                </optgroup>
              ),
          )}
        </select>
      )}
    </Field>
  )
}

/** The fields of one result as text. The server reads "<5", "1:320" and "negative" as well. */
export function ResultFields(props: {
  text: ResultText
  onChange: (text: ResultText) => void
  markerHelp?: string
  openMarker?: string
}) {
  const { t } = useWords()
  const { knowledge } = usePerson()
  const { text } = props
  const set = (part: Partial<ResultText>) => props.onChange({ ...text, ...part })
  // The unit that came with the marker and not from a person. It goes with the marker again.
  const filled = useRef('')
  const units = text.marker_id ? (knowledge.markers.get(text.marker_id)?.units ?? []) : []
  const own = useOwnMarkers()
  const ownNow = text.marker_id ? undefined : own.find((one) => one.key === nameKey(text.name))
  const pick = (marker_id: string | null, name: string, usual: string) => {
    const keep = text.unit !== '' && text.unit !== filled.current
    filled.current = keep ? '' : usual
    set({ marker_id, name, unit: keep ? text.unit : usual })
  }
  return (
    <>
      <MarkerField
        value={text.marker_id}
        help={props.markerHelp}
        open={props.openMarker}
        onPick={(id) => pick(id, id ? knowledge.marker(id) : ownNow ? '' : text.name, (id ? knowledge.markers.get(id)?.unit : null) ?? '')}
        own={{ all: own, now: ownNow, onPick: (one) => pick(null, one.name, one.unit) }}
      />
      {!text.marker_id && (
        <TextField
          className="col-span-full"
          label={t.results.nameOf}
          help={t.results.nameHelp}
          required
          maxLength={100}
          value={text.name}
          onChange={(event) => set({ name: event.target.value })}
        />
      )}
      <TextField
        label={t.values.value}
        help={t.results.valueHelp}
        required
        maxLength={200}
        autoComplete="off"
        value={text.value}
        onChange={(event) => set({ value: event.target.value })}
      />
      <TextField
        label={t.values.unit}
        maxLength={40}
        autoComplete="off"
        list="units"
        value={text.unit}
        onChange={(event) => {
          filled.current = ''
          set({ unit: event.target.value })
        }}
      />
      <datalist id="units">
        {units.map((one) => (
          <option key={one} value={one} />
        ))}
      </datalist>
      <TextField
        className="col-span-full"
        label={t.results.printedRange}
        help={t.results.rangeHelp}
        maxLength={200}
        autoComplete="off"
        value={text.range}
        onChange={(event) => set({ range: event.target.value })}
      />
      <NameHint text={text} onChange={set} />
    </>
  )
}

/** Two samples of one day differ in their time. */
export function TimeField(props: { value: string | null; onChange: (time: string | null) => void }) {
  const { t } = useWords()
  return (
    <TextField
      label={t.values.time}
      help={t.values.timeHelp}
      type="time"
      value={props.value ?? ''}
      onChange={(event) => props.onChange(event.target.value || null)}
    />
  )
}

/** Saves something typed in. The server asks back once if it may be a mistake or a duplicate. */
export function useSave() {
  const { busy, error, run } = useAction()
  const [doubts, setDoubts] = useState<Doubt[]>([])
  // `then`: loads what comes next. Until it is there, the buttons stay locked, so that a quick
  // second click does not change the answer that was just saved.
  const save = async (send: (confirmed: boolean) => Promise<unknown>, confirmed = false, then?: () => Promise<unknown>) => {
    let asked: Doubt[] = []
    const done = await run(async () => {
      try {
        await send(confirmed)
      } catch (caught) {
        if (!(caught instanceof Refusal) || caught.code !== 'please_confirm') throw caught
        asked = caught.details.doubts ?? []
        return
      }
      await then?.()
    })
    setDoubts(asked)
    return done && asked.length === 0
  }
  return { busy, error, run, save, doubts, forget: () => setDoubts([]) }
}

export function Doubts(props: { doubts: Doubt[]; value?: string; busy: boolean; onSave: () => void }) {
  const { t, number } = useWords()
  const words = t.review.questions
  const explain = (one: Doubt) => {
    if (one.code === 'duplicate')
      return one.same ? words.duplicateSame : words.duplicateOther([one.text, one.unit].filter(Boolean).join(' '))
    if (one.code === 'decimal_point')
      return typeof one.usual === 'number' && props.value
        ? words.decimal(props.value, `${number(one.usual)} ${one.unit ?? ''}`.trim()) : words.decimalNew
    return words.unlikely
  }
  return (
    <div role="alert">
      {props.doubts.length > 0 && (
        <Notice>
          <p className="font-semibold">{t.results.doubts}</p>
          <ul className="mt-1 mb-2.5 grid max-w-[60ch] gap-1.5">
            {props.doubts.map((one) => <li key={one.code}>{explain(one)}</li>)}
          </ul>
          <Button disabled={props.busy} onClick={props.onSave}>{t.results.saveAnyway}</Button>
        </Notice>
      )}
    </div>
  )
}

export const FORM = 'mt-4 grid grid-cols-2 items-start gap-3'
const EMPTY: ResultText = { marker_id: null, name: '', value: '', unit: '', range: '', note: '' }

export function AddResult() {
  const { t } = useWords()
  const { base, reload } = usePerson()
  const [text, setText] = useState(EMPTY)
  const [day, setDay] = useState(today())
  const [time, setTime] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  const { busy, error, save, doubts, forget } = useSave()
  const send = async (confirmed: boolean) => {
    setSaved(false)
    const done = await save(async (sure) => {
      await post(`${base}/results`, { ...text, date: day, time, confirmed: sure })
      await reload()
    }, confirmed)
    if (done) {
      setText({ ...EMPTY, marker_id: null })
      setSaved(true)
    }
  }
  return (
    <>
      <h2 className="text-2xl leading-tight font-semibold tracking-tight">{t.results.add}</h2>
      <p className="mt-1 text-quiet">{t.results.addText}</p>
      <form onSubmit={onSubmit(() => send(false))} onChange={forget} className={FORM}>
        <TextField
          label={t.results.day}
          type="date"
          required
          max={today()}
          value={day}
          onChange={(event) => setDay(event.target.value)}
        />
        <TimeField value={time} onChange={setTime} />
        <ResultFields text={text} onChange={(one) => { setText(one); setSaved(false) }} />
        <div className="col-span-full grid gap-3">
          <Message text={error} />
          <Doubts doubts={doubts} value={text.value} busy={busy} onSave={() => void send(true)} />
          <Message good text={saved ? t.results.added : null} />
          <div><Button type="submit" look="primary" disabled={busy}>{t.common.save}</Button></div>
        </div>
      </form>
    </>
  )
}

export type Detail = Result & {
  printed: { name?: string; value: string; unit: string; range: string }
  note: string
  page: number | null
  first: { name?: string; value: string; unit: string; range: string } | null
  report: { id: string; file_name: string } | null
  personal: PersonalRange | null
}

export function CorrectResult(props: { result: Result; onClose: () => void }) {
  const { t, date } = useWords()
  const { base, canEdit, reload, to } = usePerson()
  const values = useValues()
  // Whoever corrects a value compares it with the report.
  const result = asPrinted(props.result)
  const path = `${base}/results/${result.id}`
  const { data, reload: again, error: missing } = useLoad<Detail>(path)
  const { data: changes, reload: reloadChanges } = useLoad<Change[]>(`${base}/changes`)
  const [text, setText] = useState<ResultText | null>(null)
  const [day, setDay] = useState(result.date)
  const [time, setTime] = useState(result.time)
  const [saved, setSaved] = useState(false)
  const { busy, error, run, save, doubts, forget } = useSave()
  const { problem } = useWords()
  useEffect(() => {
    if (!data) return
    const { value, unit, range } = data.printed
    setText({ marker_id: data.marker_id, name: data.name, value, unit, range, note: data.note })
    setDay(data.date)
    setTime(data.time)
  }, [data])
  const change = (action: () => Promise<unknown>) =>
    run(async () => {
      setSaved(false)
      await action()
      await Promise.all([reload(), again(), reloadChanges()])
    })
  const correct = async (confirmed: boolean) => {
    setSaved(false)
    const done = await save(async (sure) => {
      await put(path, { ...text, date: day, time, date_source: data?.date_source, seen: data, confirmed: sure })
      await Promise.all([reload(), again(), reloadChanges()])
    }, confirmed)
    if (done) setSaved(true)
  }
  if (!data || !text)
    return <p className="text-quiet">{missing ? problem(missing) : t.common.loading}</p>
  const original = data.first ?? data.printed
  const mine = (changes ?? []).filter((one) => one.item_id === result.id)
  return (
    <>
      <h2 className="text-2xl leading-tight font-semibold tracking-tight">{values.name(result)}</h2>
      <p className="mt-1 flex flex-wrap items-center gap-x-1.5 text-quiet">
        {values.when(result)}, <Dot one={result} /> {values.status(result)}
        {!result.used && `, ${t.results.notUsed}`}
      </p>
      {props.result.original && <p className="mt-1 max-w-[64ch]">{t.units.shown(values.withUnit(props.result))}</p>}
      {result.clarified && (
        <p className="mt-1 max-w-[64ch] whitespace-pre-line">{t.risks.clarifiedOn(date(result.clarified.date), result.clarified.by)} {result.clarified.note}</p>
      )}
      {result.ai && <AiNotice path={path} onDone={() => Promise.all([reload(), again()])} />}
      {result.range && (
        <p className="mt-0.5 text-[13px] text-quiet">
          {values.range(result.range)} {result.range.unit}, {t.values.sources[result.range.source]}
          {!result.range.checked && `. ${t.values.unchecked}`}
        </p>
      )}
      {data.report && (
        <>
          <h3 className="mt-4 mb-1.5 text-[13px] font-medium text-quiet">{t.results.printed}</h3>
          <Printed text={original} />
          <p className="mt-1.5 text-[13px] text-quiet">
            {data.page ? t.results.pageOf(data.page, data.report.file_name) : data.report.file_name}
          </p>
          <LinkButton to={to(`reports/${data.report.id}${data.page ? `?page=${data.page}` : ''}`)}>
            {t.results.openReport}
          </LinkButton>
        </>
      )}
      {canEdit && (
        <form
          className={FORM}
          onSubmit={onSubmit(() => correct(false))}
          onChange={forget}
        >
          <TextField
            label={t.results.day}
            type="date"
            required
            max={today()}
            value={day}
            onChange={(event) => setDay(event.target.value)}
          />
          <TimeField value={time} onChange={setTime} />
          <ResultFields text={text} onChange={(one) => { setText(one); setSaved(false) }} />
          <TextField
            className="col-span-full"
            label={t.values.note}
            maxLength={500}
            value={text.note}
            onChange={(event) => setText({ ...text, note: event.target.value })}
          />
          <div className="col-span-full grid gap-3">
            <Message text={error} />
            <Doubts doubts={doubts} value={text.value} busy={busy} onSave={() => void correct(true)} />
            <Message good text={saved ? t.common.saved : null} />
            <div className="flex flex-wrap gap-2.5">
              <Button type="submit" look="primary" disabled={busy}>{t.results.save}</Button>
              <Button disabled={busy} onClick={() => change(() => put(`${path}/used`, { used: !result.used }))}>
                {result.used ? t.results.leaveOut : t.results.useAgain}
              </Button>
              {!result.report_id && (
                <Button
                  look="danger"
                  disabled={busy}
                  onClick={() => run(async () => { await remove(path); props.onClose(); await reload() })}
                >
                  {t.results.delete}
                </Button>
              )}
            </div>
          </div>
        </form>
      )}
      {result.marker_id && (
        <>
          <PersonalRangeForm key={JSON.stringify(data.personal)} marker={result.marker_id} unit={result.unit} personal={data.personal} onSaved={() => Promise.all([reload(), again(), reloadChanges()])} />
          <LinkButton to={to(trendPage(result))}>{t.overview.openTrend}</LinkButton>
        </>
      )}
      {mine.length > 0 && (
        <section className="mt-3">
          <h3 className="mb-1 font-semibold">{t.results.history}</h3>
          <ChangeList changes={mine} onUndo={([id]) => change(() => post(`${base}/changes/${id}/undo`))} busy={busy} />
        </section>
      )}
    </>
  )
}

/** Text as on the paper, on a light card in both themes. */
export function Printed(props: { text: { name?: string; value: string; unit: string; range: string } }) {
  const { text } = props
  return (
    <div className="paper flex flex-wrap gap-x-4 gap-y-0.5">
      <span className="flex-auto">{text.name}</span>
      <mark className="bg-[#ffe08a] px-1 text-inherit">{text.value || '–'}</mark>
      <span>{text.unit}</span>
      <span>{text.range}</span>
    </div>
  )
}

export function PersonalRangeForm(props: {
  marker: string
  unit: string | null
  title?: string
  personal: PersonalRange | null
  onSaved: () => Promise<unknown>
}) {
  const { t } = useWords()
  const { base, canEdit } = usePerson()
  const { personal, marker } = props
  const [range, setRange] = useState(personal?.printed ?? '')
  const [unit, setUnit] = useState(personal?.unit ?? props.unit ?? '')
  const [note, setNote] = useState(personal?.note ?? '')
  const { busy, error, run } = useAction()
  const path = `${base}/ranges/${encodeURIComponent(marker)}`
  if (!canEdit)
    return personal && <p className="mt-3">{t.results.personalIs(personal.printed, personal.unit ?? '')} {personal.note}</p>
  return (
    <details className="mt-3" open={Boolean(personal)}>
      <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{props.title ?? t.results.personal}</summary>
      <p className="text-[13px] text-quiet">{t.results.personalText}</p>
      <form
        className={FORM}
        onSubmit={onSubmit(() => run(async () => { await put(path, { range, unit, note, seen: personal }); await props.onSaved() }))}
      >
        <TextField label={t.values.range} help={t.results.rangeHelp} required maxLength={100} value={range} onChange={(event) => setRange(event.target.value)} />
        <TextField label={t.values.unit} maxLength={40} value={unit} onChange={(event) => setUnit(event.target.value)} />
        <TextField className="col-span-full" label={t.values.note} help={t.results.personalNote} maxLength={500} value={note} onChange={(event) => setNote(event.target.value)} />
        <div className="col-span-full grid gap-3">
          <Message text={error} />
          <div className="flex flex-wrap gap-2.5">
            <Button type="submit" disabled={busy}>{t.results.savePersonal}</Button>
            {personal && (
              <Button look="link" disabled={busy} onClick={() => run(async () => { await remove(path); await props.onSaved() })}>
                {t.common.remove}
              </Button>
            )}
          </div>
        </div>
      </form>
    </details>
  )
}

