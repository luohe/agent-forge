import { loader } from '@monaco-editor/react'
import { basePath } from '@/utils/var'

// @monaco-editor/react loads monaco from cdn.jsdelivr.net by default (https://github.com/suren-atoyan/monaco-react/issues/482),
// which is unreachable from the internal network and rejects the loader promise with a raw DOM
// Event. Point every page that mounts `Editor` at the copy bundled in public/vs instead.
if (typeof window !== 'undefined')
  loader.config({ paths: { vs: `${window.location.origin}${basePath}/vs` } })
