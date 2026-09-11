export const buildInstalledAppPath = (appId: string) => {
  return `/installed/${appId}`
}

export const buildLegacyInstalledAppPath = (appId: string) => {
  return `/explore/installed/${appId}`
}

const buildAgentSharePath = (webShareCode: string) => {
  return `/agent/${webShareCode}`
}

// Where an installed app opens from the sidebar. Agent apps have no
// installed-app run page; they open their published web share at
// /agent/{web_share_code}. Every other mode uses the installed-app path.
// An agent without a reachable share code falls back to the installed path,
// which surfaces the app_unavailable state rather than a broken /agent/ link.
export const buildInstalledAppNavPath = (
  appId: string,
  mode: string,
  webShareCode?: string | null,
) => {
  if (mode === 'agent' && webShareCode) return buildAgentSharePath(webShareCode)

  return buildInstalledAppPath(appId)
}

export const isInstalledAppPath = (pathname: string, appId?: string) => {
  const normalizedPathname = (pathname.split(/[?#]/)[0] || '/').replace(/\/$/, '')
  const installedPath = appId ? buildInstalledAppPath(appId) : '/installed'
  const legacyInstalledPath = appId ? buildLegacyInstalledAppPath(appId) : '/explore/installed'

  return (
    normalizedPathname === installedPath ||
    normalizedPathname.startsWith(`${installedPath}/`) ||
    normalizedPathname === legacyInstalledPath ||
    normalizedPathname.startsWith(`${legacyInstalledPath}/`)
  )
}
