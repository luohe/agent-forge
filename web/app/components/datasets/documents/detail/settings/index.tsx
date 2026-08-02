'use client'
import DocumentSettings from './document-settings'

type SettingsProps = {
  datasetId: string
  documentId: string
}

const Settings = ({ datasetId, documentId }: SettingsProps) => {
  return <DocumentSettings datasetId={datasetId} documentId={documentId} />
}

export default Settings
