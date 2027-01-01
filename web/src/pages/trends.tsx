import { type ComponentProps, useMemo, useState } from 'react'
import { Link, Navigate, useParams } from 'react-router'
import { isActive, type Result } from '../api'
import type { AreaId } from '../BodyMap'
import { canDraw, drawnDays } from '../chart'
import { usePerson, useTasks } from '../data'
import { useWords } from '../i18n'
import { useMedicationDuring } from '../medication'
import { useSignedIn } from '../session'
import { SCROLL } from '../scroll'
import { BatchState, useWriting } from '../texts'
import { Button, Choices, LinkButton, Message, PageTitle, SubTabs, useWide } from '../ui'
import { byUnit, Dot, homePage, isOff, markerPage, series, useValues } from '../values'
import { GlucoseTrend } from './glucose-trend'
import { MarkerTexts, useExplanations } from './marker-texts'
import { MedicationTrend } from './medication-trend'
import { Courses } from './overview'
import { PressureTrend } from './pressure-trend'
import { useGlucose } from './readings'
import { Hba1cAndGlucose, UnitChoice } from './unit-choice'
import { WeightTrend } from './weight-trend'
import { NeededTexts } from './write-texts'

const VIEWS = ['', 'pressure', 'glucose', 'weight', 'medication'] as const

/** What the results say over time. The single values are under the results. */
export function Trends() {
  const { t } = useWords()
  const { to } = usePerson()
  const { '*': rest = '' } = useParams()
  const [view = '', id] = rest.split('/')
  // The name of a marker the app does not know can contain a slash.
  const marker = (view === 'marker' && rest.slice('marker/'.length)) || undefined
  return (
    <>
      {/* On narrow screens the opened marker takes the place of the title. */}
      {marker && <h1 className="sr-only lg:hidden">{t.nav.trends}</h1>}
      <div className={marker ? 'max-lg:hidden' : ''}>
        <PageTitle>{t.nav.trends}</PageTitle>
        <SubTabs
          label={t.results.views}
          tabs={VIEWS.map((one) => ({
            to: to(one ? `trends/${one}` : 'trends'),
            name: t.results.tabs[one || 'all'],
            // The marker that is open belongs to the first view.
            open: view === one || (one === '' && view === 'marker'),
          }))}
        />
      </div>
      {view === 'pressure' ? <PressureTrend />
        : view === 'glucose' ? <GlucoseTrend context={id} />
        : view === 'weight' ? <WeightTrend />
        : view === 'medication' ? <MedicationTrend />
        : <LabTrends marker={marker} />}
    </>
  )
}

function LabTrends(props: { marker?: string }) {
  const { t, language } = useWords()
  const { me } = useSignedIn()
  const { canEdit, everything, knowledge, person, texts, to } = usePerson()
  const { tasks } = useTasks()
  const values = useValues()
  const writing = useWriting()
  const [query, setQuery] = useState('')
  // Averages from home have their own views.
  const lines = useMemo(() => series(everything.results.filter((one) => !one.average)), [everything])
  const known = [...lines].filter(([id]) => knowledge.markers.has(id))
  const others = [...lines].filter(([id]) => !knowledge.markers.has(id))
  const last = useExplanations()

  const line = props.marker ? lines.get(props.marker) : undefined
  const open = line !== undefined
  // On a phone nothing is open at first, so nothing may look chosen.
  const shows = useWide() || open
  const first = known.find(([, one]) => isOff(one.at(-1)!.status)) ?? known[0] ?? others[0]
  const [marker, shown] = line ? [props.marker!, line] : (first ?? ['', []])

  // The buttons below write the texts for blood pressure and blood glucose as well.
  const ids = [...series(everything.results).keys()].filter((id) => knowledge.markers.has(id))
  const saved = new Map(last.map((one) => [one.key, one]))
  const noExplanation = ids.filter((id) => !saved.has(id))
  const oldExplanation = ids.filter((id) => saved.get(id)?.outdated)
  const needed = me.is_admin ? [...noExplanation, ...oldExplanation] : noExplanation
  const own = texts.texts.filter((one) => one.kind === 'interpretation')
  const missing = texts.missing.filter((one) => one.kind === 'interpretation')
  const batch = tasks.find((one) => isActive(one) && one.kind === 'texts' && [null, person.id].includes(one.person_id) && (one.total ?? 0) > 1)
  const word = query.trim().toLowerCase()
  const groups = knowledge.catalog.areas.map(({ id: area }) => ({
    area,
    items: [...known, ...others]
      .filter(([, one]) => one.at(-1)!.area === area)
      .map(([id, one]) => ({ id, last: one.at(-1)!, name: values.name(one[0]!) }))
      .filter(({ id, name }) =>
        [name, ...(knowledge.markers.get(id)?.spellings ?? [])].join(' ').toLowerCase().includes(word))
      .sort((a, b) => a.name.localeCompare(b.name, language)),
  })).filter((group) => group.items.length)

  // Old links to an average.
  const page = props.marker && !line ? homePage(props.marker) : null
  if (page) return <Navigate replace to={to(page)} />
  if (!first) return <p className="mt-6">{t.results.empty}</p>
  const hide = open ? 'max-lg:hidden' : ''
  return (
    <>
      <div className="mt-6 flex flex-wrap items-start gap-x-12 gap-y-7 max-lg:mt-4">
        <div data-list className={`min-w-0 flex-[1_1_280px] min-[110rem]:basis-[360px] lg:sticky lg:top-4 ${hide}`}>
          <input type="search" aria-label={t.results.search} placeholder={t.results.search} value={query} onChange={(event) => setQuery(event.target.value)} className="field" />
          <div tabIndex={0} role="region" aria-label={t.trends.markers} className="mt-3 -ml-2 overflow-y-auto pl-2 outline-offset-2 focus-visible:outline-2 focus-visible:outline-accent lg:max-h-[calc(100dvh-6rem)]">
            {groups.map((group) => (
              <section key={group.area} className="mb-3.5">
                <h2 className="border-b border-line px-3 pb-1.5 text-[13px] font-medium text-quiet">
                  {t.areas[group.area as AreaId] ?? knowledge.area(group.area)}
                </h2>
                {group.items.map((one) => (
                  <Link
                    key={one.id}
                    to={to(markerPage(one.id))}
                    state={SCROLL.beside}
                    aria-current={shows && one.id === marker ? 'true' : undefined}
                    className={`flex min-h-11 items-center gap-2.5 border-b border-line px-3 py-1 hover:bg-surface ${shows && one.id === marker ? 'chosen-row font-semibold' : ''}`}
                  >
                    {/* A long status goes below the name instead of squeezing it. */}
                    <span className="flex min-w-0 flex-1 flex-wrap items-center gap-x-2.5">
                      <span className="min-w-0 flex-[1_1_104px] break-words">{one.name}</span>
                      <span className="text-[13px] font-normal text-quiet">{one.last.status === 'unknown' ? t.values.status.unknown : values.status(one.last)}</span>
                    </span>
                    <Dot one={one.last} />
                  </Link>
                ))}
              </section>
            ))}
            {!groups.length && <p>{t.results.noMatch}</p>}
          </div>
        </div>
        <section aria-label={t.trends.selected} data-entry className={`min-w-0 flex-[999_1_min(560px,100%)] ${open ? '' : 'max-lg:hidden'}`}>
          <LinkButton to={to('trends')} state={SCROLL.back} className="lg:hidden">{t.trends.back}</LinkButton>
          <MarkerDetail key={marker} marker={marker} line={shown} />
        </section>
      </div>
      <div className={`mt-9 flex flex-wrap gap-3 ${hide}`}>
        <Batch
          title={t.trends.explanations}
          state={t.trends.explained(ids.length - noExplanation.length, ids.length, oldExplanation.length)}
          needed={needed.map((key) => ({ kind: 'explanation', key, outdated: saved.has(key) }))}
          all={me.is_admin && noExplanation.length < ids.length}
          locked={!writing.model || Boolean(batch)}
          busy={writing.busy}
          onStart={(all) => writing.explain(all ? ids : needed, all)}
        />
        <Batch
          title={t.trends.interpretations(person.name)}
          state={t.trends.interpreted(own.length, ids.length, own.filter((one) => one.outdated).length)}
          needed={canEdit ? missing.map((one) => ({ ...one, outdated: own.some((old) => old.key === one.key) })) : []}
          all={canEdit && own.length > 0}
          locked={!writing.canWrite || Boolean(batch)}
          busy={writing.busy}
          onStart={(all) => writing.write(['interpretation'], undefined, all)}
        />
        {batch && <BatchState batch={batch} className="flex-[1_1_100%]" />}
        {!writing.model && <p className="flex-[1_1_100%] text-[13px] text-quiet">{t.texts.noModel}</p>}
        <Message text={writing.error} />
      </div>
    </>
  )
}

function Batch(props: {
  title: string
  state: string
  needed: ComponentProps<typeof NeededTexts>['needed']
  all: boolean
  locked: boolean
  busy: boolean
  onStart: (all: boolean) => void
}) {
  const { t } = useWords()
  return (
    <section className="min-w-0 flex-[1_1_320px] rounded-lg border border-line px-4 py-3.5">
      <h2 className="font-semibold">{props.title}</h2>
      <p className="text-[13px] text-quiet">{props.state}</p>
      <div className="mt-1.5 flex flex-wrap items-center gap-x-4">
        {props.needed.length > 0 && (
          <Button disabled={props.locked || props.busy} onClick={() => props.onStart(false)}>{t.trends.writeNeeded(props.needed.length)}</Button>
        )}
        {props.all && (
          <Button look="link" disabled={props.locked || props.busy} onClick={() => props.onStart(true)}>{t.trends.writeAll}</Button>
        )}
      </div>
      {props.needed.length > 0 && <NeededTexts needed={props.needed} />}
    </section>
  )
}

function MarkerDetail(props: { marker: string; line: Result[] }) {
  const { t, number } = useWords()
  const { knowledge, to } = usePerson()
  const values = useValues()
  const [time, setTime] = useState<'all' | 'two'>('all')
  const { marker, line } = props
  const known = knowledge.markers.get(marker)
  const since = new Date()
  since.setFullYear(since.getFullYear() - 2)
  const recent = line.filter((one) => one.date >= since.toISOString().slice(0, 10))
  const shown = time === 'two' && recent.length ? recent : line
  const medication = useMedicationDuring(shown[0]!.date, drawnDays(byUnit(shown)))
  const estimate = (one: Result) => one.estimate && `≈ ${number(Number(one.estimate.average.toPrecision(3)))} ${one.estimate.unit}`
  const estimated = shown.some((one) => one.estimate)
  return (
    <div className="@container">
    {/* On a wide screen the texts stand beside the chart. */}
    <div className="grid items-start gap-x-10 @min-[70rem]:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <div className="min-w-0">
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-2.5">
        <p className="text-quiet">{known && (t.areas[known.area as AreaId] ?? knowledge.area(known.area))}</p>
        {known && <UnitChoice marker={marker} />}
      </div>
      {recent.length < line.length && recent.length > 1 && (
        <div className="mt-2.5"><Choices label={t.trends.time} value={time} onPick={setTime} options={[['two', t.trends.two], ['all', t.trends.all]]} /></div>
      )}
      <Courses line={shown} height={230} changes={medication.changes} />
      <details className="mt-2" open={!canDraw(shown)}>
        <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{t.trends.table(shown.length)}</summary>
        <table className="w-full text-left">
          <thead className="text-[13px] text-quiet">
            <tr className="border-b border-edge">
              {[t.values.date, t.values.value, ...(estimated ? [t.glucose.hba1c.column] : []), t.values.range, t.trends.status].map((one) => (
                <th key={one} scope="col" className={`py-1.5 pr-3 font-medium ${one === t.glucose.hba1c.column ? 'max-sm:hidden' : ''}`}>{one}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {[...shown].reverse().map((one) => (
              <tr key={one.id} className="border-b border-line align-top">
                <td className="py-2 pr-3">{values.when(one)}</td>
                <td className="py-2 pr-3 tabular-nums">{values.withUnit(one)}{one.original && <span className="block text-[13px] text-quiet">{t.units.was(values.printed(one)!)}</span>}{one.estimate && <span className="block text-[13px] text-quiet sm:hidden">{t.glucose.hba1c.column}: {estimate(one)}</span>}{one.note && <span className="block max-w-[40ch] text-[13px] break-words text-quiet">{one.note}</span>}</td>
                {/* On a phone there is no room for a fifth column. */}
                {estimated && <td className="py-2 pr-3 tabular-nums max-sm:hidden">{estimate(one) ?? '–'}</td>}
                <td className="py-2 pr-3">{values.range(one.range)}</td>
                <td className="py-2"><span className="inline-flex items-center gap-1.5"><Dot one={one} />{values.status(one)}</span></td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
      {medication.list}
      <LinkButton to={to(`results?value=${line.at(-1)!.id}`)}>{t.trends.correct}</LinkButton>
      {marker === 'hba1c' && <GlucoseOfHba1c line={line} />}
      </div>
      {known && <div className="min-w-0"><MarkerTexts markers={[marker]} /></div>}
    </div>
    </div>
  )
}

function GlucoseOfHba1c(props: { line: Result[] }) {
  const { data } = useGlucose()
  if (!data) return null
  const { line } = props
  // The comparison is about one certain result. Without readings from home it is the newest one.
  const result = (data.hba1c && line.find((one) => one.id === data.hba1c!.result_id)) ?? line.at(-1)!
  return <Hba1cAndGlucose from="hba1c" result={result} found={data.hba1c} />
}
