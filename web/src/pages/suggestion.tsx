/** Changes that the assistant suggests. Nothing happens before a button is pressed, and every
 * change uses the same address of the server as the normal pages. */
import { useState } from 'react'
import { get, put, type Result, type Suggestion } from '../api'
import { usePerson } from '../data'
import { useWords } from '../i18n'
import { Button, LinkButton, Message } from '../ui'
import { asPrinted, useValues } from '../values'
import { Check } from './model'
import { type Detail, Doubts, useSave } from './result-form'
import { ClarifyDialog, MarkDialog, useRiskWords } from './risks'

const joined = (...notes: string[]) => notes.filter(Boolean).join('; ').slice(0, 500)

/** `path`: where the server remembers what became of it. */
export function SuggestionCard(props: { one: Suggestion; path: string; onChange: () => Promise<void> }) {
  const { t } = useWords()
  const { base, everything, reload, to } = usePerson()
  const values = useValues()
  const { title } = useRiskWords()
  const { busy, error, run, save, doubts } = useSave()
  const [ticked, setTicked] = useState<string[]>([])
  const [seen, setSeen] = useState(false)
  const [open, setOpen] = useState(false)
  const { one } = props
  const words = t.suggest

  if (one.kind === 'unclear')
    return <p className="mt-4 rounded-lg border border-edge px-4 py-3">{words.unclear}</p>

  const risk = everything.risks.find((other) => other.key === one.risk)
  const saved = (ids: string[]) => ids.flatMap((id) => everything.results.find((other) => other.id === id) ?? []).map(asPrinted)
  // It was about these values. If one was changed since, the suggestion is not about it any more.
  const results = saved(one.results ?? []).filter((other) => {
    const was = one.was?.[one.results!.indexOf(other.id)]
    if (other.text !== was?.text || other.unit !== was.unit) return false
    if (one.kind === 'use_again') return !other.used
    if (one.kind !== 'clarified') return other.used
    return !other.clarified && everything.risks.some((each) => each.to_clarify.includes(other.id))
  })
  const about = (other: Result) => `${values.name(other)} ${values.withUnit(other)}, ${values.when(other)}`

  if (one.state !== 'open' || (one.kind === 'discussed' ? !risk : !results.length)) {
    const done = one.state === 'done'
    const changed = done ? saved(one.chosen?.length ? one.chosen : (one.results ?? [])) : []
    return (
      <div role="group" aria-label={words.titles[one.kind]} className="mt-4 rounded-lg border border-line px-4 py-3 text-quiet">
        <p>{words.titles[one.kind]}: {done ? words.done : one.state === 'declined' ? words.declined : words.over}</p>
        {changed.map((other) => (
          <p key={other.id} className="flex flex-wrap items-center gap-x-3">
            {about(other)}
            <LinkButton to={to(`results?value=${other.id}`)} aria-label={`${words.look}: ${about(other)}`}>{words.look}</LinkButton>
          </p>
        ))}
        {done && risk && <LinkButton to={to(`risks/${encodeURIComponent(risk.key)}`)}>{words.look}</LinkButton>}
      </div>
    )
  }

  const several = results.length > 1
  const picked = several ? results.filter((other) => ticked.includes(other.id)) : results
  const inDialog = one.kind === 'clarified' || one.kind === 'discussed'
  // Without the value its warning is gone as well.
  const urgent = one.kind === 'not_used' && picked.some((other) => other.act_soon)
  const decide = async (state: 'done' | 'declined', chosen: string[] = []) => {
    await put(props.path, { state, results: chosen })
    await props.onChange()
  }
  const accept = (confirmed: boolean) =>
    save(async (sure) => {
      try {
        for (const other of picked) {
          const path = `${base}/results/${other.id}`
          if (one.kind !== 'correct') {
            await put(`${path}/used`, { used: one.kind === 'use_again', reason: one.reason })
            continue
          }
          const now = await get<Detail>(path)
          await put(path, {
            marker_id: now.marker_id, name: now.name, date: now.date, time: now.time, date_source: now.date_source,
            value: one.value, unit: now.printed.unit || now.unit || '', range: now.printed.range,
            note: joined(now.note, one.reason), confirmed: sure,
            // The value that stands on the card. If somebody else has changed it, the server refuses.
            seen: { ...now, printed: { ...now.printed, value: other.text } },
          })
        }
        await decide('done', picked.map((other) => other.id))
      } finally {
        await reload()
      }
    }, confirmed)

  return (
    <div role="group" aria-label={words.titles[one.kind]} className="mt-4 rounded-lg border border-edge px-4 py-3">
      <p className="text-[13px] text-quiet">{words.label}</p>
      <p className="font-semibold">{words.titles[one.kind]}</p>
      {one.kind === 'discussed' ? <p className="mt-1">{title(risk!)}</p>
        : one.kind === 'correct' ? (
          <p className="mt-1">
            {values.name(results[0]!)}, {values.when(results[0]!)}:{' '}
            {values.value(results[0]!)} → <strong className="font-semibold">{[one.value, results[0]!.unit].filter(Boolean).join(' ')}</strong>
          </p>
        ) : several && !inDialog ? (
          <fieldset className="mt-1">
            <legend>{words.which}</legend>
            {results.map((other) => (
              <Check
                key={other.id}
                label={about(other)}
                checked={ticked.includes(other.id)}
                onChange={(on) => setTicked(on ? [...ticked, other.id] : ticked.filter((id) => id !== other.id))}
              />
            ))}
          </fieldset>
        ) : (
          <ul className="mt-1">{results.map((other) => <li key={other.id}>{about(other)}</li>)}</ul>
        )}
      <p className="mt-1 text-quiet">{words.reason(one.reason)}</p>
      {urgent && (
        <>
          <p className="mt-2 max-w-[60ch]">{words.urgent}</p>
          <Check label={t.risks.doctorKnows} help={t.risks.doctorKnowsHelp} checked={seen} onChange={setSeen} />
        </>
      )}
      <Doubts doubts={doubts} value={one.value} busy={busy} onSave={() => void accept(true)} />
      <Message text={open ? null : error} />
      <div className="mt-2.5 flex flex-wrap items-center gap-2.5">
        {doubts.length === 0 && (
          <Button look="primary" disabled={busy || (!inDialog && (!picked.length || (urgent && !seen)))} onClick={() => (inDialog ? setOpen(true) : void accept(false))}>
            {inDialog ? words.check : words.accept}
          </Button>
        )}
        <Button disabled={busy} onClick={() => void run(() => decide('declined'))}>{t.common.cancel}</Button>
        {!several && results[0] && <LinkButton to={to(`results?value=${results[0].id}`)}>{t.assistant.edit}</LinkButton>}
      </div>
      {open && one.kind === 'clarified' && (
        <ClarifyDialog results={results} note={one.reason} onSaved={(chosen) => decide('done', chosen)} onClose={() => setOpen(false)} />
      )}
      {open && one.kind === 'discussed' && (
        <MarkDialog
          risk={risk!}
          start={{ date: null, note: joined(risk!.discussed?.note ?? '', one.reason) }}
          onClose={() => setOpen(false)}
          onSave={async (body) => {
            await put(`${base}/risks/${encodeURIComponent(risk!.key)}/discussed`, body)
            await decide('done')
            await reload()
          }}
        />
      )}
      <p className="mt-2 text-[13px] text-quiet">{words.nothingYet}</p>
    </div>
  )
}
