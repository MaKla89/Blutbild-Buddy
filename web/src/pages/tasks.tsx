import { isActive, post, type Task } from '../api'
import { useLoad, useTasks } from '../data'
import { reason, useWords } from '../i18n'
import { Button, Message, Row, Section, useAction } from '../ui'
import { SettingsTitle } from './settings-title'

export function TasksPage() {
  const { t, dateTime } = useWords()
  const { ended, refresh, tasks } = useTasks()
  // Loaded again whenever something of the own account moves.
  const stamp = `${ended}${tasks.map((one) => one.state[0]).join('')}`
  const { data, reload } = useLoad<Task[]>(`/admin/tasks?v=${stamp}`)
  const { busy, error, run } = useAction()
  const act = (path: string) => run(async () => { await post(path); await Promise.all([reload(), refresh()]) })
  const running = (data ?? []).filter(isActive)
  const done = (data ?? []).filter((one) => !isActive(one))
  const title = (one: Task) => t.tasks.kinds[one.kind](one.total ?? 0)
  return (
    <>
      <SettingsTitle title={t.settings.tasks} intro={t.tasks.intro} />
      <div className="flex flex-wrap gap-x-5">
        <Button look="link" disabled={busy} onClick={() => run(reload)}>{t.tasks.refresh}</Button>
        {running.some((one) => one.state === 'no_model') && (
          <Button look="link" disabled={busy} onClick={() => act('/tasks/try')}>{t.tasks.tryNow}</Button>
        )}
      </div>
      <Message text={error} />
      {data && !running.length && <p className="text-quiet">{t.tasks.nothing}</p>}
      <ul>
        {running.map((one) => (
          <Row
            key={one.id}
            title={title(one)}
            detail={[
              one.account, t.tasks.states[one.state],
              one.state === 'running' && one.total ? t.tasks.progress(one.done, one.total) : '',
              one.state === 'no_model' && one.error ? reason(t, one.error) : '',
              one.next_try_at ? t.tasks.nextTry(dateTime(one.next_try_at)) : '',
            ].filter(Boolean).join(' · ')}
          >
            <Button look="link" disabled={busy || one.stop} onClick={() => act(`/tasks/${one.id}/stop`)}>{one.stop ? t.tasks.stopping : t.tasks.stop}</Button>
          </Row>
        ))}
      </ul>
      {done.length > 0 && (
        <Section title={t.tasks.finished}>
          <ul>
            {done.map((one) => (
              <Row key={one.id} title={title(one)} detail={[one.account, one.finished_at && dateTime(one.finished_at), t.tasks.states[one.state], one.state === 'failed' && one.error ? reason(t, one.error) : ''].filter(Boolean).join(' · ')} />
            ))}
          </ul>
        </Section>
      )}
    </>
  )
}
