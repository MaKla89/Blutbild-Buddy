/** Asks for all missing or outdated texts at once, and says which ones these are. */
import { Link, useParams } from 'react-router'
import { isActive, type SavedText } from '../api'
import { usePerson, useTasks } from '../data'
import { useWords } from '../i18n'
import { BatchState, type Kind, useWriting } from '../texts'
import { Button, Message } from '../ui'
import { homePage, markerPage } from '../values'
import { useRiskWords } from './risks'

type Needed = { kind: SavedText['kind']; key: string; outdated: boolean }

/** Writes all missing or outdated texts of some kinds. Shows how far it is while they are written. */
export function WriteTexts(props: { kinds: Kind[]; label: (count: number) => string }) {
  const { t } = useWords()
  const { person, text, texts } = usePerson()
  const { tasks } = useTasks()
  const writing = useWriting()
  const batch = tasks.find((one) => one.kind === 'texts' && one.person_id === person.id && isActive(one) && (one.total ?? 0) > 1)
  const needed = texts.missing
    .filter((one) => props.kinds.some((kind) => kind === one.kind))
    .map((one) => ({ ...one, outdated: Boolean(text(one.kind, one.key)) }))
  const [first] = needed
  if (batch) return <BatchState batch={batch} className="mt-1 text-[13px] text-quiet" />
  if (!writing.canWrite || !first) return null
  // A single text has its own button. Only that of an area is easy to miss.
  const single = needed.length === 1
  if (single && (first.kind !== 'area' || writing.task(first.kind, first.key))) return null
  return (
    <div>
      <Button look="link" disabled={writing.busy} onClick={() => writing.write(props.kinds)}>
        {single ? t.trends.writeNeeded(1) : props.label(needed.length)}
      </Button>
      <NeededTexts needed={needed} />
      <Message text={writing.error} />
    </div>
  )
}

/** Which texts are missing or outdated, with the way to each of them. */
export function NeededTexts(props: { needed: Needed[] }) {
  const { t } = useWords()
  const { everything, knowledge, to } = usePerson()
  const { title, areaName } = useRiskWords()
  const { screen } = useParams()
  const mixed = new Set(props.needed.map((one) => one.kind)).size > 1
  const describe = ({ kind, key }: Needed): [name: string, page: string] => {
    if (kind === 'area') return [areaName(key), `overview?area=${encodeURIComponent(key)}`]
    if (kind === 'risk') {
      const risk = [...everything.risks, ...everything.settled].find((one) => one.key === key)
      return [risk ? title(risk) : t.texts.kinds.risk, `risks/${encodeURIComponent(key)}`]
    }
    if (kind === 'overall') return [t.texts.summary, 'overview']
    if (kind === 'holistic') return [t.holistic.title, 'risks/holistic']
    return [knowledge.marker(key), homePage(key) ?? markerPage(key)]
  }
  return (
    <details>
      <summary className="min-h-11 w-fit cursor-pointer content-center text-[13px] text-quiet">{t.texts.which}</summary>
      <ul className="grid grid-cols-[repeat(auto-fill,minmax(min(240px,100%),1fr))] gap-x-6 border-t border-line">
        {props.needed.map((one) => {
          const [name, page] = describe(one)
          const about = mixed && one.kind !== 'overall' && one.kind !== 'holistic' ? `${t.texts.kinds[one.kind]}, ` : ''
          const state = <span className="block text-[13px] text-quiet">{about}{one.outdated ? t.texts.isOutdated : t.texts.isMissing}</span>
          const row = 'block min-h-11 content-center py-1.5 break-words'
          return (
            <li key={`${one.kind} ${one.key}`} className="border-b border-line">
              {/* The summary is right above this list on the overview. */}
              {one.kind === 'overall' && screen === 'overview' ? (
                <span className={row}><span className="font-medium">{name}</span>{state}</span>
              ) : (
                <Link to={to(page)} className={`${row} hover:bg-surface`}><span className="font-medium text-accent">{name}</span>{state}</Link>
              )}
            </li>
          )
        })}
      </ul>
    </details>
  )
}
