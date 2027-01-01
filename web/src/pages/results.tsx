import { useEffect, useMemo, useRef, useState } from 'react'
import { Navigate, useParams, useSearchParams } from 'react-router'
import type { Result } from '../api'
import type { AreaId } from '../BodyMap'
import { usePerson } from '../data'
import { useWords } from '../i18n'
import { SCROLL } from '../scroll'
import { Button, LinkButton, Notice, PageTitle, SubTabs } from '../ui'
import { AiMark, isOff, markerPage, rowKey, series, statusSign, useValues } from '../values'
import { AiList } from './ai-list'
import { AiToReview } from './ai-notice'
import { DataCheck, useCheck } from './check'
import { Findings } from './findings'
import { GlucosePage } from './glucose'
import { MedicationPage } from './medication'
import { PressurePage } from './pressure'
import { Compared, useRecheck } from './recheck'
import { AddResult, CorrectResult } from './result-form'
import { WeightPage } from './weight'

const VIEWS = ['', 'pressure', 'glucose', 'weight', 'medication', 'findings', 'check'] as const

export function Results() {
  const { t } = useWords()
  const { to, reports } = usePerson()
  const { '*': rest = '' } = useParams()
  const [view = '', id] = rest.split('/')
  const [search] = useSearchParams()
  const check = useCheck()
  const compared = useRecheck()
  const review = reports.filter((one) => one.state === 'review').length
  // Only these two show what comes from reports.
  const fromReports = view === '' || view === 'findings'
  const open = Boolean(id || search.get('value') || search.get('add'))
  // Trends used to be a part of this page.
  if (view === 'trends') return <Navigate replace to={to(id ? markerPage(rest.slice('trends/'.length)) : 'trends')} />
  if (view === 'ai') return <AiList />
  if (view === 'compared') return <Compared />
  return (
    <>
      {/* On narrow screens the opened entry takes the place of the title. */}
      {open && <h1 className="sr-only lg:hidden">{t.results.title}</h1>}
      <div className={open ? 'max-lg:hidden' : ''}>
        <PageTitle>{t.results.title}</PageTitle>
        <SubTabs
          label={t.results.views}
          tabs={VIEWS.map((one) => ({
            to: to(one ? `results/${one}` : 'results'),
            name: t.results.tabs[one || 'all'],
            open: view === one,
            count: one === 'check' ? check.open.length + (compared.data?.items.length ?? 0) : 0,
          }))}
        />
        {fromReports && review > 0 && (
          <Notice className="mt-4 flex flex-wrap items-center justify-between gap-x-6">
            <p>{t.results.review(review)}</p>
            <LinkButton to={to('reports')}>{t.results.toReview}</LinkButton>
          </Notice>
        )}
        {fromReports && <AiToReview className="mt-4" />}
      </div>
      {view === 'pressure' ? <PressurePage />
        : view === 'glucose' ? <GlucosePage />
        : view === 'weight' ? <WeightPage />
        : view === 'medication' ? <MedicationPage id={id} />
        : view === 'findings' ? <Findings id={id} />
        : view === 'check' ? <DataCheck check={check} compared={compared} />
        : <AllValues asked={new Set(check.open.flatMap((one) => one.results.slice(0, 1)))} />}
    </>
  )
}

type Filter = 'all' | 'off' | 'unknown' | 'corrected' | 'ai'

function AllValues(props: { asked: Set<string> }) {
  const { t, day, language } = useWords()
  const { everything, knowledge, canEdit, base } = usePerson()
  const values = useValues()
  const [search, setSearch] = useSearchParams()
  const [query, setQuery] = useState('')
  const [area, setArea] = useState('')
  const [filter, setFilter] = useState<Filter>('all')
  const scroll = useRef<HTMLDivElement>(null)
  // Averages are no printed values. They have their own view.
  const results = useMemo(() => everything.results.filter((one) => !one.average), [everything])

  // One column for every day, or for every sample if there were several on a day.
  const samples = useMemo(() => {
    const days = new Map<string, Set<string>>()
    for (const one of results) days.set(one.date, (days.get(one.date) ?? new Set()).add(one.time ?? ''))
    const several = (one: Result) => [...days.get(one.date)!].filter(Boolean).length > 1
    const place = (one: Result) => (several(one) ? `${one.date} ${one.time ?? ''}` : one.date)
    return { place, all: [...new Set(results.map(place))].sort() }
  }, [results])
  useEffect(() => {
    // The newest values are on the right.
    if (scroll.current) scroll.current.scrollLeft = scroll.current.scrollWidth
  }, [samples.all.length])
  const lines = useMemo(() => series(results), [results])
  const rows = useMemo(() => {
    const found = new Map<string, Result[]>()
    for (const one of results) found.set(rowKey(one), [...(found.get(rowKey(one)) ?? []), one])
    const place = new Map(knowledge.catalog.areas.map((one, index) => [one.id, index]))
    return [...found].map(([key, all]) => {
      const marker = knowledge.markers.get(key)
      const newest = lines.get(key)?.at(-1)
      return {
        key, all, newest, area: all[0]!.area, name: values.name(all[0]!),
        words: [values.name(all[0]!), ...(marker?.spellings ?? []), ...all.map((one) => one.name)]
          .join(' ').toLowerCase(),
        order: place.get(all[0]!.area) ?? 99,
      }
    }).sort((a, b) => a.order - b.order || a.name.localeCompare(b.name, language))
  }, [results, knowledge, lines, language])

  const fits: Record<Filter, (row: (typeof rows)[number]) => boolean> = {
    all: () => true,
    off: (row) => row.newest !== undefined && isOff(row.newest.status) && !row.newest.harmless,
    unknown: (row) => row.newest?.status === 'unknown',
    corrected: (row) => row.all.some((one) => one.corrected || !one.used),
    ai: (row) => row.all.some((one) => one.ai),
  }
  const inArea = rows.filter(
    (row) => (!area || row.area === area) && row.words.includes(query.trim().toLowerCase()),
  )
  const shown = inArea.filter(fits[filter])
  // A copy that was left out only repeats the value beside it. The filter still shows it.
  const isCopy = (one: Result, row: (typeof rows)[number]) =>
    !one.used && filter !== 'corrected' && row.all.some((other) =>
      other.used && samples.place(other) === samples.place(one) && other.unit === one.unit && values.value(other) === values.value(one))
  const chosen = results.find((one) => one.id === search.get('value'))
  const adding = canEdit && search.get('add') !== null
  const open = Boolean(chosen) || adding
  const last = useRef<string | null>(null)
  const close = () => {
    last.current = chosen?.id ?? null
    setSearch({}, { replace: true, state: SCROLL.back })
  }
  useEffect(() => {
    // The keyboard goes on where it was.
    if (!open && last.current) document.getElementById(`value-${last.current}`)?.focus({ preventScroll: true })
    last.current = null
  }, [open])
  const pick = (id: string) => {
    if (id === chosen?.id) return close()
    setSearch({ value: id }, { replace: open, state: SCROLL.beside })
  }
  const areas = [...new Set(rows.map((row) => row.area))]

  return (
    <div
      className="mt-5 flex flex-wrap items-start gap-x-9 gap-y-7"
      onKeyDown={(event) => {
        // In a field Escape belongs to the field, so that nothing typed is lost.
        if (event.key === 'Escape' && open && !(event.target as HTMLElement).matches('input, select, textarea')) close()
      }}
    >
      {/* As wide as its columns need. With only a few, the values would be far from their names. */}
      <div data-list style={{ maxWidth: `max(1232px, ${320 + samples.all.length * 150}px)` }} className={`min-w-0 flex-[999_1_min(620px,100%)] ${open ? 'max-lg:hidden' : ''}`}>
        <div className="flex flex-wrap items-center gap-2.5">
          <input
            type="search"
            aria-label={t.results.search}
            placeholder={t.results.search}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            className="field flex-[1_1_200px]"
          />
          <select
            aria-label={t.values.area}
            value={area}
            onChange={(event) => setArea(event.target.value)}
            className="field flex-[1_1_190px] sm:max-w-[240px]"
          >
            <option value="">{t.results.allAreas}</option>
            {areas.map((one) => (
              <option key={one} value={one}>{t.areas[one as AreaId] ?? knowledge.area(one)}</option>
            ))}
          </select>
          {results.length > 0 && (
            <a
              href={`/api${base}/results.xlsx?language=${language}`}
              download
              className="inline-flex min-h-11 items-center rounded-md border border-edge px-3.5"
            >
              {t.results.excel}
            </a>
          )}
          {canEdit && !adding && (
            <Button onClick={() => setSearch({ add: '1' }, { replace: open, state: SCROLL.beside })}>{t.results.add}</Button>
          )}
        </div>
        <div role="group" aria-label={t.results.show} className="mt-2.5 flex flex-wrap gap-2">
          {(['all', 'off', 'unknown', 'corrected', 'ai'] as const).filter((one) => one !== 'ai' || filter === one || rows.some(fits.ai)).map((one) => (
            <button
              key={one}
              type="button"
              aria-pressed={filter === one}
              onClick={() => setFilter(one)}
              className={`min-h-11 rounded-full border px-3.5 ${filter === one ? 'border-text bg-surface font-semibold' : 'border-line'}`}
            >
              {t.results.filters[one]}{' '}
              <span className="font-normal text-quiet">{inArea.filter(fits[one]).length}</span>
            </button>
          ))}
        </div>
        {shown.length === 0 ? (
          <p className="my-6">{results.length ? t.results.noMatch : t.results.empty}</p>
        ) : (
          <div
            ref={scroll}
            tabIndex={0}
            role="region"
            aria-label={t.results.table}
            className="relative mt-3.5 overflow-auto lg:max-h-[calc(100dvh-2rem)] outline-offset-2 focus-visible:outline-2 focus-visible:outline-accent"
          >
            <table className="w-full border-separate border-spacing-0">
              <thead>
                <tr>
                  <th scope="col" className="sticky top-0 left-0 z-2 min-w-[150px] border-b border-edge bg-bg py-2 pr-2.5 text-left text-[13px] font-medium text-quiet sm:min-w-[220px]">
                    {t.results.markerAndRange}
                  </th>
                  {samples.all.map((one) => (
                    <th key={one} scope="col" className="sticky top-0 z-1 border-b border-edge bg-bg px-2.5 py-2 text-right text-[13px] font-medium whitespace-nowrap text-quiet">
                      {day(one.slice(0, 10))}
                      {one.length > 11 && <span className="block">{one.slice(11)}</span>}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {shown.map((row) => (
                  <tr key={row.key}>
                    <th scope="row" className="sticky left-0 z-1 max-w-[42vw] border-b border-line bg-bg py-1.5 pr-2.5 text-left font-medium break-words">
                      {row.name}
                      <span className="block text-[13px] font-normal text-quiet">
                        {[values.range(row.newest?.range ?? null), row.newest?.range && row.newest.unit].filter(Boolean).join(' ')}
                      </span>
                    </th>
                    {samples.all.map((one) => (
                      <td key={one} className="border-b border-line p-0 text-right">
                        {row.all.filter((result) => samples.place(result) === one && !isCopy(result, row)).map((result) => {
                          const asked = props.asked.has(result.id)
                          const sign = result.used ? statusSign(result.status) : ''
                          const marks = [
                            !result.used && t.results.notUsed, asked && t.results.asked,
                            result.corrected && t.results.corrected, result.ai && t.review.ai.mark,
                          ].filter(Boolean)
                          return (
                            <button
                              key={result.id}
                              id={`value-${result.id}`}
                              type="button"
                              onClick={() => pick(result.id)}
                              aria-pressed={result === chosen}
                              aria-label={`${row.name}, ${values.when(result)}: ${values.withUnit(result)}, ${[values.status(result), ...marks].join(', ')}`}
                              className={`min-h-12 w-full rounded px-2.5 text-right whitespace-nowrap tabular-nums hover:bg-surface ${result === chosen ? 'bg-surface shadow-[inset_0_0_0_2px_var(--ac)]' : ''}`}
                            >
                              <span className="font-semibold" style={{ color: result.clarified ? 'var(--f2)' : result.notable ? 'var(--bad)' : 'var(--watch)' }}>{sign}</span>
                              {asked && <span className="font-semibold text-quiet"> ?</span>}
                              {result.ai && <> <AiMark silent /></>}
                              {result.corrected && <span className="text-quiet"> ✎</span>}{' '}
                              <span className={result.used ? '' : 'text-quiet line-through'}>{values.value(result)}</span>
                              {result.original ? (
                                <span className="block text-[12px] text-quiet">{t.units.was(values.printed(result)!)}</span>
                              ) : row.newest && result.unit !== row.newest.unit && (
                                <span className="block text-[12px] text-quiet">{result.unit}</span>
                              )}
                            </button>
                          )
                        })}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {results.length > 0 && <p className="mt-3.5 text-[13px] text-quiet">{t.results.legend} {rows.some(fits.ai) && t.review.ai.legend}</p>}
      </div>
      {open && (
        <section aria-label={t.results.selected} data-entry className="min-w-0 flex-[1_1_340px] lg:max-w-[560px]">
          <Button look="link" className="lg:hidden" onClick={close}>{t.results.back}</Button>
          <div className="flex justify-end max-lg:hidden">
            <Button onClick={close}>{t.common.close}<span aria-hidden="true" className="ml-2">✕</span></Button>
          </div>
          {adding ? <AddResult key="new" /> : <CorrectResult key={chosen!.id} result={chosen!} onClose={close} />}
        </section>
      )}
    </div>
  )
}
