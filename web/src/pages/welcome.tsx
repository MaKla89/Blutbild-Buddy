import { useNavigate } from 'react-router'
import { post } from '../api'
import { useWords } from '../i18n'
import { useSignedIn } from '../session'
import { PageTitle } from '../ui'
import { ProfileForm } from './people'

export function WelcomePage() {
  const { t } = useWords()
  const { reload } = useSignedIn()
  const navigate = useNavigate()
  return (
    <div className="max-w-[720px]">
      <PageTitle>{t.welcome.title}</PageTitle>
      <p className="mt-2.5 mb-6 max-w-[68ch] text-quiet">{t.welcome.text}</p>
      <ProfileForm
        button={t.nav.addPerson}
        save={async (profile) => {
          const { id } = await post<{ id: string }>('/people', profile)
          await reload()
          navigate(`/p/${id}/overview`)
        }}
      />
    </div>
  )
}
