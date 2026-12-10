import { describe, expect, it } from 'vitest'
import { bindingNeedsUpdate, installedBehindSyncedLatest, preferredSyncedVersion, type SkillBinding } from '../skill-packages'

const baseBinding = (): SkillBinding => ({
  source_type: 'upload',
  source_ref: 'oa-helper',
  title: 'oa-helper',
  author: '',
  description: '',
  remote_versions: [],
  latest_version: null,
  synced_versions: [],
  bound_at: null,
  agent_id: 'agent-1',
})

describe('bindingNeedsUpdate', () => {
  it('returns false when there is no latest version', () => {
    expect(bindingNeedsUpdate(baseBinding())).toBe(false)
  })

  it('returns true when latest is not in synced_versions', () => {
    const binding = baseBinding()
    binding.latest_version = '2.0.0'
    binding.synced_versions = [
      {
        source_version: '1.0.0',
        package_version_id: 'pkg-1',
        sha256: 'abc',
        name: 'oa-helper',
      },
    ]
    expect(bindingNeedsUpdate(binding)).toBe(true)
  })

  it('returns false when latest is already synced', () => {
    const binding = baseBinding()
    binding.latest_version = '2.0.0'
    binding.synced_versions = [
      {
        source_version: '2.0.0',
        package_version_id: 'pkg-2',
        sha256: 'def',
        name: 'oa-helper',
      },
    ]
    expect(bindingNeedsUpdate(binding)).toBe(false)
  })

  it('treats an older install as behind the synced latest', () => {
    const binding = baseBinding()
    binding.latest_version = '2.0.0'
    binding.synced_versions = [
      {
        source_version: '1.0.0',
        package_version_id: 'pkg-1',
        sha256: 'abc',
        name: 'oa-helper',
      },
      {
        source_version: '2.0.0',
        package_version_id: 'pkg-2',
        sha256: 'def',
        name: 'oa-helper',
      },
    ]
    expect(bindingNeedsUpdate(binding)).toBe(false)
    expect(preferredSyncedVersion(binding)?.package_version_id).toBe('pkg-2')
    expect(
      installedBehindSyncedLatest(
        { fileKind: 'package', packageVersionId: 'pkg-1' },
        binding,
      ),
    ).toBe(true)
  })
})
