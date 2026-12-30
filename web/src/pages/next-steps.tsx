import { Link } from 'react-router'
import { usePerson } from '../data'
import { useWords } from '../i18n'
import { StateIcon } from '../values'
import { useCheck } from './check'
import { useRecheck } from './recheck'

/** What a person can do now, the most urgent first. */
export function NextSteps() {
  const { t } = useWords()
  const { everything, reports, canEdit, to } = usePerson()
  const check = useCheck().open.length
  const compared = useRecheck().data?.items.length ?? 0
  const { risks } = everything
  const act = risks.filter((one) => one.urgency === 'act').length
  const waiting = reports.filter((one) => one.state === 'review' && !one.task)
  const finished = waiting.filter((one) => one.open === 0 && !one.live)
  const review = waiting.filter((one) => one.open > 0 || one.live)
  const fromHome = reports.filter((one) => one.state === 'home' && !one.task)
  const reading = reports.filter((one) => one.task).length
  const byAi = [...everything.results, ...everything.findings].filter((one) => one.ai).length
  // With only one, the way leads right to it.
  const page = (all: typeof reports) => (all.length === 1 ? `reports/${all[0]!.id}` : 'reports')
  const lookAt = [t.overview.risks(risks.length, act), 'risks'] as const
  const steps = [
    act > 0 && lookAt,
    ...(canEdit ? [
      finished.length > 0 && [t.overview.notImported(finished.length), page(finished)] as const,
      review.length > 0 && [t.overview.review(review.length), page(review)] as const,
      fromHome.length > 0 && [t.overview.fromHome(fromHome.length), page(fromHome)] as const,
      compared > 0 && [t.recheck.found(compared), 'results/compared'] as const,
      check > 0 && [t.overview.check(check), 'results/check'] as const,
      byAi > 0 && [t.aiList.waiting(byAi), 'results/ai'] as const,
    ] : []),
    act === 0 && lookAt,
  ].filter((one) => one !== false)
  return (
    <section aria-labelledby="next-steps" className="mt-4">
      <h2 id="next-steps" className="border-b border-edge pb-1.5 font-semibold">{t.overview.next}</h2>
      <ul>
        {steps.map((one) => (
          <li key={one[1]} className="border-b border-line">
            <Link to={to(one[1])} className="flex min-h-11 items-center gap-2.5 px-2 py-1.5 font-medium text-accent hover:bg-surface">
              {one === lookAt && act > 0 && <StateIcon state="notable" size={18} />}
              <span className="min-w-0 flex-1 break-words">{one[0]}</span>
              <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true" className="shrink-0">
                <path d="M3 1.500 6.500 5 3 8.500" fill="none" stroke="currentColor" strokeWidth="1.600" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </Link>
          </li>
        ))}
      </ul>
      {reading > 0 && <p className="mt-2 px-2 text-[13px] text-quiet">{t.overview.reading(reading)}</p>}
    </section>
  )
}
