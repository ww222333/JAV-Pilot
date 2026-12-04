import { useEffect, useState } from 'react'

import { useQbLibraries } from '../lib/qbLibraries'
import { t } from '../lib/i18n'
import '../styles/settings.css'

const LIBRARY_STORAGE_KEY = 'jav-pilot-download-target-library-id'
const TYPE_STORAGE_KEY = 'jav-pilot-download-target-content-type'

export type DownloadContentType = '' | 'jav' | 'domestic' | 'tv'

function readStored(key: string): string {
  try {
    return window.sessionStorage.getItem(key) || ''
  } catch {
    return ''
  }
}

function writeStored(key: string, value: string) {
  try {
    window.sessionStorage.setItem(key, value)
  } catch {
    /* ignore */
  }
}

export function useDownloadTarget() {
  const { libraries } = useQbLibraries()
  const [libraryId, setLibraryIdState] = useState(() => readStored(LIBRARY_STORAGE_KEY))
  const [contentType, setContentTypeState] = useState<DownloadContentType>(() => {
    const raw = readStored(TYPE_STORAGE_KEY)
    return raw === 'jav' || raw === 'domestic' || raw === 'tv' ? raw : ''
  })

  useEffect(() => {
    if (!libraryId) return
    if (!libraries.some((item) => item.id === libraryId)) {
      setLibraryIdState('')
      writeStored(LIBRARY_STORAGE_KEY, '')
    }
  }, [libraries, libraryId])

  function setLibraryId(next: string) {
    const clean = next.trim()
    writeStored(LIBRARY_STORAGE_KEY, clean)
    setLibraryIdState(clean)
  }

  function setContentType(next: DownloadContentType) {
    writeStored(TYPE_STORAGE_KEY, next)
    setContentTypeState(next)
  }

  return {
    libraryId,
    setLibraryId,
    contentType,
    setContentType,
    libraries,
  }
}

export function DownloadTargetSelect({
  libraryId,
  contentType,
  onLibraryIdChange,
  onContentTypeChange,
  className,
}: {
  libraryId: string
  contentType: DownloadContentType
  onLibraryIdChange: (libraryId: string) => void
  onContentTypeChange: (contentType: DownloadContentType) => void
  className?: string
}) {
  const { libraries } = useQbLibraries()
  const rootClass = className
    ? `download-target-select ${className}`
    : 'download-target-select'

  return (
    <div className={rootClass}>
      <label className="library-select">
        <span>{t('保存目录')}</span>
        <select
          value={libraryId}
          onChange={(event) => onLibraryIdChange(event.target.value)}
        >
          <option value="">{t('自动')}</option>
          {libraries.map((library) => (
            <option key={library.id} value={library.id}>
              {library.name || library.id}
            </option>
          ))}
        </select>
      </label>
      <label className="library-select">
        <span>{t('类型')}</span>
        <select
          value={contentType}
          onChange={(event) => onContentTypeChange(event.target.value as DownloadContentType)}
          disabled={Boolean(libraryId)}
        >
          <option value="">{t('自动')}</option>
          <option value="jav">{t('日本')}</option>
          <option value="domestic">{t('国产')}</option>
          <option value="tv">{t('电视剧')}</option>
        </select>
      </label>
    </div>
  )
}
