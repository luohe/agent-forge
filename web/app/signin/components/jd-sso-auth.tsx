'use client'

import { Button } from '@langgenius/dify-ui/button'
import { RiDoorLockLine } from '@remixicon/react'
import { useTranslation } from 'react-i18next'
import { API_PREFIX } from '@/config'
import { useLocale } from '@/context/i18n'
import { useSearchParams } from '@/next/navigation'
import { getPurifyHref } from '@/utils'
import { getBrowserTimezone } from '@/utils/timezone'

type JdSsoAuthProps = {
  disabled?: boolean
}

/**
 * 京东统一 SSO 登录入口。后端 /sso/login 直接吃透传 query 并自身 302,
 * 因此这里复用 SocialAuth 的整页跳转形态,不引入 loading state。
 */
export default function JdSsoAuth(props: JdSsoAuthProps) {
  const { t } = useTranslation()
  const searchParams = useSearchParams()
  const locale = useLocale()

  const params = new URLSearchParams(searchParams.toString())
  const timezone = getBrowserTimezone()
  if (timezone) params.set('timezone', timezone)
  params.set('language', locale)

  // 与 SocialAuth.getOAuthLink 保持同一拼装次序:getPurifyHref 只包裹不含 query 的
  // base URL,query 在 escape 之外拼接 — 否则 lodash escape 会把 `&` 变成字面 `&amp;`,
  // 后端会把 `amp;language` 当成另一个 key,丢失 language。
  const url = getPurifyHref(`${API_PREFIX}/sso/login`)
  const query = params.toString()
  const href = query ? `${url}?${query}` : url

  return (
    <div className="w-full">
      <a href={href}>
        <Button disabled={props.disabled} className="w-full">
          <>
            <RiDoorLockLine className="mr-2 size-5" />
            <span className="truncate leading-normal">
              {t($ => $.withJdSso, { ns: 'login' })}
            </span>
          </>
        </Button>
      </a>
    </div>
  )
}
