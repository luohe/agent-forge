// 门禁模式(webapp_auth)守卫判别器,跨 passport 交换层与启动 splash 共享。
// 与 service/hopping.ts 的 401→NOT_FETCHED 重启逻辑同一源头:老 Dify 把
// 401 一律视作「会话过期」并清空 token;门禁模式下必须区分
// 「未认证(web_sso_auth_required,可重登)」与「无权限(web_app_access_denied,
// 白名单态)」,后者落到死态展示,清空登录态只会构成登出-重登-再拒绝循环。

/** 401 或 service 层结构化的 web_sso_auth_required —— 需要重新走登录链路。 */
export const isWebAppAuthRequiredError = (error: unknown): boolean => {
  if (error instanceof Response) return error.status === 401
  if (error && typeof error === 'object' && 'code' in error) {
    const { code } = error as { code?: string }
    return code === 'web_sso_auth_required'
  }
  return false
}

/** 403 + web_app_access_denied —— 身份有效但无应用访问权限(白名单未命中)。 */
export const isAccessDeniedError = async (error: unknown): Promise<boolean> => {
  if (!(error instanceof Response) || error.status !== 403) return false
  try {
    const body = await error.clone().json()
    return body?.code === 'web_app_access_denied'
  } catch {
    return false
  }
}
