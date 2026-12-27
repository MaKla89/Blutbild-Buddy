import { PageTitle } from '../ui'

export function SettingsTitle(props: { title: string; intro: string }) {
  return (
    <>
      <PageTitle small>{props.title}</PageTitle>
      <p className="mt-1.5 mb-5 max-w-[64ch] text-quiet">{props.intro}</p>
    </>
  )
}
