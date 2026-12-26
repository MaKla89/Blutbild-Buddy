import { useMemo, useState } from 'react'
import { post, type Result } from '../api'
import { useLoad, usePerson } from '../data'
import { useWords } from '../i18n'
import { Button, LinkButton, Message, useAction } from '../ui'
import { useValues } from '../values'
import { type Change, ChangeList } from './changes'

export type Suggestion = {
  key: string
  kind: 'duplicate' | 'jump' | 'units' | 'unit_unknown' | 'marker_known' | 'range_missing' | 'profile'
  results: string[]
  marker: string | null
  change: { value?: string; used?: boolean; marker_id?: string }
  usual: number | null
  dismissed: boolean
}

export function useCheck() {
  const { base, everything } = usePerson()
  // Saved results changed: look again.
  const stamp = useMemo(
    () => everything.results.reduce((sum, one) => (sum * 31 + (one.value ?? 7) + one.id.charCodeAt(3) + (one.used ? 1 : 0)) % 1e9, 7),
    [everything],
  )
  const { data, reload } = useLoad<Suggestion[]>(`${base}/check?v=${stamp}`)
  const all = data ?? []
  return {
    all, reload, loaded: data !== null,
    open: all.filter((one) => !one.dismissed), hidden: all.filter((one) => one.dismissed),
  }
}

export function DataCheck(props: { check: ReturnType<typeof useCheck> }) {
  const { t } = useWords()
  const { base, reload } = usePerson()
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
  return (
    <div className="mt-5 flex flex-wrap items-start gap-x-12 gap-y-8">
      <div className="min-w-0 flex-[2_1_min(520px,100%)]">
        <p className="max-w-[72ch]">
          <strong className="font-semibold">{check.loaded ? t.check.count(check.open.length) : t.common.loading}</strong>{' '}
          {t.check.intro}
        </p>
        <Message text={error} />
        {shown.map((one) => (
          <Item key={one.key} suggestion={one} busy={busy} onDo={(action) => change(() => post(`${base}/check/${action}`, { key: one.key }))} />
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
        <ChangeList named busy={busy} changes={changes ?? []} onUndo={(id) => change(() => post(`${base}/changes/${id}/undo`))} />
        <p className="mt-2 text-[13px] text-quiet">{t.changes.kept}</p>
      </section>
    </div>
  )
}

function Item(props: {
  suggestion: Suggestion
  busy: boolean
  onDo: (action: 'accept' | 'dismiss' | 'show_again') => void
}) {
  const { t, date, number, list } = useWords()
  const { everything, knowledge, canEdit, person, to } = usePerson()
  const values = useValues()
  const { kind, marker, change, usual, dismissed } = props.suggestion
  const results = props.suggestion.results
    .map((id) => everything.results.find((one) => one.id === id))
    .filter((one): one is Result => one !== undefined)
  const [first, second] = results
  if (!first && kind !== 'profile') return null
  const name = marker ? knowledge.marker(marker) : first ? values.name(first) : ''
  const acts = Object.keys(change).length > 0
  const title =
    kind === 'profile' ? t.check.profile
    : kind === 'marker_known' ? t.check.marker_known(first!.name, name)
    : t.check[kind](name)
  const why =
    kind === 'duplicate' ? (acts ? t.check.duplicateSame : t.check.duplicateOther)
    : kind === 'jump' ? t.check.jumpWhy(usual === null ? '' : `${number(usual)} ${first!.unit ?? ''}`)
    : kind === 'units' ? t.check.unitsWhy(list([...new Set(results.map((one) => one.unit ?? '–'))]))
    : t.check.why[kind]
  return (
    <section className={`border-t border-line py-4 ${dismissed ? 'opacity-80' : ''}`}>
      <h2 className="text-[17px] font-semibold">{title}</h2>
      <p className="max-w-[68ch]">{why}</p>
      {first && kind !== 'profile' && (
        <div className="mt-3 flex flex-wrap items-center gap-x-8 gap-y-2 rounded-lg bg-surface px-4 py-3">
          <span>
            <span className="block text-[13px] text-quiet">{date(first.date)}</span>
            {values.withUnit(first)}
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
          <Button look="primary" disabled={props.busy} onClick={() => props.onDo('accept')}>
            {change.used === false ? t.check.leaveOut : change.marker_id ? t.check.assign : t.check.accept}
          </Button>
        )}
        {canEdit && (
          <Button disabled={props.busy} onClick={() => props.onDo(dismissed ? 'show_again' : 'dismiss')}>
            {dismissed ? t.check.again : t.check.fine}
          </Button>
        )}
        {kind === 'profile'
          ? <LinkButton to={`/settings/people/${person.id}`}>{t.check.toProfile}</LinkButton>
          : <LinkButton to={to(`results?value=${first!.id}`)}>{t.check.open}</LinkButton>}
      </div>
    </section>
  )
}
