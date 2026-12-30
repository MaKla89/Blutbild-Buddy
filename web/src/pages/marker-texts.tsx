import { useState } from 'react'
import type { SavedText } from '../api'
import { useLoad, usePerson, useTasks } from '../data'
import { useWords } from '../i18n'
import { useSignedIn } from '../session'
import { ModelText } from '../texts'

/** All explanations in this language. While new ones are loaded, the old ones stay. */
export function useExplanations(): SavedText[] {
  const { language } = useWords()
  const { ended } = useTasks()
  const { data } = useLoad<SavedText[]>(`/explanations?language=${language}&v=${ended}`)
  const [last, setLast] = useState<SavedText[]>([])
  if (data && data !== last) setLast(data)
  return last
}

/** What the markers are, and what the results of this person mean. */
export function MarkerTexts(props: { markers: string[]; empty?: string }) {
  const { t } = useWords()
  const { me } = useSignedIn()
  const { everything, knowledge, person, text } = usePerson()
  const explanations = useExplanations()
  const judged = props.markers.filter((id) => everything.results.some((one) => one.used && one.marker_id === id))
  const box = 'rounded-lg bg-surface px-5 py-4.5'
  const columns = (ids: string[], kind: 'explanation' | 'interpretation') => (
    <div className="flex flex-wrap items-start gap-x-8 gap-y-5">
      {ids.map((id) => {
        const name = knowledge.marker(id)
        const saved = kind === 'explanation' ? explanations.find((one) => one.key === id) : text(kind, id)
        return (
          <section key={id} className="min-w-0 flex-[1_1_280px]">
            {props.markers.length > 1 && <h3 className="mb-2 font-semibold">{name}</h3>}
            <ModelText kind={kind} textKey={id} name={name} saved={saved} locked={kind === 'explanation' && saved && !me.is_admin} large />
          </section>
        )
      })}
    </div>
  )
  return (
    <div className="@container">
      {/* One marker needs little width, so both texts fit beside each other on a wide screen. */}
      <div className={`mt-3 grid items-start gap-5 *:min-w-0 ${props.markers.length === 1 ? '@min-[70rem]:grid-cols-2' : ''}`}>
      <section className={box}>
        <h2 className="text-[17px] font-semibold">{props.markers.length > 1 ? t.trends.whatAre : t.trends.whatIs}</h2>
        <p className="mb-2 text-[13px] text-quiet">{t.trends.whatIsNote}</p>
        {columns(props.markers, 'explanation')}
      </section>
      <section className={box}>
        <h2 className="text-[17px] font-semibold">{t.trends.meaning}</h2>
        <p className="mb-2 text-[13px] text-quiet">{t.trends.meaningNote(person.name)}</p>
        {judged.length > 0 ? columns(judged, 'interpretation')
          : <p className="max-w-[72ch] text-[13px] text-quiet">{props.empty}</p>}
      </section>
      </div>
      <p className="mt-3 text-[13px] text-quiet">{t.trends.mayBeWrong}</p>
    </div>
  )
}
