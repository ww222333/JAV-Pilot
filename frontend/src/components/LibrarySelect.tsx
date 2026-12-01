import { useEffect, useState } from 'react'

import { rememberedLibraryId, rememberLibraryId, useQbLibraries } from '../lib/qbLibraries'
import { t } from '../lib/i18n'
import '../styles/settings.css'

export function LibrarySelect({
  value,
  onChange,
  className,
}: {
  value: string
  onChange: (libraryId: string) => void
  className?: string
}) {
  const { libraries, multiple } = useQbLibraries()
  if (!multiple) return null
  return (
    <label className={className ? `library-select ${className}` : 'library-select'}>
      <span>{t('目标媒体库')}</span>
      <select
        value={value || libraries[0]?.id || ''}
        onChange={(event) => {
          const next = event.target.value
          rememberLibraryId(next)
          onChange(next)
        }}
      >
        {libraries.map((library) => (
          <option key={library.id} value={library.id}>
            {library.name || library.id}
          </option>
        ))}
      </select>
    </label>
  )
}

export function useSelectedLibraryId() {
  const { libraries, primaryId, multiple } = useQbLibraries()
  const [libraryId, setLibraryId] = useState(() => rememberedLibraryId(primaryId))

  useEffect(() => {
    if (!libraries.length) return
    if (!libraries.some((item) => item.id === libraryId)) {
      setLibraryId(primaryId)
      rememberLibraryId(primaryId)
    }
  }, [libraries, libraryId, primaryId])

  function selectLibrary(next: string) {
    rememberLibraryId(next)
    setLibraryId(next)
  }

  return { libraryId, setLibraryId: selectLibrary, multiple, libraries, primaryId }
}
