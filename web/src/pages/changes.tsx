import { type FollowUp } from '../api'
import { usePerson } from '../data'
import { useWords } from '../i18n'
import { Button } from '../ui'

type Snapshot = {
  marker_id?: string | null
  name?: string
  title?: string
  date?: string
  used?: boolean
  corrected?: boolean
  printed?: { value: string; unit: string; range: string } | string
  unit?: string | null
  follow_up?: FollowUp
}
export type Change = {
  id: number
  kind: 'result' | 'finding' | 'range'
  item_id: string
  at: string
  by: string
  before: Snapshot | null
  after: Snapshot | null
}

const printed = (one: Snapshot) =>
  typeof one.printed === 'object'
    ? [one.printed.value, one.printed.unit].filter(Boolean).join(' ')
    : [one.printed, one.unit].filter(Boolean).join(' ')

/** What was changed by hand, newest first. Only the newest change of an entry can be undone. */
export function ChangeList(props: {
  changes: Change[]
  busy: boolean
  onUndo: (id: number) => void
  named?: boolean
}) {
  const { t, dateTime, day } = useWords()
  const { knowledge, canEdit } = usePerson()
  const seen = new Set<string>()
  function sentence({ kind, before, after, item_id }: Change): string {
    const words = t.changes
    const one = (after ?? before)!
    const name =
      kind === 'range' ? knowledge.marker(item_id)
      : kind === 'finding' ? (one.title ?? '')
      : `${knowledge.marker(one.marker_id ?? null, one.name)}, ${one.date ? day(one.date) : ''}`
    const what =
      kind === 'range' ? (after ? words.rangeSet(printed(after)) : words.rangeRemoved)
      : !before ? words.added
      : !after ? words.deleted
      : before.used !== after.used ? (after.used ? words.usedAgain : words.leftOut)
      : kind === 'result' && printed(before) !== printed(after) ? words.changed(printed(before), printed(after))
      : before.marker_id !== after.marker_id ? words.marker(knowledge.marker(before.marker_id ?? null, before.name), knowledge.marker(after.marker_id ?? null, after.name))
      : words.edited
    return props.named ? `${name}: ${what}` : what
  }
  return (
    <ul>
      {props.changes.map((one) => {
        const key = `${one.kind} ${one.item_id}`
        const newest = !seen.has(key)
        seen.add(key)
        return (
          <li key={one.id} className="flex min-h-12 items-center justify-between gap-4 border-b border-line py-2">
            <span className="min-w-0 break-words">
              {sentence(one)}
              <span className="block text-[13px] text-quiet">{t.changes.by(one.by, dateTime(one.at))}</span>
            </span>
            {canEdit && newest && (
              <Button look="link" disabled={props.busy} aria-label={`${t.changes.undo}: ${sentence(one)}`} onClick={() => props.onUndo(one.id)}>
                {t.changes.undo}
              </Button>
            )}
          </li>
        )
      })}
    </ul>
  )
}
