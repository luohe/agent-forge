'use client'

import { Button } from '@langgenius/dify-ui/button'
import { useTranslation } from 'react-i18next'
import { PUBLIC_API_PREFIX } from '@/config'
import { getPurifyHref } from '@/utils'

type JdSsoAuthProps = {
  appCode?: string | null
  redirectUrl?: string | null
  disabled?: boolean
}

/**
 * WebApp 京东统一 SSO 登录入口。/api/sso/login(web 命名空间)自身 302,
 * 整页跳转即可,不引入 loading state。
 */
export default function JdSsoAuth(props: JdSsoAuthProps) {
  const { t } = useTranslation()

  const params = new URLSearchParams()
  if (props.appCode) params.set('app_code', props.appCode)
  if (props.redirectUrl) params.set('redirect_url', props.redirectUrl)

  const url = getPurifyHref(`${PUBLIC_API_PREFIX}/sso/login`)
  const query = params.toString()
  const href = query ? `${url}?${query}` : url

  return (
    <div className="w-full">
      <a href={href}>
        <Button disabled={props.disabled} className="w-full">
          <>
            <span aria-hidden className="i-ri-door-lock-line mr-2 size-5" />
            <span className="truncate leading-normal">
              {t(($) => $.withJdSso, { ns: 'login' })}
            </span>
          </>
        </Button>
      </a>
    </div>
  )
}
