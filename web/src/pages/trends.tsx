import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import { isActive, type Result, type SavedText } from '../api'
import type { AreaId } from '../BodyMap'
import { canDraw } from '../chart'
import { useLoad, usePerson, useTasks } from '../data'
import { useWords } from '../i18n'
import { useSignedIn } from '../session'
import { BatchState, ModelText, useWriting } from '../texts'
import { Button, LinkButton, Message, SelectField } from '../ui'
import { Dot, isHomeGlucose, isOff, series, useValues } from '../values'
import { Courses } from './overview'

export function Trends(props: { marker?: string }) {
  const { t, language } = useWords()
  const { me } = useSignedIn()
  const { canEdit, everything, knowledge, person, texts, to } = usePerson()
  const { ended, tasks } = useTasks()
  const values = useValues()
  const writing = useWriting()
  const [query, setQuery] = useState('')
  const lines = useMemo(() => series(everything.results), [everything])
  const known = [...lines].filter(([id]) => knowledge.markers.has(id))
  const others = [...lines].filter(([id]) => !knowledge.markers.has(id))
  const explained = useLoad<SavedText[]>(`/explanations?language=${language}&v=${ended}`)
  const [last, setLast] = useState<SavedText[]>([])
  if (explained.data && explained.data !== last) setLast(explained.data)

  const line = props.marker ? lines.get(props.marker) : undefined
  const open = line !== undefined
  const first = known.find(([, one]) => isOff(one.at(-1)!.status)) ?? known[0] ?? others[0]
  const [marker, shown] = line ? [props.marker!, line] : (first ?? ['', []])

  const ids = known.map(([id]) => id)
  const saved = new Map(last.map((one) => [one.key, one]))
  const noExplanation = ids.filter((id) => !saved.has(id))
  const oldExplanation = ids.filter((id) => saved.get(id)?.outdated)
  const needed = me.is_admin ? [...noExplanation, ...oldExplanation] : noExplanation
  const own = texts.texts.filter((one) => one.kind === 'interpretation')
  const missing = texts.missing.filter((one) => one.kind === 'interpretation').length
  const batch = tasks.find((one) => isActive(one) && one.kind === 'texts' && [null, person.id].includes(one.person_id) && (one.total ?? 0) > 1)
  const word = query.trim().toLowerCase()
  const groups = [...knowledge.catalog.areas.map((one) => one.id)].map((area) => ({
    area,
    items: [...known, ...others]
      .filter(([, one]) => one.at(-1)!.area === area)
      .map(([id, one]) => ({ id, last: one.at(-1)!, name: values.name(one[0]!) }))
      .filter(({ id, name }) =>
        [name, ...(knowledge.markers.get(id)?.spellings ?? [])].join(' ').toLowerCase().includes(word))
      .sort((a, b) => a.name.localeCompare(b.name, language)),
  })).filter((group) => group.items.length)

  if (!first) return <p className="mt-6">{t.results.empty}</p>
  const hide = open ? 'max-lg:hidden' : ''
  return (
    <>
      <div className={`mt-4.5 flex flex-wrap gap-3 ${hide}`}>
        <Batch
          title={t.trends.explanations}
          state={t.trends.explained(ids.length - noExplanation.length, ids.length, oldExplanation.length)}
          needed={needed.length}
          all={me.is_admin && noExplanation.length < ids.length}
          locked={!writing.model || Boolean(batch)}
          busy={writing.busy}
          onStart={(all) => writing.explain(all ? ids : needed, all)}
        />
        <Batch
          title={t.trends.interpretations(person.name)}
          state={t.trends.interpreted(own.length, ids.length, own.filter((one) => one.outdated).length)}
          needed={canEdit ? missing : 0}
          all={canEdit && own.length > 0}
          locked={!writing.canWrite || Boolean(batch)}
          busy={writing.busy}
          onStart={(all) => writing.write(['interpretation'], undefined, all)}
        />
        {batch && <BatchState batch={batch} className="flex-[1_1_100%]" />}
        {!writing.model && <p className="flex-[1_1_100%] text-[13px] text-quiet">{t.texts.noModel}</p>}
        <Message text={writing.error} />
      </div>
      <div className="mt-6 flex flex-wrap items-start gap-x-12 gap-y-7 max-lg:mt-4">
        <div className={`min-w-0 flex-[1_1_280px] ${hide}`}>
          <input type="search" aria-label={t.results.search} placeholder={t.results.search} value={query} onChange={(event) => setQuery(event.target.value)} className="field" />
          <div tabIndex={0} role="region" aria-label={t.trends.markers} className="mt-3 overflow-y-auto outline-offset-2 focus-visible:outline-2 focus-visible:outline-accent lg:max-h-[80dvh]">
            {groups.map((group) => (
              <section key={group.area} className="mb-3.5">
                <h2 className="border-b border-line px-3 pb-1.5 text-[13px] font-medium text-quiet">
                  {t.areas[group.area as AreaId] ?? knowledge.area(group.area)}
                </h2>
                {group.items.map((one) => (
                  <Link
                    key={one.id}
                    to={to(`results/trends/${encodeURIComponent(one.id)}`)}
                    aria-current={one.id === marker ? 'true' : undefined}
                    className={`flex min-h-11 items-center gap-2.5 border-b border-line px-3 py-1 hover:bg-surface ${one.id === marker ? 'bg-surface font-semibold' : ''}`}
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
        <section aria-label={t.trends.selected} className={`min-w-0 flex-[999_1_min(560px,100%)] ${open ? '' : 'max-lg:hidden'}`}>
          <LinkButton to={to('results/trends')} className="lg:hidden">{t.trends.back}</LinkButton>
          <MarkerDetail key={marker} marker={marker} line={shown} explanation={saved.get(marker)} />
        </section>
      </div>
    </>
  )
}

function Batch(props: {
  title: string
  state: string
  needed: number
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
        {props.needed > 0 && (
          <Button disabled={props.locked || props.busy} onClick={() => props.onStart(false)}>{t.trends.writeNeeded(props.needed)}</Button>
        )}
        {props.all && (
          <Button look="link" disabled={props.locked || props.busy} onClick={() => props.onStart(true)}>{t.trends.writeAll}</Button>
        )}
      </div>
    </section>
  )
}

function MarkerDetail(props: { marker: string; line: Result[]; explanation?: SavedText }) {
  const { t } = useWords()
  const { me } = useSignedIn()
  const { knowledge, person, text, to } = usePerson()
  const values = useValues()
  const [time, setTime] = useState<'all' | 'two'>('all')
  const { marker, line } = props
  const known = knowledge.markers.get(marker)
  const name = values.name(line[0]!)
  const since = new Date()
  since.setFullYear(since.getFullYear() - 2)
  const recent = line.filter((one) => one.date >= since.toISOString().slice(0, 10))
  const shown = time === 'two' && recent.length ? recent : line
  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-2.5">
        <p className="text-quiet">{known && (t.areas[known.area as AreaId] ?? knowledge.area(known.area))}</p>
        {recent.length < line.length && recent.length > 1 && (
          <SelectField className="w-[210px]" label={t.trends.time} value={time} onPick={setTime} options={[['all', t.trends.all], ['two', t.trends.two]]} />
        )}
      </div>
      <Courses line={shown} height={230} />
      <details className="mt-2" open={!canDraw(shown)}>
        <summary className="min-h-11 cursor-pointer content-center font-medium text-accent">{t.trends.table(shown.length)}</summary>
        <table className="w-full text-left">
          <thead className="text-[13px] text-quiet">
            <tr className="border-b border-edge">
              {[t.values.date, t.values.value, t.values.range, t.trends.status].map((one) => (
                <th key={one} scope="col" className="py-1.5 pr-3 font-medium">{one}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {[...shown].reverse().map((one) => (
              <tr key={one.id} className="border-b border-line align-top">
                <td className="py-2 pr-3">{values.when(one)}</td>
                <td className="py-2 pr-3 tabular-nums">{values.withUnit(one)}</td>
                <td className="py-2 pr-3">{values.range(one.range)}</td>
                <td className="py-2"><span className="inline-flex items-center gap-1.5"><Dot one={one} />{values.status(one)}</span></td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
      {line.at(-1)!.average ? (
        <>
          <p className="mt-2 text-[13px] text-quiet">{isHomeGlucose(marker) ? t.glucose.averageText : t.pressure.blocks}</p>
          {isHomeGlucose(marker)
            ? <LinkButton to={to('results/glucose')}>{t.glucose.open}</LinkButton>
            : <LinkButton to={to('results/pressure')}>{t.pressure.open}</LinkButton>}
        </>
      ) : (
        <LinkButton to={to(`results?value=${line.at(-1)!.id}`)}>{t.trends.correct}</LinkButton>
      )}
      {known && (
        <>
          <section className="mt-3 rounded-lg bg-surface px-5 py-4.5">
            <h2 className="text-[17px] font-semibold">{t.trends.whatIs}</h2>
            <p className="mb-2 text-[13px] text-quiet">{t.trends.whatIsNote}</p>
            <ModelText kind="explanation" textKey={marker} name={name} saved={props.explanation} locked={props.explanation && !me.is_admin} large />
          </section>
          <section className="mt-5 rounded-lg bg-surface px-5 py-4.5">
            <h2 className="text-[17px] font-semibold">{t.trends.meaning}</h2>
            <p className="mb-2 text-[13px] text-quiet">{t.trends.meaningNote(person.name)}</p>
            <ModelText kind="interpretation" textKey={marker} name={name} saved={text('interpretation', marker)} large />
          </section>
          <p className="mt-3 text-[13px] text-quiet">{t.trends.mayBeWrong}</p>
        </>
      )}
    </>
  )
}
