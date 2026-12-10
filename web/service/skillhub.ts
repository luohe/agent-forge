/**
 * Browser client for the retail SkillHub (skill-hub.jd.com).
 *
 * List / versions / snapshot download run in the browser with the user's login
 * cookie. Bytes are then posted to the existing AgentForge bind/sync APIs.
 * This module does not proxy credentials through the console.
 *
 * Local HTTP can set NEXT_PUBLIC_SKILLHUB_ORIGIN="" and vite-proxy `/autobots`
 * so requests stay same-origin and SSO cookies are forwarded upstream.
 */
function readPublicOrigin(raw: string | undefined, fallback: string): string {
  // Empty/"same" => same-origin relative `/autobots` (browser only; prefer absolute
  // http://dify.jd.com:3000 for SSR + client so Node fetch also hits the vite proxy).
  if (raw === undefined) return fallback
  if (raw === '' || raw === 'same') return ''
  return raw.replace(/\/$/, '')
}

/** API origin. Empty string means same-origin (dev reverse proxy). */
// Vite only inlines statically referenced NEXT_PUBLIC_* keys — do not use process.env[name].
export const SKILLHUB_ORIGIN = readPublicOrigin(
  process.env.NEXT_PUBLIC_SKILLHUB_ORIGIN,
  'https://skill-hub.jd.com',
)

/** External detail pages always open on the real SkillHub host. */
export const SKILLHUB_DETAIL_ORIGIN = readPublicOrigin(
  process.env.NEXT_PUBLIC_SKILLHUB_DETAIL_ORIGIN,
  'https://skill-hub.jd.com',
)

const LIST_PATH = '/autobots/web/api/v1/hub/skills/home/shop'
const VERSION_PATH = '/autobots/web/api/v1/skill/publish/version/list'
const SNAPSHOT_PATH = '/autobots/web/api/v1/hub/skills/download/snapshot'

const SKILL_NAME_RE = /^[a-z0-9]+(?:-[a-z0-9]+)*$/

export class SkillHubError extends Error {
  readonly status?: number

  constructor(message: string, status?: number) {
    super(message)
    this.name = 'SkillHubError'
    this.status = status
  }
}

export type SkillHubCard = {
  skillId: string
  skillCode: string
  title: string
  description: string
  author: string
  latestVersion: string
  iconUrl: string
  detailUrl: string
}

export type SkillHubVersion = {
  version: string
  isCurrent: boolean
}

export type SkillHubPage = {
  records: SkillHubCard[]
  hasMore: boolean
  nextCursor: string | null
}

export type SkillHubBindPackage = {
  sourceType: 'skillhub'
  sourceRef: string
  sourceVersion: string
  skillName: string
  remoteVersions: string[]
  title: string
  author: string
  description: string
  file: File
}

type FetchLike = (input: string, init?: RequestInit) => Promise<Response>

type SkillHubClientOptions = {
  origin?: string
  fetchImpl?: FetchLike
}

function asRecord(value: unknown): Record<string, unknown> | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null
  return value as Record<string, unknown>
}

function pickString(record: Record<string, unknown>, keys: string[]): string {
  for (const key of keys) {
    const value = record[key]
    if (typeof value === 'string' && value.trim()) return value.trim()
    if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  }
  return ''
}

export function skillHubDetailUrl(skillId: string, origin = SKILLHUB_DETAIL_ORIGIN): string {
  const base = (origin || SKILLHUB_DETAIL_ORIGIN).replace(/\/$/, '')
  return `${base}/detail/${encodeURIComponent(skillId)}`
}

const ZIP_LOCAL = 0x04034b50
const ZIP_CENTRAL = 0x02014b50
const ZIP_EOCD = 0x06054b50
const ZIP_DATA_DESC = 0x08074b50

function readU16(bytes: Uint8Array, offset: number): number {
  return bytes[offset]! | (bytes[offset + 1]! << 8)
}

function readU32(bytes: Uint8Array, offset: number): number {
  return (
    bytes[offset]! |
    (bytes[offset + 1]! << 8) |
    (bytes[offset + 2]! << 16) |
    (bytes[offset + 3]! << 24)
  ) >>> 0
}

function assertZipBytes(bytes: Uint8Array, contentType: string | null): void {
  if (contentType && /text\/html|application\/json/i.test(contentType)) {
    throw new SkillHubError('SkillHub download was not a ZIP')
  }
  if (bytes.length < 4 || readU32(bytes, 0) !== ZIP_LOCAL) {
    throw new SkillHubError('SkillHub download was not a ZIP')
  }
}

async function inflateRaw(data: Uint8Array): Promise<Uint8Array> {
  if (typeof DecompressionStream === 'undefined') {
    throw new SkillHubError('SkillHub ZIP compression is not supported')
  }
  const stream = new Blob([data]).stream().pipeThrough(new DecompressionStream('deflate-raw'))
  return new Uint8Array(await new Response(stream).arrayBuffer())
}

function frontmatterField(text: string, key: string): string {
  const match = text.match(/^---\s*\n([\s\S]*?)\n---/)
  if (!match?.[1]) return ''
  const line = match[1].split('\n').find((item) => new RegExp(`^\\s*${key}\\s*:`).test(item))
  if (!line) return ''
  let value = line.slice(line.indexOf(':') + 1).trim()
  if (
    (value.startsWith('"') && value.endsWith('"')) ||
    (value.startsWith("'") && value.endsWith("'"))
  ) {
    value = value.slice(1, -1).trim()
  }
  return value
}

function frontmatterName(text: string): string {
  return frontmatterField(text, 'name')
}

export type SkillMdPreview = {
  name: string
  version: string
  description: string
}

function findEocdOffset(bytes: Uint8Array): number {
  const min = Math.max(0, bytes.length - 65_536)
  for (let i = bytes.length - 22; i >= min; i -= 1) {
    if (readU32(bytes, i) === ZIP_EOCD) return i
  }
  return -1
}

type ZipLocalEntry = {
  path: string
  method: number
  compressed: Uint8Array
}

/** Prefer central directory sizes; fall back to sequential local headers (incl. data descriptors). */
function listZipLocals(bytes: Uint8Array): ZipLocalEntry[] {
  const eocd = findEocdOffset(bytes)
  if (eocd >= 0) {
    const centralCount = readU16(bytes, eocd + 10)
    let centralOffset = readU32(bytes, eocd + 16)
    const entries: ZipLocalEntry[] = []
    for (let i = 0; i < centralCount; i += 1) {
      if (centralOffset + 46 > bytes.length || readU32(bytes, centralOffset) !== ZIP_CENTRAL) break
      const method = readU16(bytes, centralOffset + 10)
      const compressedSize = readU32(bytes, centralOffset + 20)
      const nameLength = readU16(bytes, centralOffset + 28)
      const extraLength = readU16(bytes, centralOffset + 30)
      const commentLength = readU16(bytes, centralOffset + 32)
      const localHeaderOffset = readU32(bytes, centralOffset + 42)
      const nameStart = centralOffset + 46
      const path = new TextDecoder().decode(bytes.subarray(nameStart, nameStart + nameLength))
      const localNameLength = readU16(bytes, localHeaderOffset + 26)
      const localExtraLength = readU16(bytes, localHeaderOffset + 28)
      const dataStart = localHeaderOffset + 30 + localNameLength + localExtraLength
      if (dataStart + compressedSize > bytes.length) {
        throw new SkillHubError('SkillHub download was not a ZIP')
      }
      entries.push({
        path,
        method,
        compressed: bytes.subarray(dataStart, dataStart + compressedSize),
      })
      centralOffset = nameStart + nameLength + extraLength + commentLength
    }
    if (entries.length) return entries
  }

  const entries: ZipLocalEntry[] = []
  let offset = 0
  while (offset + 30 <= bytes.length && readU32(bytes, offset) === ZIP_LOCAL) {
    const flags = readU16(bytes, offset + 6)
    const method = readU16(bytes, offset + 8)
    let compressedSize = readU32(bytes, offset + 18)
    const nameLength = readU16(bytes, offset + 26)
    const extraLength = readU16(bytes, offset + 28)
    const nameStart = offset + 30
    const dataStart = nameStart + nameLength + extraLength
    const path = new TextDecoder().decode(bytes.subarray(nameStart, nameStart + nameLength))
    if (flags & 0x08) {
      // Data descriptor follows the payload; sizes in the local header are zero.
      let cursor = dataStart
      let found = -1
      while (cursor + 16 <= bytes.length) {
        const sig = readU32(bytes, cursor)
        if (sig === ZIP_DATA_DESC) {
          found = cursor
          compressedSize = readU32(bytes, cursor + 8)
          break
        }
        if (sig === ZIP_LOCAL || sig === ZIP_CENTRAL) {
          found = cursor
          compressedSize = cursor - dataStart
          break
        }
        cursor += 1
      }
      if (found < 0 || dataStart + compressedSize > bytes.length) {
        throw new SkillHubError('SkillHub download was not a ZIP')
      }
      entries.push({
        path,
        method,
        compressed: bytes.subarray(dataStart, dataStart + compressedSize),
      })
      offset = found
      if (readU32(bytes, offset) === ZIP_DATA_DESC) offset += 16
      continue
    }
    if (dataStart + compressedSize > bytes.length) {
      throw new SkillHubError('SkillHub download was not a ZIP')
    }
    entries.push({
      path,
      method,
      compressed: bytes.subarray(dataStart, dataStart + compressedSize),
    })
    offset = dataStart + compressedSize
  }
  return entries
}

/** Read the single SKILL.md frontmatter used by local upload preview. */
export async function readSkillMdFromZip(bytes: Uint8Array): Promise<SkillMdPreview> {
  assertZipBytes(bytes, null)
  const texts: string[] = []
  for (const entry of listZipLocals(bytes)) {
    const base = entry.path.split('/').pop()?.toLowerCase()
    // Basename must be exactly SKILL.md — not *skill.md (e.g. oa-approveskill.md).
    if (base !== 'skill.md') continue
    const raw =
      entry.method === 0
        ? entry.compressed
        : entry.method === 8
          ? await inflateRaw(entry.compressed)
          : null
    if (!raw) throw new SkillHubError('SkillHub ZIP compression is not supported')
    texts.push(new TextDecoder().decode(raw))
  }
  if (texts.length !== 1) throw new SkillHubError('skill_name is required')
  const text = texts[0]!
  const name = frontmatterName(text)
  if (!name || !SKILL_NAME_RE.test(name)) throw new SkillHubError('skill_name is required')
  const version = frontmatterField(text, 'version')
  const description = frontmatterField(text, 'description')
  return { name, version, description }
}

/** Read the single SKILL.md `name`. The platform code is not the package name. */
export async function readSkillNameFromZip(bytes: Uint8Array): Promise<string> {
  return (await readSkillMdFromZip(bytes)).name
}

export function normalizeSkillHubCard(raw: unknown, origin = SKILLHUB_DETAIL_ORIGIN): SkillHubCard | null {
  const record = asRecord(raw)
  if (!record) return null
  const skillId = pickString(record, ['skillId', 'id'])
  if (!skillId) return null
  const skillCode = pickString(record, ['skillCode'])
  return {
    skillId,
    skillCode,
    title: pickString(record, ['skillName', 'name']) || skillCode || skillId,
    description: pickString(record, ['skillDesc', 'description']),
    author: pickString(record, ['displayName', 'createdUser', 'created_user']),
    latestVersion: pickString(record, ['latestVersion', 'skillVersion', 'version']),
    iconUrl: pickString(record, ['iconUrl']),
    detailUrl: skillHubDetailUrl(skillId, origin),
  }
}

function resolveHasMore(
  record: Record<string, unknown> | null,
  recordCount: number,
  pageSize: number,
): boolean {
  if (record) {
    const raw = record.hasMore ?? record.has_more ?? record.hasNextPage ?? record.has_next
    if (typeof raw === 'boolean') return raw
    if (raw === 1 || raw === '1' || raw === 'true') return true
    if (raw === 0 || raw === '0' || raw === 'false') return false
  }
  // SkillHub sometimes omits hasMore; a full page usually means another page exists.
  return recordCount >= pageSize
}

/** Shop API returns its own opaque nextCursor (not the last skillId). */
function pickNextCursor(record: Record<string, unknown> | null): string | null {
  if (!record) return null
  const raw = record.nextCursor ?? record.next_cursor
  if (typeof raw === 'string' && raw.trim()) return raw.trim()
  if (typeof raw === 'number' && Number.isFinite(raw)) return String(raw)
  return null
}

export function normalizeSkillHubPage(
  data: unknown,
  origin = SKILLHUB_ORIGIN,
  pageSize = 20,
): SkillHubPage {
  const record = asRecord(data)
  const list = record
    ? (Array.isArray(record.records) ? record.records : Array.isArray(record.list) ? record.list : [])
    : Array.isArray(data) ? data : []
  const records = list
    .map((item) => normalizeSkillHubCard(item, origin))
    .filter((item): item is SkillHubCard => item !== null)
  const hasMore = resolveHasMore(record, records.length, pageSize)
  const nextCursor = pickNextCursor(record)
  return { records, hasMore, nextCursor }
}

export function normalizeSkillHubVersions(data: unknown): SkillHubVersion[] {
  const record = asRecord(data)
  const list = record
    ? (Array.isArray(record.records) ? record.records : Array.isArray(record.list) ? record.list : [])
    : Array.isArray(data) ? data : []
  const versions: SkillHubVersion[] = []
  for (const item of list) {
    const row = asRecord(item)
    if (!row) continue
    const version = pickString(row, ['version'])
    if (!version) continue
    versions.push({ version, isCurrent: row.isCurrent === 1 || row.isCurrent === true })
  }
  return versions
}

/** Latest label first, so AgentForge `remote_versions[0]` matches the catalog head. */
export function orderRemoteVersions(versions: SkillHubVersion[], fallback: string): string[] {
  const labels = versions.map((item) => item.version)
  const current = versions.find((item) => item.isCurrent)?.version
  const head = current || fallback || labels[0] || ''
  if (!head) return []
  return [head, ...labels.filter((label) => label !== head)]
}

async function readEnvelope(response: Response): Promise<unknown> {
  let body: unknown = null
  try {
    body = await response.json()
  } catch {
    body = null
  }
  if (!response.ok) {
    throw new SkillHubError(`SkillHub request failed (${response.status})`, response.status)
  }
  const record = asRecord(body)
  if (!record) return body
  const code = record.code
  if (code !== undefined && code !== 200 && code !== '200') {
    const message = pickString(record, ['msg', 'message']) || `SkillHub error ${String(code)}`
    throw new SkillHubError(message, response.status)
  }
  return 'data' in record ? record.data : body
}

function skillHubFetch(fetchImpl: FetchLike | undefined): FetchLike {
  return fetchImpl ?? fetch
}

export async function listSkillHubSkills(
  input: { pageNum?: number, pageSize?: number, keyword?: string, cursor?: string | null },
  options: SkillHubClientOptions = {},
): Promise<SkillHubPage> {
  const origin = (options.origin ?? SKILLHUB_ORIGIN).replace(/\/$/, '')
  const pageNum = input.pageNum ?? 1
  const pageSize = input.pageSize ?? 20
  const payload: Record<string, unknown> = {
    pageNum,
    pageSize,
    limit: pageSize,
    authorizeType: 'ALL',
    sortMode: 'comprehensive',
  }
  if (input.keyword) payload.keyword = input.keyword
  if (pageNum > 1 && input.cursor) payload.cursor = input.cursor
  const response = await skillHubFetch(options.fetchImpl)(`${origin}${LIST_PATH}`, {
    method: 'POST',
    credentials: 'include',
    headers: {
      'Content-Type': 'application/json',
      'X-Requested-With': 'XMLHttpRequest',
    },
    body: JSON.stringify(payload),
  })
  const data = await readEnvelope(response)
  return normalizeSkillHubPage(data, SKILLHUB_DETAIL_ORIGIN, pageSize)
}

export async function listSkillHubVersions(
  skillId: string,
  options: SkillHubClientOptions = {},
): Promise<SkillHubVersion[]> {
  const origin = (options.origin ?? SKILLHUB_ORIGIN).replace(/\/$/, '')
  const query = new URLSearchParams({ skillId, pageNum: '1', pageSize: '50' })
  const response = await skillHubFetch(options.fetchImpl)(`${origin}${VERSION_PATH}?${query.toString()}`, {
    method: 'GET',
    credentials: 'include',
    headers: { 'X-Requested-With': 'XMLHttpRequest' },
  })
  const data = await readEnvelope(response)
  return normalizeSkillHubVersions(data)
}

export async function downloadSkillHubSnapshot(
  skillId: string,
  version: string,
  options: SkillHubClientOptions = {},
): Promise<File> {
  const origin = (options.origin ?? SKILLHUB_ORIGIN).replace(/\/$/, '')
  const query = new URLSearchParams({
    skillId,
    version,
    installPlatform: 'JoyAgent',
  })
  const response = await skillHubFetch(options.fetchImpl)(`${origin}${SNAPSHOT_PATH}?${query.toString()}`, {
    method: 'GET',
    credentials: 'include',
    headers: { 'X-Requested-With': 'XMLHttpRequest' },
  })
  if (!response.ok) {
    throw new SkillHubError(`SkillHub download failed (${response.status})`, response.status)
  }
  const bytes = new Uint8Array(await response.arrayBuffer())
  if (bytes.length === 0) throw new SkillHubError('SkillHub download was empty', response.status)
  assertZipBytes(bytes, response.headers.get('content-type'))
  return new File([bytes], `skills-${skillId}-v${version}.zip`, { type: 'application/zip' })
}

export async function prepareSkillHubBind(
  card: SkillHubCard,
  options: SkillHubClientOptions = {},
): Promise<SkillHubBindPackage> {
  const versions = await listSkillHubVersions(card.skillId, options)
  const remoteVersions = orderRemoteVersions(versions, card.latestVersion)
  const sourceVersion = remoteVersions[0]
  if (!sourceVersion) throw new SkillHubError('source_version is required')
  const file = await downloadSkillHubSnapshot(card.skillId, sourceVersion, options)
  const skillName = await readSkillNameFromZip(new Uint8Array(await file.arrayBuffer()))
  return {
    sourceType: 'skillhub',
    sourceRef: card.skillId,
    sourceVersion,
    skillName,
    remoteVersions,
    title: card.title,
    author: card.author,
    description: card.description,
    file,
  }
}

export async function prepareSkillHubSync(
  input: { skillId: string, version: string },
  options: SkillHubClientOptions = {},
): Promise<{ sourceVersion: string, skillName: string, file: File }> {
  if (!input.version) throw new SkillHubError('source_version is required')
  const file = await downloadSkillHubSnapshot(input.skillId, input.version, options)
  const skillName = await readSkillNameFromZip(new Uint8Array(await file.arrayBuffer()))
  return { sourceVersion: input.version, skillName, file }
}
