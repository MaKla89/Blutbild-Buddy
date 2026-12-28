/** Texts of the language model that name the results and findings behind them. */
import { Link } from 'react-router'
import { usePerson } from './data'
import { useWords } from './i18n'
import { Dot, trendPage, useValues } from './values'

const GENERAL = /\{[^{}\n]+\}/

/** [1] leads to the first source, and {below 30} is general knowledge, not a value of the person. */
export function Cited(props: { text: string; className?: string }) {
  return (
    <div className={`grid gap-2.5 break-words ${props.className ?? ''}`}>
      {props.text.split(/\n+/).filter(Boolean).map((line, index) => (
        <p key={index}>
          {line.split(/(\[\d+(?:, ?\d+)*\]|\{[^{}\n]+\})/).map((part, place) =>
            place % 2 === 0 ? part
              : part.startsWith('{') ? <span key={place} className="text-quiet">({part.slice(1, -1)}*)</span>
                : <sup key={place} className="px-0.5 text-[11px] text-quiet">{part}</sup>,
          )}
        </p>
      ))}
    </div>
  )
}

/** What the asterisk means, if one of the texts has any. */
export function GeneralNote(props: { texts: string[] }) {
  const { t } = useWords()
  if (!props.texts.some((one) => GENERAL.test(one))) return null
  return <p className="mt-2.5 text-[13px] text-quiet">{t.assistant.general}</p>
}

/** The results and findings that [1], [2] and so on stand for. */
export function Sources(props: { ids: string[]; label: string; open?: boolean }) {
  const { t, date } = useWords()
  const { canEdit, everything, to } = usePerson()
  const values = useValues()
  if (!props.ids.length) return null
  const link = 'inline-flex min-h-11 items-center font-medium text-accent'
  return (
    <details className="mt-2.5 border-t border-line" open={props.open ?? props.ids.length <= 4}>
      <summary className="min-h-11 cursor-pointer content-center text-[13px] text-quiet">{props.label}</summary>
      <ol>
        {props.ids.map((id, index) => {
          const one = everything.results.find((result) => result.id === id)
          const finding = everything.findings.find((found) => `finding:${found.id}` === id)
          return (
            <li key={id} className="flex min-h-11 flex-wrap items-center gap-x-3 border-b border-line py-1">
              <span className="text-[13px] text-quiet">[{index + 1}]</span>
              {one ? (
                <>
                  <span className="min-w-0 flex-1 break-words">
                    {values.name(one)}
                    <span className="flex items-center gap-1.5 text-[13px] text-quiet"><Dot one={one} />{values.status(one)}, {values.when(one)}</span>
                  </span>
                  <Link to={to(one.average ? trendPage(one) : `results?value=${one.id}`)} className={link}>{values.withUnit(one)}</Link>
                  {canEdit && !one.average && (
                    <Link to={to(`results?value=${one.id}`)} aria-label={`${t.assistant.edit}: ${values.name(one)}, ${values.when(one)}`} className={link}>{t.assistant.edit}</Link>
                  )}
                </>
              ) : finding ? (
                <>
                  <span className="min-w-0 flex-1 break-words">
                    {finding.title}
                    <span className="block text-[13px] text-quiet">{t.assistant.finding}, {date(finding.date)}</span>
                  </span>
                  <Link to={to(`results/findings/${finding.id}`)} aria-label={t.assistant.openFinding(finding.title)} className={link}>{t.assistant.open}</Link>
                </>
              ) : <span className="text-quiet">{/^(average|glucose):/.test(id) ? t.pressure.newer : t.assistant.gone}</span>}
            </li>
          )
        })}
      </ol>
    </details>
  )
}
