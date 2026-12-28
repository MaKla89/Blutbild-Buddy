import { useEffect, useRef, useState } from 'react'
import {
  type ColumnRole, get, isActive, post, type Pressure, type PressureSummary, type Reading,
  type ReadingsPreview, remove,
} from '../api'
import { PressureChart } from '../chart'
import { useLoad, usePerson, useTasks, useUploads } from '../data'
import { reason, useWords } from '../i18n'
import { ModelText } from '../texts'
import {
  Button, FormDialog, Message, Row, Section, SelectField, useAction,
} from '../ui'
import { Dot, useValues } from '../values'
import { PersonalRangeForm } from './result-form'

const ROLES: ColumnRole[] = [
  '', 'date', 'time', 'systolic', 'diastolic', 'both', 'pulse', 'irregular', 'note',
]
const pair = (one: Pressure | null) => (one ? `${one.systolic}/${one.diastolic}` : '–')

export function PressurePage() {
  const { t, problem } = useWords()
  const { base, canEdit, everything, update } = usePerson()
  const { data, error, reload } = useLoad<PressureSummary>(`${base}/readings`)
  // Somebody else imported something, or the personal target is another one.
  const stamp = `${everything.readings} ${everything.ranges.map((one) => one.marker_id + one.printed).join()}`
  const seen = useRef(stamp)
  useEffect(() => {
    if (seen.current === stamp) return
    seen.current = stamp
    void reload()
  }, [stamp, reload])
  const changed = (work: () => Promise<unknown>) => update(async () => { await work(); await reload() })
  if (!data) return <p className="mt-6 text-quiet">{error ? problem(error) : t.common.loading}</p>
  return (
    <div className="mt-5">
      {data.count === 0 ? (
        <>
          <h2 className="text-[17px] font-semibold">{t.pressure.name}</h2>
          <p className="mt-1 max-w-[68ch] text-quiet">{canEdit ? t.pressure.empty : t.pressure.emptyView}</p>
        </>
      ) : (
        <Figures data={data} />
      )}
      {canEdit && <Import first={data.count === 0} onImport={changed} />}
      {data.count > 0 && (
        <>
          <Targets onSaved={reload} />
          <Files data={data} onRemove={changed} />
          <Readings key={data.files.map((one) => one.id).join()} count={data.count} onRemove={changed} />
        </>
      )}
    </div>
  )
}

function Figures(props: { data: PressureSummary }) {
  const { t, date } = useWords()
  const { everything, person, text } = usePerson()
  const values = useValues()
  const { data } = props
  const names = (Object.keys(data.charts) as (keyof PressureSummary['charts'])[])
  const [time, setTime] = useState(names.at(-1)!)
  const chart = data.charts[time] ?? data.charts[names.at(-1)!]!
  const [upper, lower] = [data.limits.systolic?.high ?? null, data.limits.diastolic?.high ?? null]
  const newest = (id: string) => everything.results.filter((one) => one.average && one.marker_id === id).at(-1)
  const main = data.periods.find((one) => one.name === 'month') ?? data.periods[0]!
  const judged = [newest('systolic'), newest('diastolic')].filter((one) => one !== undefined)
  const interpretations = (['systolic', 'diastolic', 'pulse'] as const).flatMap((id) => {
    const one = everything.results.filter(
      (result) => result.used && result.average && result.marker_id === id).at(-1)
    return one ? [{ id, name: values.name(one) }] : []
  })
  return (
    <>
      <div className="flex flex-wrap items-end gap-x-12 gap-y-4">
        <div>
          <h2 className="font-medium">{t.pressure.name}</h2>
          <p className="flex items-baseline gap-2">
            <span className="text-[44px] leading-tight font-medium tracking-[-0.04em]">{pair(main.average)}</span>
            <span className="text-quiet">mmHg</span>
          </p>
          <p className="text-[13px] text-quiet">{t.pressure.averageIn(t.pressure.periods[main.name](main.days))}</p>
        </div>
        {main.average.pulse !== null && (
          <div>
            <h2 className="font-medium">{t.pressure.pulse}</h2>
            <p className="flex items-baseline gap-2">
              <span className="text-[44px] leading-tight font-medium tracking-[-0.04em]">{main.average.pulse}</span>
              <span className="text-quiet">/min</span>
            </p>
            <p className="text-[13px] text-quiet">
              {newest('pulse') ? values.status(newest('pulse')!) : ' '}
            </p>
          </div>
        )}
        {judged.length > 0 && (
          <ul className="pb-0.5">
            {judged.map((one) => (
              <li key={one.id} className="flex items-center gap-1.5">
                <Dot one={one} />
                {values.name(one)}: {values.status(one)}
              </li>
            ))}
          </ul>
        )}
      </div>

      <Section title={t.pressure.overTime}>
        <div tabIndex={0} role="region" aria-label={t.pressure.overTime} className="relative overflow-x-auto outline-offset-2 focus-visible:outline-2 focus-visible:outline-accent">
          <table className="w-full min-w-[640px] text-left tabular-nums">
            <thead className="text-[13px] text-quiet">
              <tr className="border-b border-edge">
                {t.pressure.columns.map((one) => <th key={one} scope="col" className="py-1.5 pr-4 font-medium">{one}</th>)}
              </tr>
            </thead>
            <tbody>
              {data.periods.map((one) => (
                <tr key={one.name} className="border-b border-line align-top">
                  <th scope="row" className="py-2 pr-4 font-medium">
                    {t.pressure.periods[one.name](one.days)}
                    <span className="block text-[13px] font-normal text-quiet">{t.pressure.count(one.readings, one.days)}</span>
                  </th>
                  <td className="py-2 pr-4">
                    <span className="font-semibold">{pair(one.average)}</span>
                    {!one.enough && <span className="block text-[13px] text-quiet">{t.pressure.fewDays}</span>}
                    {one.before && <span className="block text-[13px] text-quiet">{t.pressure.before(pair(one.before))}</span>}
                  </td>
                  <td className="py-2 pr-4">{pair(one.morning)}</td>
                  <td className="py-2 pr-4">{pair(one.evening)}</td>
                  <td className="py-2 pr-4">{one.average.pulse ?? '–'}</td>
                  <td className="py-2">{upper === null && lower === null ? '–' : t.pressure.percent(one.high)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="mt-2.5 max-w-[80ch] text-[13px] text-quiet">
          {upper !== null && lower !== null ? t.pressure.limit(`${upper}/${lower}`, data.limits.systolic?.source === 'personal' || data.limits.diastolic?.source === 'personal') : t.pressure.noLimit}
          {data.blocks.all > 1 && upper !== null && ` ${t.pressure.long(data.blocks.high, data.blocks.all)}`}
          {data.irregular > 0 && ` ${t.pressure.irregular(data.irregular)}`}
        </p>
      </Section>

      <Section title={t.pressure.chart}>
        {names.length > 1 && (
          <div role="group" aria-label={t.trends.time} className="mb-3 flex flex-wrap gap-2">
            {names.map((one) => (
              <button
                key={one}
                type="button"
                aria-pressed={time === one}
                onClick={() => setTime(one)}
                className={`min-h-11 rounded-full border px-3.5 ${time === one ? 'border-text bg-surface font-semibold' : 'border-line'}`}
              >
                {t.pressure.periods[one](0)}
              </button>
            ))}
          </div>
        )}
        <PressureChart key={time} chart={chart} upper={upper} lower={lower} />
        <p className="mt-2 text-[13px] text-quiet">{t.pressure.steps[chart.step]}</p>
        <details className="mt-1">
          <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{t.trends.table(chart.points.length)}</summary>
          <table className="w-full text-left tabular-nums">
            <thead className="text-[13px] text-quiet">
              <tr className="border-b border-edge">
                {[t.pressure.from[chart.step], t.pressure.average, t.pressure.pulse, t.pressure.readings].map((one) => (
                  <th key={one} scope="col" className="py-1.5 pr-3 font-medium">{one}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {[...chart.points].reverse().map((one) => (
                <tr key={one.day} className="border-b border-line">
                  <td className="py-1.5 pr-3">{date(one.day)}</td>
                  <td className="py-1.5 pr-3">{pair(one)}</td>
                  <td className="py-1.5 pr-3">{one.pulse ?? '–'}</td>
                  <td className="py-1.5">{one.readings}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      </Section>

      <section className="mt-7 rounded-lg bg-surface px-5 py-4.5">
        <h2 className="text-[17px] font-semibold">{t.trends.meaning}</h2>
        <p className="mb-2 text-[13px] text-quiet">{t.trends.meaningNote(person.name)}</p>
        {interpretations.length > 0 ? (
          <>
            <div className="flex flex-wrap items-start gap-x-8 gap-y-5">
              {interpretations.map((one) => (
                <section key={one.id} className="min-w-0 flex-[1_1_280px]">
                  <h3 className="mb-2 font-semibold">{one.name}</h3>
                  <ModelText
                    kind="interpretation"
                    textKey={one.id}
                    name={one.name}
                    saved={text('interpretation', one.id)}
                    large
                  />
                </section>
              ))}
            </div>
            <p className="mt-3 text-[13px] text-quiet">{t.pressure.fixedRules}</p>
          </>
        ) : (
          <p className="max-w-[72ch] text-[13px] text-quiet">{t.pressure.meaningEmpty}</p>
        )}
      </section>
    </>
  )
}

// Import

type Also = { shifted: 'skip' | 'keep'; removed: 'skip' | 'keep' }
const NOTHING_ELSE: Also = { shifted: 'skip', removed: 'skip' }

function Import(props: { first: boolean; onImport: (work: () => Promise<unknown>) => Promise<void> }) {
  const { t, date } = useWords()
  const { base, person } = usePerson()
  const { tables, dropTable } = useUploads()
  const { model, refresh, tasks } = useTasks()
  const { busy, error, run, setError } = useAction()
  const input = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<File | null>(null)
  const [seen, setSeen] = useState<ReadingsPreview | null>(null)
  const [first, setFirst] = useState<'' | 'day' | 'month'>('')
  const [also, setAlso] = useState(NOTHING_ELSE)
  const [asked, setAsked] = useState<string | null>(null)
  const [source, setSource] = useState<'' | 'model' | 'person'>('')
  const [done, setDone] = useState<string | null>(null)

  const query = (columns: ColumnRole[] | null, order: string, more: Also) =>
    new URLSearchParams({ ...(columns && { columns: columns.join(',') }), ...(order && { first: order }), ...more })
  const look = async (from: File, columns: ColumnRole[] | null, order: string, more = also) => {
    const found = await post<ReadingsPreview>(`${base}/readings/preview?${query(columns, order, more)}`, from)
    setSeen(found)
    return found
  }
  const choose = (picked: File) =>
    run(async () => {
      setFile(picked)
      setSeen(null)
      setAsked(null)
      setSource('')
      setFirst('')
      setAlso(NOTHING_ELSE)
      setDone(null)
      const found = await look(picked, null, '', NOTHING_ELSE)
      if (found.certain || found.kind === 'pdf' || !model) return
      // Unknown headings: the language model works out what they mean.
      setAsked((await post<{ task: string }>(`${base}/readings/columns`, picked)).task)
      await refresh()
    })
  // Chosen with "Upload report". Several files come one after the other.
  const next = tables.find((one) => one.personId === person.id)
  const box = useRef<HTMLElement>(null)
  useEffect(() => {
    if (!next || file || busy) return
    dropTable(next.id)
    box.current?.scrollIntoView({ block: 'start' })
    void choose(next.file)
  }, [next, file, busy])
  const task = tasks.find((one) => one.id === asked)
  const working = asked !== null && (!task || isActive(task))
  const answer = task?.state === 'done' ? (task.outcome?.columns as ColumnRole[] | undefined) : undefined
  useEffect(() => {
    if (!answer || !file || source) return
    setSource('model')
    void run(() => look(file, answer, first))
  }, [answer])
  const close = () => {
    setFile(null)
    setSeen(null)
    setError(null)
    setAsked(null)
  }
  const save = () =>
    run(async () => {
      if (!file || !seen) return
      const more = query(seen.columns, first, also)
      more.set('name', file.name)
      await props.onImport(async () => {
        const saved = await post<{ added: number; known: number }>(`${base}/readings?${more}`, file)
        close()
        setDone(t.pressure.added(saved.added, saved.known))
      })
    })
  const include = (part: Partial<Also>) => {
    const more = { ...also, ...part }
    setAlso(more)
    void run(() => look(file!, seen!.columns, first, more))
  }
  const left = seen
    ? seen.readings - seen.new - (also.shifted === 'skip' ? (seen.shifted?.count ?? 0) : 0) - (also.removed === 'skip' ? seen.removed : 0)
    : 0
  const width = Math.max(seen?.headings.length ?? 0, ...(seen?.rows.map((one) => one.length) ?? []))
  return (
    <section ref={box} aria-label={t.pressure.import} className="mt-7 rounded-lg border border-edge px-5 py-4.5">
      <h2 className="text-[17px] font-semibold">{props.first ? t.pressure.importFirst : t.pressure.import}</h2>
      <p className="mt-0.5 max-w-[72ch] text-quiet">{t.pressure.importText}</p>
      <div className="mt-3 flex flex-wrap items-center gap-x-5 gap-y-2">
        <Button look={seen ? 'normal' : 'primary'} disabled={busy} onClick={() => input.current?.click()}>
          {seen ? t.pressure.another : t.pressure.choose}
        </Button>
        {file && <span className="min-w-0 break-words text-quiet">{file.name}</span>}
        <input
          ref={input}
          // No `accept`: some systems would gray out CSV files. The server looks at the content.
          type="file"
          hidden
          data-testid="readings"
          onChange={(event) => {
            const picked = event.target.files?.[0]
            event.target.value = ''
            if (picked) void choose(picked)
          }}
        />
      </div>
      {busy && !seen && <p role="status" className="mt-3">{t.pressure.reading}</p>}
      <Message text={error} />
      <Message good text={done} />
      {seen && (
        <div className="mt-4 border-t border-line pt-4">
          {seen.readings > 0 && seen.first && seen.last && seen.average ? (
            <>
              <p className="font-semibold">
                {t.pressure.found(seen.readings, date(seen.first), date(seen.last))}{' '}
                {t.pressure.average}: {pair(seen.average)}
                {seen.average.pulse !== null && `, ${t.pressure.pulse} ${seen.average.pulse}`}
              </p>
              {left > 0 && <p className="mt-0.5">{t.pressure.known(left)}</p>}
              {seen.shifted && (
                <SelectField
                  className="mt-3 max-w-[60ch]"
                  label={t.pressure.shifted(seen.shifted.count, seen.shifted.hours)}
                  value={also.shifted}
                  disabled={busy}
                  onPick={(shifted) => include({ shifted })}
                  options={[['skip', t.pressure.shiftedSkip], ['keep', t.pressure.shiftedKeep]]}
                />
              )}
              {seen.removed > 0 && (
                <SelectField
                  className="mt-3 max-w-[60ch]"
                  label={t.pressure.removed(seen.removed)}
                  value={also.removed}
                  disabled={busy}
                  onPick={(removed) => include({ removed })}
                  options={[['skip', t.pressure.removedSkip], ['keep', t.pressure.removedKeep]]}
                />
              )}
            </>
          ) : (
            <p className="font-semibold">{t.pressure.nothing}</p>
          )}
          {working && (
            <p role="status" className="mt-2">
              {task?.state === 'no_model' ? t.texts.waits : t.pressure.asking}
            </p>
          )}
          {task?.state === 'failed' && !source && <p className="mt-2">{reason(t, task.error ?? '')}</p>}
          {!working && (!seen.certain || source !== '') && (
            <p className="mt-2">{source === 'model' ? t.pressure.byModel : seen.kind === 'pdf' ? t.pressure.checkPdf : t.pressure.check}</p>
          )}
          {(seen.order === 'either' || first) && (
            <SelectField
              className="mt-3 max-w-[320px]"
              label={t.pressure.order}
              value={first || 'day'}
              onPick={(value) => {
                setFirst(value)
                void run(() => look(file!, seen.columns, value))
              }}
              options={[['day', t.pressure.dayFirst], ['month', t.pressure.monthFirst]]}
            />
          )}
          <details className="mt-2" open={!seen.certain || source !== ''}>
            <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{t.pressure.columnsTitle}</summary>
            <div tabIndex={0} role="region" aria-label={t.pressure.columnsTitle} className="overflow-x-auto outline-offset-2 focus-visible:outline-2 focus-visible:outline-accent">
              <table className="text-left tabular-nums">
                <thead>
                  <tr>
                    {seen.columns.slice(0, width).map((role, index) => (
                      <th key={index} scope="col" className="min-w-[132px] py-1.5 pr-3 align-bottom font-medium">
                        <span className="mb-1 block text-[13px] break-words text-quiet">{seen.headings[index] || t.pressure.column(index + 1)}</span>
                        <select
                          aria-label={t.pressure.holds(seen.headings[index] || t.pressure.column(index + 1))}
                          className="field"
                          value={role}
                          disabled={busy}
                          onChange={(event) => {
                            const columns = seen.columns.map((one, place) =>
                              place === index ? (event.target.value as ColumnRole) : one)
                            setSource('person')
                            void run(() => look(file!, columns, first))
                          }}
                        >
                          {ROLES.map((one) => <option key={one} value={one}>{t.pressure.roles[one || 'nothing']}</option>)}
                        </select>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {seen.rows.map((row, index) => (
                    <tr key={index} className="border-b border-line">
                      {seen.columns.slice(0, width).map((_role, place) => (
                        <td key={place} className="py-1.5 pr-3">{row[place] ?? ''}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
          {seen.problem_count > 0 && (
            <details>
              <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{t.pressure.problems(seen.problem_count)}</summary>
              <ul className="text-[13px]">
                {seen.problems.map((one) => (
                  <li key={`${one.sheet}${one.row}${one.text}`} className="border-b border-line py-1.5 break-words">
                    {t.pressure.row(one.row, one.sheet)}: {t.pressure.problem[one.code]} <span className="text-quiet">{one.text}</span>
                  </li>
                ))}
              </ul>
            </details>
          )}
          {seen.skipped.length > 0 && <p className="mt-1 text-[13px] text-quiet">{t.pressure.skipped(seen.skipped.join(', '))}</p>}
          <div className="mt-3 flex flex-wrap gap-2.5">
            <Button look="primary" disabled={busy || working || seen.new === 0} onClick={save}>
              {seen.new > 0 ? t.pressure.save(seen.new) : t.pressure.nothingNew}
            </Button>
            <Button disabled={busy} onClick={close}>{t.common.cancel}</Button>
          </div>
        </div>
      )}
    </section>
  )
}

function Targets(props: { onSaved: () => Promise<unknown> }) {
  const { t } = useWords()
  const { everything, knowledge, reload } = usePerson()
  return (
    <Section title={t.pressure.targets}>
      {['systolic', 'diastolic'].map((id) => {
        const personal = everything.ranges.find((one) => one.marker_id === id) ?? null
        return knowledge.markers.has(id) && (
          <PersonalRangeForm
            key={`${id}${JSON.stringify(personal)}`}
            marker={id}
            unit="mmHg"
            title={knowledge.marker(id)}
            personal={personal}
            onSaved={async () => { await Promise.all([reload(), props.onSaved()]) }}
          />
        )
      })}
    </Section>
  )
}

function Files(props: { data: PressureSummary; onRemove: (work: () => Promise<unknown>) => Promise<void> }) {
  const { t, day, dateTime } = useWords()
  const { base, canEdit } = usePerson()
  const { busy, error, setError, run } = useAction()
  const [going, setGoing] = useState<PressureSummary['files'][number] | null>(null)
  return (
    <Section title={t.pressure.files}>
      <ul>
        {props.data.files.map((one) => (
          <Row
            key={one.id}
            title={one.name}
            detail={[
              one.first && one.last ? t.pressure.fileSpan(one.readings, day(one.first), day(one.last)) : t.pressure.fileEmpty,
              t.pressure.importedBy(dateTime(one.at), one.by),
            ].join(' · ')}
          >
            {canEdit && <Button look="link" aria-label={`${t.common.remove}: ${one.name}`} onClick={() => { setError(null); setGoing(one) }}>{t.common.remove}</Button>}
          </Row>
        ))}
      </ul>
      {going && (
        <FormDialog
          open
          danger
          onClose={() => setGoing(null)}
          title={t.pressure.removeFile}
          text={t.pressure.removeText(going.name, going.readings)}
          button={t.common.remove}
          busy={busy}
          error={error}
          onSubmit={async () => {
            if (await run(() => props.onRemove(() => remove(`${base}/readings/files/${going.id}`)))) setGoing(null)
          }}
        />
      )}
    </Section>
  )
}

function Readings(props: { count: number; onRemove: (work: () => Promise<unknown>) => Promise<void> }) {
  const { t, day } = useWords()
  const { base, canEdit } = usePerson()
  const { busy, error, run } = useAction()
  const [rows, setRows] = useState<Reading[]>([])
  const [more, setMore] = useState(true)
  const load = () =>
    run(async () => {
      const found = await get<{ readings: Reading[]; more: boolean }>(`${base}/readings/list?skip=${rows.length}`)
      setRows((now) => [...now, ...found.readings])
      setMore(found.more)
    })
  return (
    <details className="mt-5" onToggle={(event) => { if (event.currentTarget.open && !rows.length) void load() }}>
      <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{t.pressure.single(props.count)}</summary>
      <ul>
        {rows.map((one) => (
          <Row
            key={one.id}
            title={<><span className="font-semibold tabular-nums">{pair(one)}</span>{one.pulse !== null && `, ${t.pressure.pulse} ${one.pulse}`}</>}
            detail={[
              [day(one.day), one.time ?? (one.part && t.pressure.parts[one.part])].filter(Boolean).join(', '),
              one.irregular && t.pressure.irregularShort, one.note,
            ].filter(Boolean).join(' · ')}
          >
            {canEdit && (
              <Button look="link" disabled={busy} aria-label={`${t.results.delete}: ${pair(one)}, ${day(one.day)} ${one.time ?? ''}`} onClick={() => run(async () => {
                await props.onRemove(() => remove(`${base}/readings/${one.id}`))
                // The list stays open, so that the next one can be deleted as well.
                setRows((now) => now.filter((other) => other.id !== one.id))
              })}>
                {t.results.delete}
              </Button>
            )}
          </Row>
        ))}
      </ul>
      <Message text={error} />
      {more && rows.length > 0 && <Button className="mt-3" disabled={busy} onClick={load}>{t.pressure.more}</Button>}
    </details>
  )
}
