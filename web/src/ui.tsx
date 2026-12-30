import { Dialog as BaseDialog } from '@base-ui/react/dialog'
import {
  type ComponentProps, type ReactNode, type SubmitEvent, useEffect, useId, useRef, useState,
  useSyncExternalStore,
} from 'react'
import { Link, type LinkProps } from 'react-router'
import { Refusal } from './api'
import { useWords } from './i18n'

const LOOKS = {
  primary: 'bg-text px-[18px] font-semibold text-bg',
  normal: 'border border-edge px-3.5',
  danger: 'border border-edge px-3.5 text-bad',
  link: 'font-medium text-accent',
  /** Deletes something, in a list or beside links. */
  remove: 'font-medium text-bad',
}

export function Button(props: ComponentProps<'button'> & { look?: keyof typeof LOOKS }) {
  const { look = 'normal', className = '', ...rest } = props
  return (
    <button
      type="button"
      {...rest}
      className={`inline-flex min-h-11 items-center rounded-md text-left disabled:cursor-default disabled:opacity-50 ${LOOKS[look]} ${className}`}
    />
  )
}

/** Goes to another page, so it is a real link. */
export function LinkButton(props: LinkProps & { look?: keyof typeof LOOKS }) {
  const { look = 'link', className = '', ...rest } = props
  return <Link {...rest} className={`inline-flex min-h-11 items-center rounded-md ${LOOKS[look]} ${className}`} />
}

/** The views of one screen, below its title. */
export function SubTabs(props: {
  label: string
  tabs: { to: string; name: string; open: boolean; count?: number }[]
}) {
  return (
    <nav aria-label={props.label} className="mt-3 flex flex-wrap gap-x-6 border-b border-line text-quiet max-sm:gap-x-4.5">
      {props.tabs.map((one) => (
        <Link
          key={one.to}
          to={one.to}
          aria-current={one.open ? 'page' : undefined}
          className={`flex min-h-11 shrink-0 items-center gap-1.5 ${one.open ? 'font-semibold text-text shadow-[inset_0_-2px_var(--ac)]' : 'hover:text-text'}`}
        >
          {one.name}
          {Boolean(one.count) && (
            <span className="rounded-full border border-edge px-2 text-[13px] font-normal">{one.count}</span>
          )}
        </Link>
      ))}
    </nav>
  )
}

/** A few options side by side, one of them chosen. */
export function Choices<T extends string>(props: {
  label: string
  value: T
  options: (readonly [T, string])[]
  onPick: (value: T) => void
}) {
  return (
    <div role="group" aria-label={props.label} className="mb-3 flex flex-wrap gap-2">
      {props.options.map(([one, name]) => (
        <button
          key={one}
          type="button"
          aria-pressed={props.value === one}
          onClick={() => props.onPick(one)}
          className={`min-h-11 rounded-full border px-3.5 ${props.value === one ? 'border-text bg-surface font-semibold' : 'border-line'}`}
        >
          {name}
        </button>
      ))}
    </div>
  )
}

/** Whether the window is at least this wide, in rem. */
export function useWide(rem = 64) {
  const query = `(min-width: ${rem}rem)`
  return useSyncExternalStore(
    (changed) => {
      const media = matchMedia(query)
      media.addEventListener('change', changed)
      return () => media.removeEventListener('change', changed)
    },
    () => matchMedia(query).matches,
  )
}

type FieldProps = { label: string; help?: string; error?: string; className?: string }

/** Connects label, help and error with the control inside. */
export function Field(
  props: FieldProps & {
    children: (link: { id: string; 'aria-describedby'?: string; 'aria-invalid'?: true }) => ReactNode
  },
) {
  const id = useId()
  const note = props.error ?? props.help
  return (
    <div className={`min-w-0 ${props.className ?? ''}`}>
      <label htmlFor={id} className="mb-1 block text-[13px] text-quiet">
        {props.label}
      </label>
      {props.children({
        id,
        'aria-describedby': note ? `${id}-note` : undefined,
        'aria-invalid': props.error ? true : undefined,
      })}
      {note && (
        <p id={`${id}-note`} className={`mt-1 text-[13px] ${props.error ? 'text-bad' : 'text-quiet'}`}>
          {note}
        </p>
      )}
    </div>
  )
}

export function TextField(props: FieldProps & Omit<ComponentProps<'input'>, 'id'>) {
  const { label, help, error, className, ...input } = props
  return (
    <Field label={label} help={help} error={error} className={className}>
      {(link) => <input {...input} {...link} className="field" />}
    </Field>
  )
}

export function SelectField<T extends string>(
  props: FieldProps & {
    value: T
    onPick: (value: T) => void
    options: readonly (readonly [T, string])[]
    disabled?: boolean
    required?: boolean
  },
) {
  return (
    <Field {...props}>
      {(link) => (
        <select
          {...link}
          className="field"
          required={props.required}
          value={props.value}
          disabled={props.disabled}
          onChange={(event) => props.onPick(event.target.value as T)}
        >
          {props.options.map(([value, name]) => (
            <option key={value} value={value}>
              {name}
            </option>
          ))}
        </select>
      )}
    </Field>
  )
}

export function Message(props: { text?: string | null; good?: boolean }) {
  // Always in the page, so that screen readers notice a new text.
  return (
    <p
      role={props.good ? 'status' : 'alert'}
      className={props.text ? `text-[14px] ${props.good ? 'text-quiet' : 'text-bad'}` : 'sr-only'}
    >
      {props.text}
    </p>
  )
}

export function Notice(props: { children: ReactNode; className?: string }) {
  return (
    <div className={`rounded-lg bg-surface px-4 py-3 ${props.className ?? ''}`}>{props.children}</div>
  )
}

/** A page of a file. It scrolls in its frame, and can be enlarged. */
export function PagePicture(props: { source: string; label: string; alt: string }) {
  const { t } = useWords()
  const [large, setLarge] = useState(false)
  return (
    <>
      <div tabIndex={0} role="region" aria-label={props.label} className="max-h-[45dvh] overflow-auto rounded bg-white outline-offset-2 focus-visible:outline-2 focus-visible:outline-accent lg:max-h-[78dvh]">
        <img src={props.source} alt={props.alt} className={`block h-auto ${large ? 'w-[200%] max-w-none' : 'w-full'}`} />
      </div>
      <Button look="link" aria-pressed={large} onClick={() => setLarge(!large)}>{large ? t.review.smaller : t.review.larger}</Button>
    </>
  )
}

/** Runs one request at a time and keeps its error. */
export function useAction() {
  const { problem } = useWords()
  const [code, setCode] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const running = useRef(false)
  async function run(action: () => Promise<unknown>): Promise<boolean> {
    if (running.current) return false
    running.current = true
    setBusy(true)
    setError(null)
    setCode(null)
    try {
      await action()
      return true
    } catch (caught) {
      setError(problem(caught))
      setCode(caught instanceof Refusal ? caught.code : null)
      return false
    } finally {
      running.current = false
      setBusy(false)
    }
  }
  return { busy, error, code, setError, run }
}

export const onSubmit = (call: () => void) => (event: SubmitEvent) => {
  event.preventDefault()
  call()
}

/** A dialog with a form: title, content, cancel and one main button. */
export function FormDialog(props: {
  open: boolean
  onClose: () => void
  title: string
  text?: string
  button: string
  danger?: boolean
  busy: boolean
  error: string | null
  onSubmit: () => void
  children?: ReactNode
}) {
  const { t } = useWords()
  return (
    <Modal open={props.open} onClose={props.onClose} title={props.title} text={props.text}>
      <form onSubmit={onSubmit(props.onSubmit)} className="mt-4 grid gap-3.5">
        {props.children}
        <Message text={props.error} />
        <div className="mt-1 flex flex-wrap justify-end gap-2.5">
          <Button onClick={props.onClose}>{t.common.cancel}</Button>
          <Button type="submit" look={props.danger ? 'danger' : 'primary'} disabled={props.busy}>
            {props.button}
          </Button>
        </div>
      </form>
    </Modal>
  )
}

export function Modal(props: {
  open: boolean
  onClose: () => void
  title: string
  text?: string
  children: ReactNode
}) {
  return (
    <BaseDialog.Root open={props.open} onOpenChange={(open) => !open && props.onClose()}>
      <BaseDialog.Portal>
        <BaseDialog.Backdrop className="fixed inset-0 bg-black/60" />
        <BaseDialog.Popup className="fixed top-1/2 left-1/2 max-h-[90dvh] w-[min(480px,calc(100vw-32px))] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-xl border border-line bg-bg p-6">
          <BaseDialog.Title className="text-xl leading-tight font-semibold tracking-tight">
            {props.title}
          </BaseDialog.Title>
          {props.text && (
            <BaseDialog.Description className="mt-2 text-quiet">{props.text}</BaseDialog.Description>
          )}
          {props.children}
        </BaseDialog.Popup>
      </BaseDialog.Portal>
    </BaseDialog.Root>
  )
}

let first = true

/** Heading of a page. Sets the title and tells screen readers that the page changed. */
export function PageTitle(props: { children: string; small?: boolean }) {
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    document.title = `${props.children} · Blutbild-Buddy`
  }, [props.children])
  useEffect(() => {
    if (!first) heading.current?.focus({ preventScroll: true })
    first = false
  }, [])
  return (
    <h1
      ref={heading}
      tabIndex={-1}
      className={
        props.small
          ? 'text-2xl leading-tight font-semibold tracking-tight'
          : 'text-[clamp(28px,3vw,36px)] leading-[1.1] font-semibold tracking-[-0.03em] text-balance'
      }
    >
      {props.children}
    </h1>
  )
}

export function Section(props: { title: string; children: ReactNode }) {
  return (
    <section>
      <h2 className="mt-7 mb-2 text-[17px] font-semibold">{props.title}</h2>
      {props.children}
    </section>
  )
}

/** One line of a list: text on the left, controls on the right. */
export function Row(props: { title: ReactNode; detail?: ReactNode; children?: ReactNode }) {
  return (
    <li className="flex min-h-14 flex-wrap items-center justify-between gap-x-5 gap-y-1.5 border-b border-line py-2">
      <span className="min-w-0 flex-[1_1_200px] break-words">
        {props.title}
        {props.detail && <span className="block text-[13px] text-quiet">{props.detail}</span>}
      </span>
      {props.children && <span className="flex flex-wrap items-center gap-x-4">{props.children}</span>}
    </li>
  )
}

/** Shows a link once, with a button that also works without HTTPS. */
export function CopyLink(props: { link: string }) {
  const { t } = useWords()
  const input = useRef<HTMLInputElement>(null)
  const [copied, setCopied] = useState(false)
  async function copy() {
    let done = false
    try {
      await navigator.clipboard.writeText(props.link)
      done = true
    } catch {
      // Browsers offer the clipboard only over HTTPS. This older way still works.
      input.current?.select()
      done = document.execCommand('copy')
    }
    setCopied(done)
  }
  return (
    <div className="mt-4 grid gap-3">
      <Field label={t.users.linkLabel}>
        {(link) => (
          <input
            {...link}
            ref={input}
            readOnly
            value={props.link}
            className="field"
            onFocus={(event) => event.target.select()}
          />
        )}
      </Field>
      <div className="flex items-center gap-4">
        <Button look="primary" onClick={copy}>
          {t.common.copy}
        </Button>
        <Message good text={copied ? t.common.copied : null} />
      </div>
    </div>
  )
}
