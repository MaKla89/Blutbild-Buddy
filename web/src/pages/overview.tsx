import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router'
import { type Area, type AreaState, type Report, type Result } from '../api'
import { type AreaId, BodyMap } from '../BodyMap'
import { canDraw, Spark, TrendChart } from '../chart'
import { usePerson } from '../data'
import { useWords } from '../i18n'
import { Folded, ModelText } from '../texts'
import { Button, LinkButton, PageTitle } from '../ui'
import { AiMark, byUnit, chartUnit, Dot, isOff, series, StateIcon, trendPage, useValues } from '../values'
import { FindingCard } from './finding-card'
import { WriteTexts } from './write-texts'

const GROUPS: [name: 'attention' | 'fine' | 'unclear' | 'nothing', states: AreaState[]][] = [
  ['attention', ['notable', 'finding', 'watch']],
  ['fine', ['fine', 'clarified', 'partial']],
  ['unclear', ['outdated', 'nothing_open', 'not_judged']],
  ['nothing', ['no_data']],
]
const STATES: AreaState[] = [
  'notable', 'finding', 'watch', 'fine', 'clarified', 'partial', 'nothing_open', 'outdated', 'not_judged', 'no_data',
]

export function Overview() {
  const { t } = useWords()
  const { person, everything, reports, canEdit, refresh, to } = usePerson()
  useEffect(refresh, [refresh])
  const { results, findings, readings, glucose_readings: glucose, weight_readings: weight } = everything
  if (results.length || findings.length || readings || glucose || weight) return <Filled />
  const waiting = reports.length > 0
  return (
    <div className="flex flex-wrap items-start gap-x-14 gap-y-8">
      <div className="min-w-0 flex-[1_1_420px]">
        <PageTitle>{t.overview.emptyTitle(person.name)}</PageTitle>
        <p className="mt-2.5 max-w-[62ch] text-quiet">
          {waiting ? t.overview.emptyWaiting : canEdit ? t.overview.empty : t.overview.emptyView}
        </p>
        <div className="mt-4 flex flex-wrap gap-x-6">
          <LinkButton to={to('reports')}>{waiting ? t.overview.toReports : t.overview.firstReport}</LinkButton>
          {canEdit && (
            <LinkButton to={to('results?add=1')}>{t.results.add}</LinkButton>
          )}
          {canEdit && (
            <LinkButton to={to('results/pressure')}>{t.pressure.import}</LinkButton>
          )}
        </div>
      </div>
      <div className="min-w-0 flex-[1_1_320px]">
        <BodyMap areas={new Map()} active={null} />
      </div>
    </div>
  )
}

function Filled() {
  const { t, date, dateTime } = useWords()
  const { everything, knowledge, reports, text, to, updating } = usePerson()
  const [search, setSearch] = useSearchParams()
  const [pointed, setPointed] = useState<string | null>(null)
  const [legend, setLegend] = useState(false)
  const areas = useMemo(() => new Map(everything.areas.map((one) => [one.id, one])), [everything])
  // "Other" is only worth a line if something is in it.
  const listed = everything.areas.filter((one) => one.id !== 'other' || one.newest || everything.results.some((result) => result.used && result.area === 'other'))
  const sorted = GROUPS.map(([name, states]) => ({
    name,
    items: states.flatMap((state) => listed.filter((one) => one.status === state)),
  }))
  const chosen = search.get('area')
  const open = chosen !== null && areas.has(chosen)
  const selected = areas.get(chosen ?? '') ?? sorted.flatMap((one) => one.items)[0]!
  const active = pointed ?? selected.id
  const pick = (id: string) => {
    setSearch({ area: id }, { replace: open, preventScrollReset: true })
    if (!matchMedia('(min-width: 72rem)').matches) scrollTo(0, 0)
  }

  const count = (...states: AreaState[]) => listed.filter((one) => states.includes(one.status)).length
  const printed = everything.results.filter((one) => !one.average)
  const newest = everything.results.reduce((day, one) => (one.date > day ? one.date : day), '')
  const act = everything.risks.filter((one) => one.urgency === 'act').length
  const review = reports.filter((one) => one.state === 'review' && (one.open > 0 || one.live)).length
  const finished = reports.filter((one) => one.state === 'review' && one.open === 0 && !one.live)
  const last = reports.reduce<Report | null>(
    (found, one) => (one.imported_at && one.imported_at > (found?.imported_at ?? '') ? one : found), null)
  const fromHome = reports.filter((one) => one.state === 'home' && !one.task).length
  const reading = reports.filter((one) => one.task).length
  const overall = text('overall', '')

  const phone = open ? 'max-[72rem]:hidden' : ''
  return (
    <>
      {/* On narrow screens the opened entry takes the place of the title. */}
      {open && <h1 className="sr-only min-[72rem]:hidden">{t.nav.overview}</h1>}
      <div className={`flex flex-wrap items-start gap-x-10 gap-y-4 ${phone}`}>
        <div className="min-w-0 flex-[1_1_min(420px,100%)]">
          <PageTitle>
            {t.overview.headline(count('notable'), count('watch', 'finding'), count('fine', 'clarified', 'partial'))}
          </PageTitle>
          <p className="mt-2.5 text-quiet text-balance">
            {newest && t.overview.latest(date(newest))} {t.overview.notHealth}
          </p>
          <p role="status" className="mt-1 text-[13px] text-quiet">
            {updating ? t.overview.updating
              : `${[printed.length ? t.overview.included(printed.filter((one) => one.used).length, printed.length) : '', everything.readings ? t.pressure.included(everything.readings) : '', everything.glucose_readings ? t.glucose.included(everything.glucose_readings) : '', everything.weight_readings ? t.weight.included(everything.weight_readings) : ''].filter(Boolean).join(' ')} ${last?.imported_at ? t.overview.lastImport(dateTime(last.imported_at), last.results) : ''}`}
          </p>
          <div className="flex flex-wrap gap-x-6">
            {finished.length > 0 && (
              <LinkButton to={to(finished.length === 1 ? `reports/${finished[0]!.id}` : 'reports')}>
                {t.overview.notImported(finished.length)}
              </LinkButton>
            )}
            <LinkButton to={to('risks')}>{t.overview.risks(everything.risks.length, act)}</LinkButton>
            <LinkButton to={to('risks/holistic')}>{t.holistic.teaser(text('holistic', '')?.content.connections?.length)}</LinkButton>
            <LinkButton to={to('doctor')}>{t.doctor.make}</LinkButton>
            {review > 0 && (
              <LinkButton to={to('reports')}>{t.overview.review(review)}</LinkButton>
            )}
            {fromHome > 0 && <LinkButton to={to('reports')}>{t.overview.fromHome(fromHome)}</LinkButton>}
            {reading > 0 && (
              <LinkButton to={to('reports')}>{t.overview.reading(reading)}</LinkButton>
            )}
          </div>
        </div>
        <section aria-label={t.overview.summary} className="min-w-0 flex-[1_1_min(560px,100%)]">
          {overall ? (
            <Folded>
              <ModelText kind="overall" textKey="" name={t.overview.summary} saved={overall} large />
            </Folded>
          ) : (
            <>
              <h2 className="font-semibold">{t.overview.summary}</h2>
              <ModelText kind="overall" textKey="" name={t.overview.summary} saved={undefined} />
            </>
          )}
          <WriteTexts kinds={['area', 'overall']} label={t.texts.writeOverview} />
        </section>
      </div>

      <hr className={`mt-6 border-edge ${phone}`} />
      <div className="mt-7 flex flex-wrap items-start gap-x-10 gap-y-8 max-[72rem]:mt-5">
        <div className={`flex min-w-0 flex-[1_1_min(620px,100%)] flex-wrap items-start gap-6 ${phone}`}>
          <div className="min-w-0 flex-[1_1_250px] md:max-w-[400px]">
            {sorted.map(
              (group) =>
                group.items.length > 0 && (
                  <section key={group.name} aria-label={t.overview.groups[group.name]} className="mb-3.5">
                    <h2 className="border-b border-line px-3 pb-1.5 text-[13px] font-medium text-quiet">
                      {t.overview.groups[group.name]}
                    </h2>
                    {group.items.map((one) => (
                      <button
                        key={one.id}
                        type="button"
                        aria-pressed={one.id === selected.id}
                        onClick={() => pick(one.id)}
                        onMouseEnter={() => setPointed(one.id)}
                        onMouseLeave={() => setPointed(null)}
                        className={`flex min-h-11 w-full items-center gap-3 border-b border-line px-3 py-1.5 text-left hover:bg-surface ${one.id === active ? 'bg-surface' : ''} ${one.id === selected.id ? 'font-semibold' : ''}`}
                      >
                        <StateIcon state={one.status} />
                        <span className="min-w-0 flex-1">
                          {t.areas[one.id as AreaId] ?? knowledge.area(one.id)}
                          {one.reason === 'core_missing' && (
                            <span className="block text-[13px] font-normal text-quiet">
                              {t.overview.missing(one.markers.map((id) => knowledge.marker(id)).join(', '))}
                            </span>
                          )}
                        </span>
                        <span className="text-right text-[13px] font-normal text-quiet">
                          {t.areaStates[one.status]}
                        </span>
                      </button>
                    ))}
                  </section>
                ),
            )}
            <button
              type="button"
              aria-expanded={legend}
              onClick={() => setLegend(!legend)}
              className="min-h-11 px-3 text-[13px] text-quiet underline underline-offset-3"
            >
              {t.overview.legend}
            </button>
          </div>
          <div className="min-w-0 flex-[1_1_360px] max-md:order-first">
            <BodyMap areas={areas} active={active} onPick={pick} onPoint={setPointed} />
          </div>
          {legend && (
            <ul className="grid flex-[1_1_100%] grid-cols-[repeat(auto-fit,minmax(200px,1fr))] gap-x-6 gap-y-3 border-t border-line pt-4 text-[13px]">
              {STATES.map((state) => (
                <li key={state} className="flex gap-2.5">
                  <StateIcon state={state} size={18} />
                  <span>
                    <strong className="font-semibold">{t.areaStates[state]}</strong>
                    <span className="block text-quiet">{t.overview.means[state]}</span>
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
        <section
          aria-label={t.overview.selected}
          className={`min-w-0 flex-[1_1_min(420px,100%)] ${open ? '' : 'max-[72rem]:hidden'}`}
        >
          <Button
            look="link"
            className="mb-1 min-[72rem]:hidden"
            onClick={() => setSearch({}, { replace: true })}
          >
            {t.overview.back}
          </Button>
          <AreaDetail key={selected.id} area={selected} />
        </section>
      </div>
    </>
  )
}

/** What stands out first, what is not judged last. */
const weight = (one: Result) =>
  one.status === 'unknown' ? 2 : isOff(one.status) && !one.harmless && !one.clarified ? 0 : 1

function AreaDetail(props: { area: Area }) {
  const { t, date, list } = useWords()
  const { everything, knowledge, text, to, canEdit } = usePerson()
  const values = useValues()
  const { area } = props
  const home = area.markers.some((id) => knowledge.markers.get(id)?.material === 'body')
  const name = t.areas[area.id as AreaId] ?? knowledge.area(area.id)
  const lines = useMemo(() => {
    const order = area.reason === 'core_missing' ? [] : area.markers
    return [...series(everything.results)]
      .filter(([, one]) => one.at(-1)!.area === area.id)
      .sort(([a, one], [b, other]) => {
        const place = (id: string) => (order.includes(id) ? order.indexOf(id) : 99)
        return (
          place(a) - place(b) ||
          weight(one.at(-1)!) - weight(other.at(-1)!) ||
          values.name(one[0]!).localeCompare(values.name(other[0]!))
        )
      })
  }, [everything, area, knowledge])
  const [picked, setPicked] = useState<string | null>(null)
  const [all, setAll] = useState(false)
  const [marker, line] = lines.find(([id]) => id === picked) ?? lines[0] ?? ['', []]
  const now = line.at(-1)
  const findings = everything.findings.filter((one) => one.area === area.id)
  const shown = all ? lines : lines.slice(0, 8)
  const newest = lines.map(([, one]) => one.at(-1)!)
  const fine = newest.filter((one) => ['within', 'expected'].includes(one.status)).length
  const judged = newest.filter((one) => one.status !== 'unknown').length
  // The app has no rules for names that it does not know. But nobody should overlook them.
  const strange = newest.filter((one) => !one.marker_id && isOff(one.status))
  return (
    <>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h2 className="text-2xl leading-tight font-semibold tracking-tight">{name}</h2>
        <span className="inline-flex items-center gap-1.5 font-medium">
          <StateIcon state={area.status} size={18} />
          {t.areaStates[area.status]}
        </span>
      </div>
      <p className="mt-1.5 max-w-[60ch]">
        {area.status === 'partial' && `${t.overview.soFar} `}
        {area.status === 'not_judged' && area.reason === 'core_missing' && `${t.overview.noneJudged} `}
        {t.overview.reasons[area.reason](list(area.markers.map((id) => knowledge.marker(id))))}
      </p>
      {area.status !== 'clarified' && area.clarified.length > 0 && (
        <p className="mt-1.5 max-w-[60ch]">{t.overview.reasons.clarified(list(area.clarified.map((id) => knowledge.marker(id))))}</p>
      )}
      {strange.length > 0 && (
        <p className="mt-1.5 max-w-[60ch]">{t.overview.strange(list(strange.map(values.name)))}</p>
      )}
      {area.newest && (
        <p className="mt-0.5 text-[13px] text-quiet">
          {t.overview.basis(fine, judged, lines.length - judged, findings.length, date(area.newest))}
        </p>
      )}

      {area.id === 'heart' && (everything.readings > 0 || (home && canEdit)) && (
        <LinkButton to={to(everything.readings ? 'trends/pressure' : 'results/pressure')}>
          {everything.readings ? t.pressure.open : t.pressure.import}
        </LinkButton>
      )}

      {area.id === 'sugar' && everything.glucose_readings > 0 && (
        <LinkButton to={to('trends/glucose')}>{t.glucose.open}</LinkButton>
      )}

      {now && (
        <div className="mt-4 border-t border-line pt-4">
          <Courses key={marker} line={line} height={190} />
          <div className="mt-3.5 border-t border-line">
            {shown.map(([id, one]) => {
              const last = one.at(-1)!
              return (
                <button
                  key={id}
                  type="button"
                  aria-pressed={id === marker}
                  onClick={() => setPicked(id)}
                  className={`grid min-h-12 w-full grid-cols-[minmax(0,1fr)_fit-content(45%)_72px] items-center gap-3 border-b border-line px-2.5 py-1.5 text-left hover:bg-surface ${id === marker ? 'bg-surface' : ''}`}
                >
                  <span className="min-w-0">
                    <span className={`block break-words ${id === marker ? 'font-semibold' : ''}`}>
                      {values.name(last)}
                    </span>
                    <span className="flex items-center gap-1.5 text-[13px] text-quiet">
                      <Dot one={last} />
                      {values.status(last)}
                    </span>
                  </span>
                  <span className="text-right tabular-nums">
                    {last.ai && <AiMark />} {values.value(last)} <span className="text-[13px] text-quiet">{last.unit}</span>
                  </span>
                  <Spark line={one} />
                </button>
              )
            })}
          </div>
          <div className="flex flex-wrap gap-x-6">
            {lines.length > shown.length && (
              <Button look="link" onClick={() => setAll(true)}>
                {t.overview.allMarkers(lines.length)}
              </Button>
            )}
            <LinkButton to={to(trendPage(line.at(-1)!))}>
              {t.overview.openTrend}
            </LinkButton>
          </div>
        </div>
      )}

      {findings.length > 0 && (
        <section className="mt-5">
          <h3 className="border-b border-line pb-1.5 font-semibold">{t.findings.title}</h3>
          {findings.slice(0, 5).map((one) => (
            <FindingCard key={one.id} finding={one} />
          ))}
          <LinkButton to={to('results/findings')}>{t.overview.openFindings}</LinkButton>
        </section>
      )}

      {(lines.length > 0 || findings.length > 0) && (
        <section className="mt-4.5 rounded-lg bg-surface px-4.5 py-4">
          <h3 className="mb-1.5 font-semibold">{t.texts.summary}</h3>
          <ModelText kind="area" textKey={area.id} name={name} saved={text('area', area.id)} />
        </section>
      )}
    </>
  )
}

/** The newest value and the chart, for every unit that cannot be converted into another. */
export function Courses(props: { line: Result[]; height: number }) {
  const { t } = useWords()
  const values = useValues()
  const parts = byUnit(props.line)
  return (
    <>
      {parts.map((part, index) => (
        <div key={chartUnit(part.at(-1)!)} className={index ? 'mt-3 border-t border-line pt-4' : undefined}>
          <Current line={part} />
          {canDraw(part) && <TrendChart line={part} name={values.name(part[0]!)} height={props.height} />}
        </div>
      ))}
      {parts.length > 1 && <p className="mt-1.5 text-[13px] text-quiet">{t.chart.units}</p>}
    </>
  )
}

function Current(props: { line: Result[] }) {
  const { t } = useWords()
  const values = useValues()
  const now = props.line.at(-1)!
  return (
    <div className="flex flex-wrap items-end justify-between gap-x-4 gap-y-1">
      <div>
        <div className="font-medium">{values.name(now)}</div>
        <div className="flex items-baseline gap-2">
          <span
            className={`leading-tight font-medium tracking-[-0.04em] ${values.value(now).length > 8 ? 'text-[30px]' : 'text-[44px]'}`}
          >
            {values.value(now)}
          </span>
          <span className="text-quiet">{now.unit}</span>
          {now.ai && <AiMark />}
        </div>
      </div>
      <div className="pb-1.5 text-right text-[13px] text-quiet">
        <span className="inline-flex items-center gap-1.5">
          <Dot one={now} />
          {values.status(now)}
        </span>
        <br />
        {values.range(now.range)}
        <br />
        {now.average && <>{t.pressure.averageOf(now.average.days)}<br /></>}
        {values.when(now)}
      </div>
    </div>
  )
}

