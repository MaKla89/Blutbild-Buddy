import { put } from '../api'
import { usePerson } from '../data'
import { useWords } from '../i18n'
import { Button, Message, useAction } from '../ui'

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
