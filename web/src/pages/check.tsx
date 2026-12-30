import { useEffect, useMemo, useRef, useState } from 'react'
import { post, type Result } from '../api'
import { useLoad, usePerson, useTasks } from '../data'
import { useWords } from '../i18n'
import { Button, LinkButton, Message, useAction } from '../ui'
import { asPrinted, useValues } from '../values'
import { type Change, ChangeList } from './changes'
import { type Names, UnknownNames, useBounds } from './names'
import { RecheckBox, type useRecheck } from './recheck'

export type Suggestion = {
  key: string
  kind:
    | 'duplicate' | 'copied' | 'same_sample' | 'day_odd' | 'jump' | 'units' | 'unit_unknown' | 'marker_known' | 'same_name' | 'range_far'
    | 'range_missing' | 'profile' | 'fasting'
  results: string[]
  marker: string | null
  change: { value?: string; used?: boolean; marker_id?: string; name?: string }
  usual: number | null
  /** Agreeing changes all results, and not only the first one. */
  every: boolean
  by_model: boolean
  range: [number | null, number | null] | null
  /** Of the same sample in another report. */
  day: string | null
  dismissed: boolean
}

export function useCheck() {
  const { base, everything } = usePerson()
  // Saved results changed: look again.
  const stamp = useMemo(() => {
    const text = JSON.stringify([everything.results, everything.ranges])
    let sum = 7
    for (let index = 0; index < text.length; index += 1) sum = (sum * 31 + text.charCodeAt(index)) | 0
    return sum >>> 0
  }, [everything])
  const { data, reload } = useLoad<Suggestion[]>(`${base}/check?v=${stamp}`)
  // The language model may have answered something about names.
  const { ended } = useTasks()
  const seen = useRef(ended)
  useEffect(() => {
    if (seen.current === ended) return
    seen.current = ended
    void reload()
  }, [ended, reload])
  const all = data ?? []
  return {
    all, reload, loaded: data !== null,
    open: all.filter((one) => !one.dismissed), hidden: all.filter((one) => one.dismissed),
  }
}

export function DataCheck(props: { check: ReturnType<typeof useCheck>; compared: ReturnType<typeof useRecheck> }) {
  const { t } = useWords()
  const { base, reload, canEdit } = usePerson()
  const { check } = props
  const [showHidden, setShowHidden] = useState(false)
  const { data: changes, reload: reloadChanges } = useLoad<Change[]>(`${base}/changes`)
  const { busy, error, run } = useAction()
  const change = (action: () => Promise<unknown>) =>
    run(async () => {
      await action()
      await Promise.all([reload(), check.reload(), reloadChanges()])
    })
  const shown = showHidden ? check.all : check.open
  const names = useLoad<Names>(`${base}/names`)
  const copies = check.open.filter((one) => one.kind === 'duplicate' && one.change.used === false)
  const about = check.open.filter((one) => one.kind === 'marker_known' && one.every || one.kind === 'same_name')
  // A new answer of the model, or other results: the list of names may be another one.
  const seen = useRef(check.all)
  useEffect(() => {
    if (seen.current === check.all) return
    seen.current = check.all
    void names.reload()
  }, [check.all, names.reload])
  return (
    <div className="mt-5 flex flex-wrap items-start gap-x-12 gap-y-8">
      <div className="min-w-0 flex-[2_1_min(520px,100%)]">
        <RecheckBox check={props.compared} />
        <p className="max-w-[72ch]">
          <strong className="font-semibold">{check.loaded ? t.check.count(check.open.length) : t.common.loading}</strong>{' '}
          {t.check.intro}
        </p>
        <UnknownNames
          data={names.data}
          reload={async () => { await Promise.all([check.reload(), names.reload(), reloadChanges()]) }}
          open={about.length}
          busy={busy}
          onAll={() => change(async () => { for (const one of about) await post(`${base}/check/accept`, { key: one.key }) })}
        />
        <Message text={error} />
        {canEdit && copies.length > 1 && (
          <div className="mt-4 mb-5">
            <p className="mb-2 max-w-[68ch]">{t.check.copiesText}</p>
            <Button look="primary" disabled={busy} onClick={() => change(() => post(`${base}/check/leave_out_copies`))}>
              {t.check.leaveOutCopies(copies.length)}
            </Button>
          </div>
        )}
        {shown.map((one) => (
          <Item key={one.key} suggestion={one} busy={busy} onDo={(action, other) => change(() => post(`${base}/check/${action}`, { key: one.key, other }))} />
        ))}
        {check.hidden.length > 0 && (
          <Button look="link" aria-expanded={showHidden} onClick={() => setShowHidden(!showHidden)}>
            {showHidden ? t.check.hide : t.check.showHidden(check.hidden.length)}
          </Button>
        )}
      </div>
      <section className="min-w-0 flex-[1_1_300px]">
        <h2 className="mb-1 text-[17px] font-semibold">{t.changes.title}</h2>
        {changes && changes.length === 0 && <p className="text-quiet">{t.changes.none}</p>}
        <ChangeList named busy={busy} changes={changes ?? []} onUndo={(ids) => change(async () => { for (const id of ids) await post(`${base}/changes/${id}/undo`) })} />
        <p className="mt-2 text-[13px] text-quiet">{t.changes.kept}</p>
      </section>
    </div>
  )
}

function Item(props: {
  suggestion: Suggestion
  busy: boolean
  onDo: (action: 'accept' | 'dismiss' | 'show_again', other?: boolean) => void
}) {
  const { t, date, number, list } = useWords()
  const bounds = useBounds()
  const { everything, knowledge, canEdit, person, to } = usePerson()
  const values = useValues()
  const { kind, marker, change, usual, dismissed } = props.suggestion
  const results = props.suggestion.results
    .map((id) => everything.results.find((one) => one.id === id))
    .filter((one): one is Result => one !== undefined)
    // The suggestions are about what was printed.
    .map(asPrinted)
  const [first, second] = results
  if (!first && kind !== 'profile') return null
  const name = marker ? knowledge.marker(marker) : first ? values.name(first) : ''
  const acts = Object.keys(change).length > 0
  const title =
    kind === 'profile' ? t.check.profile
    : kind === 'copied' ? t.check.copied(values.when(first!))
    : kind === 'same_sample' ? t.check.sameSample
    : kind === 'marker_known' ? t.check.marker_known(first!.name, name)
    : kind === 'same_name' ? t.check.same_name(first!.name, change.name ?? '')
    : t.check[kind](name)
  const why =
    kind === 'duplicate' ? (acts ? t.check.duplicateSame : t.check.duplicateOther)
    : kind === 'copied' ? t.check.copiedWhy(results.length)
    : kind === 'same_sample' ? t.check.sameSampleWhy(results.length, date(first!.date), date(props.suggestion.day ?? first!.date))
    : kind === 'jump' ? t.check.jumpWhy(usual === null ? '' : `${number(usual)} ${first!.unit ?? ''}`)
    : kind === 'units' ? t.check.unitsWhy(list([...new Set(results.map((one) => one.unit ?? '–'))]))
    : kind === 'range_far' ? t.check.rangeFarWhy(bounds(props.suggestion.range?.[0] ?? null, props.suggestion.range?.[1] ?? null, first!.unit) ?? '')
    : t.check.why[kind]
  return (
    <section className={`border-t border-line py-4 ${dismissed ? 'opacity-80' : ''}`}>
      <h2 className="text-[17px] font-semibold">{title}</h2>
      <p className="max-w-[68ch]">
        {why} {props.suggestion.every && kind !== 'same_sample' && results.length > 1 && t.check.all(results.length)} {props.suggestion.by_model && t.check.byModel}
      </p>
      {first && !['profile', 'copied', 'same_sample'].includes(kind) && (
        <div className="mt-3 flex flex-wrap items-center gap-x-8 gap-y-2 rounded-lg bg-surface px-4 py-3">
          <span>
            <span className="block text-[13px] text-quiet">{values.when(first)}</span>
            {values.withUnit(first)}
            {kind === 'range_far' && <span className="text-quiet"> ({values.range(first.range)})</span>}
          </span>
          {change.value && (
            <>
              <span aria-hidden="true" className="text-quiet">→</span>
              <span>
                <span className="block text-[13px] text-quiet">{t.check.after}</span>
                <strong className="font-semibold">{[change.value, first.unit].filter(Boolean).join(' ')}</strong>
              </span>
            </>
          )}
          {kind === 'duplicate' && second && (
            <span>
              <span className="block text-[13px] text-quiet">{t.check.other}</span>
              {values.withUnit(second)}
            </span>
          )}
        </div>
      )}
      <div className="mt-2 flex flex-wrap items-center gap-x-5 gap-y-2">
        {canEdit && acts && !dismissed && (
          <Button look={kind === 'fasting' ? undefined : 'primary'} disabled={props.busy} onClick={() => props.onDo('accept')}>
            {kind === 'same_sample' ? t.check.leaveOutAll(results.length) : change.used === false ? t.check.leaveOut : kind === 'fasting' ? t.review.fasting.yes : change.marker_id ? t.check.assign : change.name ? t.check.combine : t.check.accept}
          </Button>
        )}
        {canEdit && kind === 'fasting' && !dismissed && (
          <Button disabled={props.busy} onClick={() => props.onDo('accept', true)}>{t.review.fasting.no}</Button>
        )}
        {canEdit && (
          <Button disabled={props.busy} onClick={() => props.onDo(dismissed ? 'show_again' : 'dismiss')}>
            {dismissed ? t.check.again : kind === 'same_sample' ? t.check.twoSamples : kind === 'fasting' ? t.check.dontKnow : kind === 'marker_known' || kind === 'same_name' ? t.check.different : t.check.fine}
          </Button>
        )}
        {kind === 'profile'
          ? <LinkButton to={`/settings/people/${person.id}`}>{t.check.toProfile}</LinkButton>
          : (kind === 'copied' || kind === 'same_sample') && first!.report_id
          ? <LinkButton to={to(`reports/${first!.report_id}`)}>{t.check.toReport}</LinkButton>
          : <LinkButton to={to(`results?value=${first!.id}`)}>{t.check.open}</LinkButton>}
      </div>
    </section>
  )
}
