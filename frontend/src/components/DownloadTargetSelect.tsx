import { useEffect, useState } from 'react'

import { useQbLibraries } from '../lib/qbLibraries'
import type { QbLibraryProfile } from '../types'
import { t } from '../lib/i18n'
import '../styles/settings.css'

const LIBRARY_STORAGE_KEY = 'jav-pilot-download-target-library-id'
const TYPE_STORAGE_KEY = 'jav-pilot-download-target-content-type'

export type DownloadContentType = '' | 'jav' | 'domestic' | 'tv'
export type DownloadPathMode = 'bt' | 'web'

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

function resolveDownloadLibrary(
  libraries: readonly QbLibraryProfile[],
  libraryId: string,
  contentType: DownloadContentType,
): QbLibraryProfile | null {
  if (!libraries.length) return null
  if (libraryId) {
    return libraries.find((item) => item.id === libraryId) || null
  }
  if (contentType) {
    const matched = libraries.find((item) => item.kind === contentType)
    if (matched) return matched
  }
  return libraries[0] || null
}

function mediaLibraryDirectory(library: QbLibraryProfile | null): string {
  if (!library) return ''
  return (
    library.app_library_path.trim()
    || library.library_path.trim()
    || library.save_path.trim()
    || ''
  )
}

function webDownloadDirectory(library: QbLibraryProfile | null): string {
  if (!library) return ''
  const dedicated = (library.web_download_path || '').trim()
  if (dedicated) return dedicated
  return mediaLibraryDirectory(library)
}

export function useDownloadTarget() {
  const { libraries, loading, primaryId } = useQbLibraries()
  const [libraryId, setLibraryIdState] = useState(() => readStored(LIBRARY_STORAGE_KEY))
  const [contentType, setContentTypeState] = useState<DownloadContentType>(() => {
    const raw = readStored(TYPE_STORAGE_KEY)
    return raw === 'jav' || raw === 'domestic' || raw === 'tv' ? raw : ''
  })

  useEffect(() => {
    if (loading) return
    if (!libraryId) return
    if (!libraries.some((item) => item.id === libraryId)) {
      setLibraryIdState('')
      writeStored(LIBRARY_STORAGE_KEY, '')
    }
  }, [libraries, libraryId, loading])

  function setLibraryId(next: string) {
    const clean = next.trim()
    writeStored(LIBRARY_STORAGE_KEY, clean)
    setLibraryIdState(clean)
  }

  function setContentType(next: DownloadContentType) {
    writeStored(TYPE_STORAGE_KEY, next)
    setContentTypeState(next)
  }

  const targetReady = !loading && (!libraryId || libraries.some((item) => item.id === libraryId))

  return {
    libraryId,
    setLibraryId,
    contentType,
    setContentType,
    libraries,
    primaryId,
    loading,
    targetReady,
  }
}

export function DownloadTargetSelect({
  libraryId,
  contentType,
  onLibraryIdChange,
  onContentTypeChange,
  pathMode = 'bt',
  className,
}: {
  libraryId: string
  contentType: DownloadContentType
  onLibraryIdChange: (libraryId: string) => void
  onContentTypeChange: (contentType: DownloadContentType) => void
  pathMode?: DownloadPathMode
  className?: string
}) {
  const { libraries } = useQbLibraries()
  const resolved = resolveDownloadLibrary(libraries, libraryId, contentType)
  const mediaPath = mediaLibraryDirectory(resolved)
  const webPath = webDownloadDirectory(resolved)
  const savePath = resolved?.save_path.trim() || ''
  const rootClass = className
    ? `download-target-select ${className}`
    : 'download-target-select'

  return (
    <div className={rootClass}>
      <div className="download-target-fields">
        <label className="library-select">
          <span>{t('保存目录')}</span>
          <select
            value={libraryId}
            onChange={(event) => onLibraryIdChange(event.target.value)}
          >
            <option value="">{t('自动')}</option>
            {libraries.map((library) => {
              const path = pathMode === 'web'
                ? webDownloadDirectory(library)
                : (library.save_path.trim() || mediaLibraryDirectory(library))
              return (
                <option key={library.id} value={library.id}>
                  {path
                    ? `${library.name || library.id} — ${path}`
                    : (library.name || library.id)}
                </option>
              )
            })}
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
            <div className="download-target-path" role="status">
        {pathMode === 'web' ? (
          <>
            <span>{t('Web 下载目录')}</span>
            <code title={webPath || undefined}>
              {webPath || t('未配置 Web 下载目录')}
            </code>
            {mediaPath && mediaPath !== webPath ? (
              <>
                <span>{t('媒体库目录')}</span>
                <code title={mediaPath}>{mediaPath}</code>
              </>
            ) : null}
          </>
        ) : (
          <>
            <span>{t('下载目录')}</span>
            <code title={savePath || undefined}>
              {savePath || t('未配置下载目录')}
            </code>
            <span>{t('媒体库目录')}</span>
            <code title={mediaPath || undefined}>
              {mediaPath || t('未配置媒体库目录')}
            </code>
          </>
        )}
      </div>
    </div>
  )
}
