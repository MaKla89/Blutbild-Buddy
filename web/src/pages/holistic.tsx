import { usePerson } from '../data'
import { Cited, GeneralNote, Sources } from '../cited'
import { useWords } from '../i18n'
import { ModelText } from '../texts'
import { LinkButton, Notice } from '../ui'

/** What everything together could mean. Ideas of the language model, apart from the fixed rules. */
export function Holistic() {
  const { t } = useWords()
  const { everything, text, to } = usePerson()
  const h = t.holistic
  const saved = text('holistic', '')
  const { summary = '', connections = [], missing = '', behind = [] } = saved?.content ?? {}
  const act = everything.risks.filter((one) => one.urgency === 'act').length
  if (!everything.results.length && !everything.findings.length)
    return <p className="mt-6 max-w-[72ch] text-quiet">{h.empty}</p>
  return (
    <>
      <p className="mt-4 max-w-[72ch] text-quiet">{h.intro}</p>
      {act > 0 && (
        <Notice className="mt-4 flex flex-wrap items-center justify-between gap-x-6 border border-bad">
          <p>{h.act}</p>
          <LinkButton to={to('risks')}>{t.overview.risks(everything.risks.length, act)}</LinkButton>
        </Notice>
      )}
      {saved && (
        <div className="mt-6">
          <h2 className="font-semibold">{h.summary}</h2>
          <Cited text={summary} className="mt-1 max-w-[72ch] text-base leading-[1.55]" />
          <h2 className="mt-7 font-semibold">{connections.length ? h.found(connections.length) : h.nothing}</h2>
          <p className="max-w-[72ch] text-[13px] text-quiet">{connections.length ? h.ideas : h.nothingText}</p>
          <ol className="mt-3 grid grid-cols-[repeat(auto-fit,minmax(min(420px,100%),1fr))] items-start gap-4">
            {connections.map((one, index) => (
              <li key={index} className="rounded-lg bg-surface px-4.5 py-4">
                <h3 className="text-lg leading-tight font-semibold break-words">{one.title}</h3>
                <p className="mt-1 text-[13px] text-quiet">{h.certainty[one.certainty]}</p>
                <Cited text={one.explanation} className="mt-2" />
                {(['fits', 'against', 'clarify'] as const).map((part) => (
                  <div key={part} className="mt-3">
                    <h4 className="font-semibold">{h[part]}</h4>
                    <Cited text={one[part]} />
                  </div>
                ))}
              </li>
            ))}
          </ol>
          {missing && (
            <>
              <h2 className="mt-7 font-semibold">{h.missing}</h2>
              <Cited text={missing} className="mt-1 max-w-[72ch]" />
            </>
          )}
          {connections.length > 0 && !saved.outdated && (
            <div className="mt-5 flex flex-wrap items-center gap-x-4">
              <p className="max-w-[72ch]">{h.chat}</p>
              <LinkButton to={to('assistant')}>{h.toChat}</LinkButton>
            </div>
          )}
          <GeneralNote texts={[summary, missing, ...connections.flatMap((one) => [one.explanation, one.fits, one.against, one.clarify])]} />
          <div className="max-w-[72ch]"><Sources ids={behind} label={h.sources(behind.length)} /></div>
        </div>
      )}
      <div className="mt-4 max-w-[72ch]">
        <ModelText kind="holistic" textKey="" name={h.title} saved={saved} start={h.start} />
      </div>
    </>
  )
}
