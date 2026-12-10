import { describe, expect, it, vi } from 'vitest'
import {
  SkillHubError,
  listSkillHubSkills,
  normalizeSkillHubCard,
  orderRemoteVersions,
  prepareSkillHubBind,
  readSkillMdFromZip,
  readSkillNameFromZip,
  skillHubDetailUrl,
} from '../skillhub'

function storedZip(path: string, content: string): Uint8Array {
  const name = new TextEncoder().encode(path)
  const data = new TextEncoder().encode(content)
  const local = new Uint8Array(30 + name.length + data.length)
  const view = new DataView(local.buffer)
  view.setUint32(0, 0x04034b50, true)
  view.setUint32(18, data.length, true)
  view.setUint32(22, data.length, true)
  view.setUint16(26, name.length, true)
  local.set(name, 30)
  local.set(data, 30 + name.length)
  return local
}

const SKILL_ZIP = storedZip(
  'skills-35316-v5/oa-helper/SKILL.md',
  '---\nname: oa-helper\ndescription: Query OA todos.\n---\n\n# OA\n',
)

describe('skillHub helpers', () => {
  it('builds the official detail url', () => {
    expect(skillHubDetailUrl('35316')).toBe('https://skill-hub.jd.com/detail/35316')
  })

  it('reads the SKILL.md name and rejects a non-zip body', async () => {
    await expect(readSkillNameFromZip(SKILL_ZIP)).resolves.toBe('oa-helper')
    await expect(readSkillNameFromZip(new TextEncoder().encode('<html></html>'))).rejects.toBeInstanceOf(SkillHubError)
  })

  it('reads SKILL.md name, version, and description from a zip', async () => {
    const local = (path: string, content: string) => {
      const name = new TextEncoder().encode(path)
      const data = new TextEncoder().encode(content)
      const out = new Uint8Array(30 + name.length + data.length)
      const view = new DataView(out.buffer)
      view.setUint32(0, 0x04034b50, true)
      view.setUint32(18, data.length, true)
      view.setUint32(22, data.length, true)
      view.setUint16(26, name.length, true)
      out.set(name, 30)
      out.set(data, 30 + name.length)
      return out
    }
    const zip = local(
      'demo/SKILL.md',
      '---\nname: demo-upload-skill\ndescription: hello\nversion: 1.0.0\n---\n# Demo\n',
    )
    await expect(readSkillMdFromZip(zip)).resolves.toEqual({
      name: 'demo-upload-skill',
      version: '1.0.0',
      description: 'hello',
    })
  })

  it('ignores reference files whose names merely end with skill.md', async () => {
    const local = (path: string, content: string) => {
      const name = new TextEncoder().encode(path)
      const data = new TextEncoder().encode(content)
      const out = new Uint8Array(30 + name.length + data.length)
      const view = new DataView(out.buffer)
      view.setUint32(0, 0x04034b50, true)
      view.setUint32(18, data.length, true)
      view.setUint32(22, data.length, true)
      view.setUint16(26, name.length, true)
      out.set(name, 30)
      out.set(data, 30 + name.length)
      return out
    }
    const a = local(
      'skills-1-v1/references/oa-approveskill.md',
      '---\nname: decoy-skill\ndescription: no\n---\n',
    )
    const b = local('skills-1-v1/SKILL.md', '---\nname: oa-skills\ndescription: yes\n---\n')
    const zip = new Uint8Array(a.length + b.length)
    zip.set(a, 0)
    zip.set(b, a.length)
    await expect(readSkillNameFromZip(zip)).resolves.toBe('oa-skills')
  })

  it('normalizes a shop card', () => {
    const card = normalizeSkillHubCard({
      skillId: 35316,
      skillCode: 'oa-helper',
      skillName: 'OA流程待办助手',
      skillDesc: '查询待办',
      displayName: 'joyclaw',
      latestVersion: '5',
    })
    expect(card).toMatchObject({
      skillId: '35316',
      skillCode: 'oa-helper',
      title: 'OA流程待办助手',
      author: 'joyclaw',
      latestVersion: '5',
      detailUrl: 'https://skill-hub.jd.com/detail/35316',
    })
  })

  it('puts the current version first', () => {
    expect(orderRemoteVersions([
      { version: '4', isCurrent: false },
      { version: '5', isCurrent: true },
    ], '')).toEqual(['5', '4'])
  })
})

describe('prepareSkillHubBind', () => {
  it('downloads the current snapshot and fills bind fields', async () => {
    const fetchImpl = vi.fn(async (url: string) => {
      if (url.includes('/version/list')) {
        return new Response(JSON.stringify({
          code: 200,
          data: { records: [{ version: '4', isCurrent: 0 }, { version: '5', isCurrent: 1 }] },
        }), { status: 200 })
      }
      expect(url).toContain('skillId=35316')
      expect(url).toContain('version=5')
      return new Response(SKILL_ZIP, { status: 200, headers: { 'content-type': 'application/zip' } })
    })
    const prepared = await prepareSkillHubBind({
      skillId: '35316',
      skillCode: 'oa-helper',
      title: 'OA',
      description: 'desc',
      author: 'joyclaw',
      latestVersion: '5',
      iconUrl: '',
      detailUrl: 'https://skill-hub.jd.com/detail/35316',
    }, { fetchImpl })
    expect(prepared).toMatchObject({
      sourceType: 'skillhub',
      sourceRef: '35316',
      sourceVersion: '5',
      skillName: 'oa-helper',
      remoteVersions: ['5', '4'],
    })
    expect(prepared.file.size).toBe(SKILL_ZIP.length)
    expect(prepared.skillName).toBe('oa-helper')
  })

  it('rejects an HTML download instead of binding it as a ZIP', async () => {
    const fetchImpl = vi.fn(async (url: string) => {
      if (url.includes('/version/list')) {
        return new Response(JSON.stringify({
          code: 200,
          data: { records: [{ version: '5', isCurrent: 1 }] },
        }), { status: 200 })
      }
      return new Response('<html>login</html>', {
        status: 200,
        headers: { 'content-type': 'text/html' },
      })
    })
    await expect(prepareSkillHubBind({
      skillId: '35316',
      skillCode: 'ignored',
      title: 'OA',
      description: '',
      author: '',
      latestVersion: '5',
      iconUrl: '',
      detailUrl: '',
    }, { fetchImpl })).rejects.toBeInstanceOf(SkillHubError)
  })
})

describe('listSkillHubSkills', () => {
  it('posts the shop query and reads records', async () => {
    const fetchImpl = vi.fn(async (_url: string, init?: RequestInit) => {
      expect(init?.method).toBe('POST')
      expect(init?.credentials).toBe('include')
      const body = JSON.parse(String(init?.body))
      expect(body).toMatchObject({ pageNum: 1, authorizeType: 'ALL', sortMode: 'comprehensive' })
      return new Response(JSON.stringify({
        code: 200,
        data: {
          records: [{ skillId: '9', skillCode: 'week-report', skillName: '周报', version: '1' }],
          hasMore: true,
          nextCursor: 86,
        },
      }), { status: 200 })
    })
    const page = await listSkillHubSkills({ keyword: '周报' }, { fetchImpl })
    expect(page.hasMore).toBe(true)
    expect(page.records[0]?.skillCode).toBe('week-report')
    // Opaque shop cursor — must not fall back to the last skillId.
    expect(page.nextCursor).toBe('86')
  })

  it('surfaces a 401 as SkillHubError', async () => {
    const fetchImpl = vi.fn(async () => new Response('', { status: 401 }))
    await expect(listSkillHubSkills({}, { fetchImpl })).rejects.toMatchObject({ status: 401 })
  })
})
