import { useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { type Catalog, type Name, post, put, Refusal, remove } from '../api'
import type { AreaId } from '../BodyMap'
import { useLoad } from '../data'
import { useWords } from '../i18n'
import { SCROLL } from '../scroll'
import type { Texts } from '../texts.en'
import {
  Button, Field, FormDialog, LinkButton, Message, Notice, onSubmit, Row, Section, SelectField,
  TextField, useAction,
} from '../ui'
import { StateIcon } from '../values'
import { Check } from './model'
import { readNumber } from './people'
import { SettingsTitle } from './settings-title'

type ReviewState = 'unchecked' | 'checked' | 'rejected'
type Review = { state: ReviewState; source: string; reviewer: string; date: string | null }
type Bounds = {
  low: number | null
  high: number | null
  unit: string | null
  expected: string[]
  highest_titer: number | null
  sex: 'female' | 'male' | 'diverse' | null
  age_from: number | null
  age_to: number | null
  condition: Name | null
  review: Review
}
type Limit = { level: 'notable' | 'act_soon'; side: 'above' | 'below'; value: number; unit: string | null; review: Review }
type MarkerEntry = {
  id: string
  name: Name
  spellings: string[]
  material: string
  unit: string | null
  units: string[]
  ranges: Bounds[]
  limits: Limit[]
  conversions: { from: string; to: string; factor: number; offset: number; review: Review }[]
  clear_change: { percent: number; review: Review } | null
  current_months: number
  area: string
  judged: boolean
}
type Line = { id: string; name: Name | null; state: ReviewState | 'nothing'; changed: boolean; conflict: boolean }
type Overview = {
  version: string
  date: string
  notes: Name
  loaded_by: string | null
  loaded_at: string | null
  shipped: string
  unusable: string[]
  markers: (Line & { area: string; unit: string | null; material: string; judged: boolean; ranges: Bounds[] })[]
  patterns: Line[]
  areas: Line[]
  rules: (Line & { value: number })[]
  effects: (Line & { results: EffectPart[] })[]
}
type Kind = 'markers' | 'patterns' | 'areas' | 'rules' | 'effects'
type EffectPart = { marker: string; state: 'above' | 'below' }

export function KnowledgePage() {
  const { kind, entryId } = useParams()
  return kind && entryId ? <Entry key={entryId} kind={kind as Kind} id={entryId} /> : <List />
}

const STATE = { checked: 'fine', unchecked: 'no_data', rejected: 'notable', nothing: 'no_data' } as const

function List() {
  const { t, date, dateTime, language, number, problem } = useWords()
  const { data, reload, error } = useLoad<Overview>('/admin/knowledge')
  const effects = (data?.effects ?? []).map((one) => ({ ...one, name: effectName(data!.markers, one.results, t) }))
  const [query, setQuery] = useState('')
  const [only, setOnly] = useState<'all' | 'changed' | 'unchecked'>('all')
  const word = query.trim().toLowerCase()
  const fits = (one: Line) =>
    `${one.name?.de} ${one.name?.en} ${one.id}`.toLowerCase().includes(word) &&
    (only === 'all' || (only === 'changed' ? one.changed : one.state !== 'checked'))
  const order = data?.areas.map((one) => one.id) ?? []
  const markers = (data?.markers ?? []).filter(fits)
    .sort((a, b) => order.indexOf(a.area) - order.indexOf(b.area) || a.name![language].localeCompare(b.name![language], language))
  const conflicts = data ? [...data.markers, ...data.patterns, ...data.areas, ...data.rules, ...effects].filter((one) => one.conflict) : []
  const k = t.knowledge
  return (
    <>
      <SettingsTitle title={t.settings.knowledge} intro={k.intro} />
      {!data ? <p className="text-quiet">{error ? problem(error) : t.common.loading}</p> : (
        <>
          <Notice>
            <p>{k.reviewNote}</p>
          </Notice>
          <p className="mt-3">
            <strong className="font-semibold">{k.version(data.version, date(data.date))}</strong>{' '}
            {data.loaded_by && data.loaded_at ? k.loaded(data.loaded_by, dateTime(data.loaded_at)) : k.shipped}
          </p>
          <p className="max-w-[72ch] text-quiet">{data.notes[language]}</p>
          <PackageFile data={data} onChange={reload} />
          {conflicts.length > 0 && (
            <Section title={k.conflicts}>
              <p className="text-quiet">{k.conflictsText}</p>
              <ul>
                {conflicts.map((one) => (
                  <Row key={one.id} title={one.name?.[language] ?? one.id}>
                    <LinkButton to={`/settings/knowledge/${kindOf(data, one)}/${one.id}`}>{k.decide}</LinkButton>
                  </Row>
                ))}
              </ul>
            </Section>
          )}
          <Section title={k.markers(data.markers.length)}>
            <div className="flex flex-wrap gap-2.5">
              <input type="search" aria-label={t.results.search} placeholder={t.results.search} value={query} onChange={(event) => setQuery(event.target.value)} className="field flex-[1_1_220px]" />
              <select aria-label={t.results.show} value={only} onChange={(event) => setOnly(event.target.value as typeof only)} className="field sm:max-w-[240px]">
                {(['all', 'unchecked', 'changed'] as const).map((one) => <option key={one} value={one}>{k.only[one]}</option>)}
              </select>
            </div>
            <ul className="mt-2">
              {markers.map((one) => (
                <EntryLine key={one.id} kind="markers" line={one} detail={[t.areas[one.area as AreaId] ?? t.areaOther, one.unit ?? '', one.material === 'blood' ? '' : k.materials[one.material as 'urine']].filter(Boolean).join(' · ')} />
              ))}
            </ul>
            {!markers.length && <p className="mt-3">{t.results.noMatch}</p>}
          </Section>
          <Section title={k.patterns}>
            <p className="text-quiet">{k.patternsText}</p>
            <ul>{data.patterns.filter(fits).map((one) => <EntryLine key={one.id} kind="patterns" line={one} />)}</ul>
          </Section>
          <Section title={k.effects}>
            <p className="text-quiet">{k.effectsText}</p>
            <ul>{effects.filter(fits).map((one) => <EntryLine key={one.id} kind="effects" line={one} />)}</ul>
          </Section>
          <Section title={k.rules}>
            <p className="text-quiet">{k.rulesText}</p>
            <ul>
              {data.rules.map((one) => (
                <EntryLine key={one.id} kind="rules" line={{ ...one, name: { de: k.ruleNames[one.id as RuleId], en: k.ruleNames[one.id as RuleId] } }} detail={number(one.value)} />
              ))}
            </ul>
          </Section>
          <Section title={k.areas}>
            <p className="text-quiet">{k.areasText}</p>
            <ul>{data.areas.map((one) => <EntryLine key={one.id} kind="areas" line={one} />)}</ul>
          </Section>
        </>
      )}
    </>
  )
}
type RuleId = keyof Texts['knowledge']['ruleNames']

const kindOf = (data: Overview, line: Line): Kind =>
  (['markers', 'patterns', 'areas', 'rules'] as const).find((kind) => (data[kind] as Line[]).includes(line)) ?? 'effects'

/** They have no name of their own: "Above the range: LDL cholesterol". */
function effectName(markers: { id: string; name: Name | null }[], results: EffectPart[], t: Texts): Name {
  const name = (language: 'de' | 'en') =>
    (['above', 'below'] as const).flatMap((state) => {
      const names = results.filter((one) => one.state === state)
        .map((one) => markers.find((marker) => marker.id === one.marker)?.name?.[language] ?? one.marker)
      return names.length ? [`${t.knowledge.effectState[state]}: ${names.join(', ')}`] : []
    }).join('; ')
  return { de: name('de'), en: name('en') }
}

function EntryLine(props: { kind: Kind; line: Line; detail?: string }) {
  const { t, language } = useWords()
  const { line } = props
  return (
    <li>
      <Link to={`/settings/knowledge/${props.kind}/${line.id}`} className="flex min-h-13 items-center gap-3 border-b border-line px-2 py-1.5 hover:bg-surface">
        <span className="min-w-0 flex-1 break-words">
          {line.name?.[language] ?? line.id}
          {props.detail && <span className="block text-[13px] text-quiet">{props.detail}</span>}
        </span>
        <span className="flex items-center gap-1.5 text-right text-[13px] text-quiet">
          {line.changed && `${t.knowledge.changedHere} · `}
          {t.knowledge.states[line.state]}
          <StateIcon state={STATE[line.state]} size={16} />
        </span>
      </Link>
    </li>
  )
}

type Preview = {
  version: string
  current: string
  notes: Name
  changes: { kind: string; id: string; change: 'added' | 'changed' | 'removed'; fields: string[] }[]
  conflicts: string[]
  unusable: string[]
  status_changes: number
}

function PackageFile(props: { data: Overview; onChange: () => Promise<void> }) {
  const { t, language } = useWords()
  const k = t.knowledge
  const input = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<{ blob: Blob; preview: Preview } | null>(null)
  const { busy, error, run } = useAction()
  const faults = useFaults()
  const count = (change: string) => file?.preview.changes.filter((one) => one.change === change).length ?? 0
  return (
    <>
      <div className="mt-1 flex flex-wrap gap-x-6">
        <a href="/api/admin/knowledge/download" className="inline-flex min-h-11 items-center font-medium text-accent">{k.download}</a>
        <Button look="link" disabled={busy} onClick={() => input.current?.click()}>{k.upload}</Button>
        {props.data.loaded_by && (
          <Button look="link" disabled={busy} onClick={() => run(async () => { await remove('/admin/knowledge/file'); await props.onChange() })}>{k.unload(props.data.shipped)}</Button>
        )}
      </div>
      <input
        ref={input}
        type="file"
        hidden
        accept="application/json,.json"
        onChange={(event) => {
          const blob = event.target.files?.[0]
          event.target.value = ''
          if (blob) void run(() => faults.watch(async () => setFile({ blob, preview: await post<Preview>('/admin/knowledge/file/preview', blob) })))
        }}
      />
      {!file && <Message text={error} />}
      {!file && faults.list}
      {file && (
        <FormDialog
          open
          onClose={() => setFile(null)}
          title={k.previewTitle(file.preview.version)}
          text={file.preview.notes[language]}
          button={k.load}
          busy={busy}
          error={error}
          onSubmit={() => run(async () => { await post('/admin/knowledge/file', file.blob); setFile(null); await props.onChange() })}
        >
          <ul className="list-disc pl-5">
            <li>{k.previewCounts(count('added'), count('changed'), count('removed'))}</li>
            <li>{k.previewStatus(file.preview.status_changes)}</li>
            {file.preview.conflicts.length > 0 && <li>{k.previewConflicts(file.preview.conflicts.join(', '))}</li>}
            {file.preview.unusable.length > 0 && <li>{k.previewUnusable(file.preview.unusable.join(', '))}</li>}
          </ul>
        </FormDialog>
      )}
    </>
  )
}

/** Shows what is wrong in an entry or a file. */
function useFaults() {
  const { t } = useWords()
  const [faults, setFaults] = useState<{ code: string; entry: string; detail: string }[]>([])
  return {
    async watch(action: () => Promise<unknown>) {
      setFaults([])
      try {
        await action()
      } catch (error) {
        if (error instanceof Refusal) setFaults(error.details.faults ?? [])
        throw error
      }
    },
    list: faults.length > 0 && (
      <ul className="list-disc pl-5 text-[14px]">
        {faults.map((one, index) => (
          <li key={index} className="break-words">
            {t.knowledge.faults[one.code as keyof Texts['knowledge']['faults']] ?? one.code}
            {[one.entry, one.detail].some(Boolean) && `: ${[one.entry, one.detail].filter(Boolean).join(', ')}`}
          </li>
        ))}
      </ul>
    ),
  }
}

type EntryData = {
  content: Record<string, unknown>
  package: Record<string, unknown> | null
  changed_by: string | null
  changed_at: string | null
  conflict: boolean
  used: boolean
}

function Entry(props: { kind: Kind; id: string }) {
  const { t, dateTime, language, problem } = useWords()
  const { kind, id } = props
  const path = `/admin/knowledge/${kind}/${id}`
  const { data, reload, error: missing } = useLoad<EntryData>(path)
  const { data: catalog } = useLoad<Catalog>(kind === 'effects' ? '/knowledge' : null)
  const { busy, error, setError, run } = useAction()
  const navigate = useNavigate()
  const [deleting, setDeleting] = useState(false)
  const faults = useFaults()
  const [saved, setSaved] = useState(false)
  const k = t.knowledge
  const change = (action: () => Promise<unknown>) =>
    run(async () => { setSaved(false); await faults.watch(action); await reload(); setSaved(true) })
  // Entries that only exist here are gone then.
  const reset = () =>
    data?.package ? change(() => remove(path))
      : run(async () => { await remove(path); navigate('/settings/knowledge', { replace: true }) })
  const save = (content: object) => change(() => put(path, { content, seen: data?.changed_at ?? null }))
  if (!data) return <p className="text-quiet">{missing ? problem(missing) : t.common.loading}</p>
  const name = kind === 'effects' ? effectName(catalog?.markers ?? [], data.content.results as EffectPart[], t) : data.content.name as Name | undefined
  const title = kind === 'rules' ? k.ruleNames[id as RuleId] : (name?.[language] ?? id)
  return (
    <>
      <LinkButton to="/settings/knowledge" state={SCROLL.back}>{k.back}</LinkButton>
      <SettingsTitle title={title} intro={data.changed_by && data.changed_at ? k.changedBy(data.changed_by, dateTime(data.changed_at)) : k.asShipped} />
      {!data.used && <Notice className="mb-4">{k.notUsed}</Notice>}
      {data.conflict && (
        <Notice className="mb-4">
          <p>{k.conflictText}</p>
          <div className="flex flex-wrap gap-x-6">
            <Button look="link" disabled={busy} onClick={() => change(() => post(`${path}/keep`))}>{k.keep}</Button>
            <Button look="link" disabled={busy} onClick={reset}>{k.reset}</Button>
          </div>
        </Notice>
      )}
      {kind === 'markers' && <MarkerForm key={data.changed_at ?? 'package'} content={data.content as unknown as MarkerEntry} busy={busy} onSave={save} />}
      {kind === 'rules' && <RuleForm key={data.changed_at ?? 'package'} content={data.content as { value: number }} busy={busy} onSave={save} />}
      {kind === 'effects' && <Effect content={data.content as unknown as EffectEntry} />}
      {kind === 'patterns' && <Source review={{ ...UNCHECKED, ...(data.content.review as Partial<Review>) }} />}
      <div className="mt-3 grid gap-2">
        <Message text={deleting ? null : error} />
        {faults.list}
        <Message good text={saved ? t.common.saved : null} />
        {data.changed_by && data.package && (
          <div><Button disabled={busy} onClick={reset}>{k.reset}</Button></div>
        )}
        {kind === 'markers' && data.changed_by && !data.package && !data.conflict && (
          <div><Button look="danger" disabled={busy} onClick={() => { setError(null); setDeleting(true) }}>{k.deleteOwn}</Button></div>
        )}
      </div>
      {deleting && (
        <FormDialog
          open
          danger
          onClose={() => setDeleting(false)}
          title={k.deleteOwnTitle(title)}
          text={k.deleteOwnText}
          button={k.deleteOwn}
          busy={busy}
          error={error}
          onSubmit={reset}
        />
      )}
      <Raw key={`${data.changed_at}raw`} content={data.content} busy={busy} onSave={save} open={kind === 'areas'} />
    </>
  )
}

/** Everything of an entry as text, for what the form does not offer. */
function Raw(props: { content: object; busy: boolean; open?: boolean; onSave: (content: object) => void }) {
  const { t } = useWords()
  const [text, setText] = useState(JSON.stringify(props.content, null, 2))
  const [wrong, setWrong] = useState(false)
  return (
    <details className="mt-6" open={props.open}>
      <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{t.knowledge.raw}</summary>
      <Field label={t.knowledge.rawLabel} help={t.knowledge.rawHelp} error={wrong ? t.knowledge.rawWrong : undefined}>
        {(link) => <textarea {...link} rows={18} spellCheck={false} className="field py-2 font-mono !text-[13px]" value={text} onChange={(event) => setText(event.target.value)} />}
      </Field>
      <Button
        className="mt-3"
        disabled={props.busy}
        onClick={() => {
          let content: unknown
          try { content = JSON.parse(text) } catch { content = null }
          setWrong(typeof content !== 'object' || content === null)
          if (typeof content === 'object' && content) props.onSave(content)
        }}
      >
        {t.common.save}
      </Button>
    </details>
  )
}

function Source(props: { review: Review }) {
  const { t, date } = useWords()
  const { review } = props
  const k = t.knowledge
  return (
    <p className="text-[13px] break-words text-quiet">
      {k.states[review.state]}
      {review.date && `, ${date(review.date)}`}
      {review.reviewer && `. ${review.reviewer === 'source-check' ? k.byAi : k.by(review.reviewer)}`}
      {review.source && ` ${k.source}: ${review.source}`}
    </p>
  )
}

type EffectEntry = { results: EffectPart[]; risk: Name; symptoms: Name; review?: Partial<Review> }

function Effect(props: { content: EffectEntry }) {
  const { t, language } = useWords()
  const { content } = props
  return (
    <div className="grid max-w-[72ch] gap-3">
      {(['risk', 'symptoms'] as const).map((part) => (
        <div key={part}>
          <h2 className="font-semibold">{t.risks[part === 'risk' ? 'consequences' : 'symptoms']}</h2>
          <p>{content[part][language]}</p>
        </div>
      ))}
      <Source review={{ ...UNCHECKED, ...content.review }} />
    </div>
  )
}

function RuleForm(props: { content: { value: number; review?: Review }; busy: boolean; onSave: (content: object) => void }) {
  const { t, number } = useWords()
  const [value, setValue] = useState(number(props.content.value))
  const read = readNumber(value)
  const parsed = read && read > 0 ? read : undefined
  return (
    <form className="grid gap-3" onSubmit={onSubmit(() => { if (parsed) props.onSave({ ...props.content, value: parsed }) })}>
      <TextField className="max-w-[240px]" label={t.values.value} inputMode="decimal" value={value} error={parsed ? undefined : t.people.numberWrong} onChange={(event) => setValue(event.target.value)} />
      <div><Button type="submit" look="primary" disabled={props.busy}>{t.common.save}</Button></div>
    </form>
  )
}

const UNCHECKED: Review = { state: 'unchecked', source: '', reviewer: '', date: null }
const EMPTY: Bounds = {
  low: null, high: null, unit: null, expected: [], highest_titer: null, sex: null, age_from: null,
  age_to: null, condition: null, review: UNCHECKED,
}

/** The server leaves out everything that has its default value. */
function filled(short: Partial<MarkerEntry>): MarkerEntry {
  const review = (one?: Partial<Review>) => ({ ...UNCHECKED, ...one })
  return {
    spellings: [], material: 'blood', unit: null, units: [], clear_change: null, current_months: 12,
    judged: true, id: '', name: { de: '', en: '' }, area: '', ...short,
    ranges: (short.ranges ?? []).map((one) => ({ ...EMPTY, ...one, review: review(one.review) })),
    limits: (short.limits ?? []).map((one) => ({ ...one, unit: one.unit ?? null, review: review(one.review) })),
    conversions: (short.conversions ?? []).map((one) => ({ ...one, offset: one.offset ?? 0, review: review(one.review) })),
  }
}

/** With a key, so that a field stays with its range if the one before is removed. */
let lastKey = 0
const numbered = <T,>(one: T): T & { key: number } => ({ ...one, key: ++lastKey })
const plain = <T,>({ key: _key, ...one }: T & { key: number }) => one

function MarkerForm(props: { content: MarkerEntry; busy: boolean; onSave: (content: object) => void }) {
  const { t, language } = useWords()
  const k = t.knowledge
  const content = useMemo(() => filled(props.content), [props.content])
  const [spellings, setSpellings] = useState(content.spellings.join('\n'))
  const [months, setMonths] = useState(String(content.current_months))
  const [judged, setJudged] = useState(content.judged)
  const [ranges, setRanges] = useState(() => content.ranges.map(numbered))
  const [limits, setLimits] = useState(() => content.limits.map(numbered))
  // Fields whose text is no number. Without them, the number before would be saved.
  const [wrong, setWrong] = useState<string[]>([])
  const mark = (field: string) => (isWrong: boolean) =>
    setWrong((all) => [...all.filter((one) => one !== field), ...(isWrong ? [field] : [])])
  const forget = (key: number) => setWrong((all) => all.filter((one) => !one.startsWith(`${key} `)))
  const set = <T,>(list: T[], index: number, part: Partial<T>) => list.map((one, at) => (at === index ? { ...one, ...part } : one))
  const units = useMemo(() => [...new Set([content.unit, ...content.units].filter((one): one is string => Boolean(one)))], [content])
  return (
    <form
      className="grid gap-4"
      onSubmit={onSubmit(() => {
        if (wrong.length) return
        props.onSave({
          ...content, ranges: ranges.map(plain), limits: limits.map(plain), judged, current_months: Number(months) || content.current_months,
          spellings: spellings.split('\n').map((one) => one.trim()).filter(Boolean),
        })
      })}
    >
      <h2 className="text-[17px] font-semibold">{k.ranges}</h2>
      <p className="-mt-3 text-quiet">{k.rangesText}</p>
      {ranges.map((one, index) => (
        <fieldset key={one.key} className="rounded-lg border border-line p-4">
          <legend className="px-1.5 text-[13px] text-quiet">
            {k.rangeName(index + 1)}{one.condition && `: ${one.condition[language]}`}
          </legend>
          {one.expected.length || one.highest_titer !== null ? (
            <p>{one.expected.length ? t.values.expect(one.expected.join(', ')) : t.values.upTo(`1:${one.highest_titer}`)}</p>
          ) : (
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
              <NumberInput label={k.low} onWrong={mark(`${one.key} low`)} value={one.low} onChange={(low) => setRanges(set(ranges, index, { low }))} />
              <NumberInput label={k.high} onWrong={mark(`${one.key} high`)} value={one.high} onChange={(high) => setRanges(set(ranges, index, { high }))} />
              <SelectField label={t.values.unit} value={one.unit ?? ''} onPick={(unit) => setRanges(set(ranges, index, { unit: unit || null }))} options={[['', k.noUnit], ...units.map((unit) => [unit, unit] as const)]} />
              <SelectField label={k.sex} value={one.sex ?? ''} onPick={(sex) => setRanges(set(ranges, index, { sex: sex || null }))} options={[['', k.everybody], ['female', t.people.sexes.female], ['male', t.people.sexes.male], ['diverse', t.people.sexes.diverse]]} />
              <NumberInput positive label={k.ageFrom} onWrong={mark(`${one.key} from`)} value={one.age_from} onChange={(age_from) => setRanges(set(ranges, index, { age_from }))} />
              <NumberInput positive label={k.ageTo} onWrong={mark(`${one.key} to`)} value={one.age_to} onChange={(age_to) => setRanges(set(ranges, index, { age_to }))} />
            </div>
          )}
          <ReviewFields review={one.review} onChange={(review) => setRanges(set(ranges, index, { review }))} />
          <Button look="link" onClick={() => { forget(one.key); setRanges(ranges.filter((_one, at) => at !== index)) }}>{k.removeRange}</Button>
        </fieldset>
      ))}
      <div><Button onClick={() => setRanges([...ranges, numbered({ ...EMPTY, unit: content.unit })])}>{k.addRange}</Button></div>

      {limits.length > 0 && (
        <>
          <h2 className="mt-2 text-[17px] font-semibold">{k.limits}</h2>
          <p className="-mt-3 text-quiet">{k.limitsText}</p>
          {limits.map((one, index) => (
            <fieldset key={one.key} className="rounded-lg border border-line p-4">
              <legend className="px-1.5 text-[13px] text-quiet">{k.limitName[one.level][one.side]}</legend>
              <NumberInput required onWrong={mark(`${one.key} value`)} label={`${t.values.value}${one.unit ? ` (${one.unit})` : ''}`} value={one.value} onChange={(value) => { if (value !== null) setLimits(set(limits, index, { value })) }} />
              <ReviewFields review={one.review} onChange={(review) => setLimits(set(limits, index, { review }))} />
              <Button look="link" onClick={() => { forget(one.key); setLimits(limits.filter((_one, at) => at !== index)) }}>{k.removeLimit}</Button>
            </fieldset>
          ))}
        </>
      )}
      {content.conversions.length > 0 && (
        <>
          <h2 className="mt-2 text-[17px] font-semibold">{k.conversions}</h2>
          <ul className="-mt-2">
            {content.conversions.map((one) => (
              <li key={`${one.from}${one.to}`} className="border-b border-line py-2">
                1 {one.from} = {one.factor}{one.offset ? ` ${one.offset > 0 ? '+' : '−'} ${Math.abs(one.offset)}` : ''} {one.to}
                <Source review={one.review} />
              </li>
            ))}
          </ul>
        </>
      )}
      <h2 className="mt-2 text-[17px] font-semibold">{k.reading}</h2>
      <Field label={k.spellings} help={k.spellingsHelp}>
        {(link) => <textarea {...link} rows={6} className="field py-2" value={spellings} onChange={(event) => setSpellings(event.target.value)} />}
      </Field>
      <TextField className="max-w-[260px]" label={k.months} help={k.monthsHelp} type="number" min={1} max={240} value={months} onChange={(event) => setMonths(event.target.value)} />
      <Check label={k.judged} help={k.judgedHelp} checked={judged} onChange={setJudged} />
      <div><Button type="submit" look="primary" disabled={props.busy}>{t.common.save}</Button></div>
    </form>
  )
}

function NumberInput(props: { label: string; value: number | null; positive?: boolean; required?: boolean; onWrong: (wrong: boolean) => void; onChange: (value: number | null) => void }) {
  const { t, number } = useWords()
  const [text, setText] = useState(props.value === null ? '' : number(props.value))
  const read = (text: string) => {
    const value = readNumber(text)
    if (value === null && props.required) return undefined
    return props.positive && typeof value === 'number' && value < 0 ? undefined : value
  }
  const wrong = read(text) === undefined
  return (
    <TextField
      label={props.label}
      inputMode="decimal"
      value={text}
      error={wrong ? t.people.numberWrong : undefined}
      onChange={(event) => {
        setText(event.target.value)
        const value = read(event.target.value)
        props.onWrong(value === undefined)
        if (value !== undefined) props.onChange(value)
      }}
    />
  )
}

function ReviewFields(props: { review: Review; onChange: (review: Review) => void }) {
  const { t } = useWords()
  const k = t.knowledge
  const { review } = props
  return (
    <div className="mt-3 grid gap-3 sm:grid-cols-3">
      <SelectField label={k.state} value={review.state} onPick={(state) => props.onChange({ ...review, state })} options={(['unchecked', 'checked', 'rejected'] as const).map((one) => [one, k.states[one]] as const)} />
      <TextField className="sm:col-span-2" label={k.source} maxLength={300} value={review.source} onChange={(event) => props.onChange({ ...review, source: event.target.value })} />
      <div className="col-span-full"><Source review={{ ...review, source: '' }} /></div>
    </div>
  )
}
