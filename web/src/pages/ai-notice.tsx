import { put } from '../api'
import { usePerson } from '../data'
import { useWords } from '../i18n'
import { Button, LinkButton, Message, useAction } from '../ui'

/** For a result or a finding that only an AI review has checked. */
export function AiNotice(props: { path: string; onDone: () => Promise<unknown> }) {
  const { t } = useWords()
  const { canEdit } = usePerson()
  const { busy, error, run } = useAction()
  return (
    <div className="my-3 rounded-lg border border-ai bg-ai-bg px-4 py-2.5">
      <p className="font-medium text-ai">{canEdit ? t.review.ai.unconfirmed : t.review.ai.unconfirmedView}</p>
      <Message text={error} />
      {canEdit && (
        <Button className="mt-2" disabled={busy} onClick={() => run(async () => { await put(`${props.path}/confirm`, {}); await props.onDone() })}>
          {t.review.ai.right}
        </Button>
      )}
    </div>
  )
}

/** The way to the list of everything that only the AI has read. */
export function AiToReview(props: { className?: string }) {
  const { t } = useWords()
  const { canEdit, everything, to } = usePerson()
  const count = [...everything.results, ...everything.findings].filter((one) => one.ai).length
  if (!canEdit || !count) return null
  return (
    <section className={`flex flex-wrap items-center justify-between gap-x-6 gap-y-2 rounded-lg border border-ai bg-ai-bg px-4 py-2.5 ${props.className ?? ''}`}>
      <p className="font-medium text-ai">{t.aiList.waiting(count)}</p>
      <LinkButton look="normal" className="bg-bg" to={to('results/ai')}>{t.aiList.title}</LinkButton>
    </section>
  )
}
