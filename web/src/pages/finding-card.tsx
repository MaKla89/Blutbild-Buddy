import type { Finding } from '../api'
import { useWords } from '../i18n'
import { AiMark } from '../values'

export function useFollowUp() {
  const { t, date } = useWords()
  return (one: Finding) =>
    one.follow_up === 'none' ? t.findings.nothing
    : one.due ? t.findings.dueOn[one.follow_up](date(one.due))
    : t.findings.states[one.follow_up]
}

/** A finding with its original wording. */
export function FindingCard(props: { finding: Finding }) {
  const { date } = useWords()
  const followUp = useFollowUp()
  const { finding } = props
  return (
    <div className="border-b border-line py-2.5">
      <strong className="font-semibold">{finding.title}</strong> {finding.ai && <AiMark />}
      <span className="block text-[13px] text-quiet">{date(finding.date)}</span>
      {finding.quote && finding.quote !== finding.title && (
        <q className="mt-1.5 block max-w-[60ch] break-words">{finding.quote}</q>
      )}
      <span className="mt-1.5 block font-medium">{followUp(finding)}</span>
    </div>
  )
}
