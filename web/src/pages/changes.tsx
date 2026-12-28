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
  clarified?: { date: string; note: string; by: string } | null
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

const renamed = ({ before, after }: Pick<Change, 'before' | 'after'>) =>
  before !== null && after !== null && printed(before) === printed(after) &&
  (before.marker_id !== after.marker_id || before.name !== after.name)

/** All values of a name were assigned at once, or all copies left out: one line, and undone at once. */
function together(changes: Change[]): Change[][] {
  const about = (one: Change) =>
    one.kind === 'result' && renamed(one)
      ? [one.by, one.at.slice(0, 16), one.before!.marker_id, one.before!.name, one.after!.marker_id, one.after!.name].join('|')
      : one.kind === 'result' && one.before?.used && one.after?.used === false
        ? ['out', one.by, one.at.slice(0, 16)].join('|')
        : `${one.id}`
  const groups: Change[][] = []
  for (const one of changes) {
    const last = groups.at(-1)
    if (last && about(last[0]!) === about(one)) last.push(one)
    else groups.push([one])
  }
  return groups
}

/** What was changed by hand, newest first. Only the newest change of an entry can be undone. */
export function ChangeList(props: {
  changes: Change[]
  busy: boolean
  onUndo: (ids: number[]) => void
  named?: boolean
}) {
  const { t, dateTime, day } = useWords()
  const { knowledge, canEdit } = usePerson()
  const seen = new Set<string>()
  function sentence({ kind, before, after, item_id }: Change, named = props.named): string {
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
      : renamed({ before, after }) ? words.marker(knowledge.marker(before.marker_id ?? null, before.name), knowledge.marker(after.marker_id ?? null, after.name))
      : (before.clarified?.date !== after.clarified?.date || before.clarified?.note !== after.clarified?.note)
        ? (after.clarified ? words.clarified : words.notClarified)
      : words.edited
    return named ? `${name}: ${what}` : what
  }
  return (
    <ul>
      {(props.named ? together(props.changes) : props.changes.map((one) => [one])).map((group) => {
        const one = group[0]!
        const keys = group.map((each) => `${each.kind} ${each.item_id}`)
        const newest = keys.every((key) => !seen.has(key))
        keys.forEach((key) => seen.add(key))
        const text = group.length > 1 ? `${sentence(one, false)}, ${t.changes.many(group.length)}` : sentence(one)
        return (
          <li key={one.id} className="flex min-h-12 items-center justify-between gap-4 border-b border-line py-2">
            <span className="min-w-0 break-words">
              {text}
              <span className="block text-[13px] text-quiet">{t.changes.by(one.by, dateTime(one.at))}</span>
            </span>
            {canEdit && newest && (
              <Button look="link" disabled={props.busy} aria-label={`${t.changes.undo}: ${text}`} onClick={() => props.onUndo(group.map((each) => each.id))}>
                {t.changes.undo}
              </Button>
            )}
          </li>
        )
      })}
    </ul>
  )
}
