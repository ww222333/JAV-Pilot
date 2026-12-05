import { useQuery } from '@tanstack/react-query'

import { api } from './api'
import type { QbLibraryProfile } from '../types'

const STORAGE_KEY = 'jav-pilot-selected-library-id'

export function useQbLibraries() {
  const runtime = useQuery({ queryKey: ['runtime'], queryFn: api.runtime, staleTime: 30_000 })
  const qb = runtime.data?.config.qbittorrent
  const libraries: QbLibraryProfile[] = qb?.libraries?.length
    ? qb.libraries
    : qb
      ? [{
          id: 'jav',
          name: '日本',
          category: qb.category || 'jav',
          tags: qb.tags || 'jav-pilot',
          save_path: qb.save_path || '',
          library_path: qb.library_path || '',
          app_library_path: qb.app_library_path || '/media/JAV',
          web_download_path: '',
          kind: 'jav',
        }]
      : []
  return {
    libraries,
    loading: runtime.isLoading,
    multiple: libraries.length > 1,
    primaryId: libraries[0]?.id || 'jav',
    mountRoot: qb?.library_mount_root || '',
  }
}

export function rememberLibraryId(libraryId: string) {
  try {
    window.sessionStorage.setItem(STORAGE_KEY, libraryId)
  } catch {
    /* ignore */
  }
}

export function rememberedLibraryId(fallback = ''): string {
  try {
    return window.sessionStorage.getItem(STORAGE_KEY) || fallback
  } catch {
    return fallback
  }
}
