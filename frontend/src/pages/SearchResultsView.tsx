import { useState } from 'react'

import { Button } from '../components/ui'
import { t } from '../lib/i18n'
import type { WorkMagnet, WorkResult, WorkSource } from '../types'

export type SearchResultView = 'merged' | 'site'
const STORAGE_KEY = 'jav-pilot-search-result-view'

export function useSearchResultView() {
  const [view, setView] = useState<SearchResultView>(() => {
    try {
      return globalThis.localStorage?.getItem(STORAGE_KEY) === 'site' ? 'site' : 'merged'
    } catch {
      return 'merged'
    }
  })
  const changeView = (next: SearchResultView) => {
    setView(next)
    try {
      globalThis.localStorage?.setItem(STORAGE_KEY, next)
    } catch {
      // The switch still works when the browser disables local storage.
    }
  }
  return [view, changeView] as const
}

export function SearchResultViewToggle({
  value, onChange,
}: { value: SearchResultView; onChange: (value: SearchResultView) => void }) {
  return (
    <div className="result-view-switch" role="group" aria-label={t('搜索结果视图')}>
      <Button type="button" size="small" variant={value === 'merged' ? 'primary' : 'ghost'} aria-pressed={value === 'merged'} onClick={() => onChange('merged')}>
        {t('聚合')}
      </Button>
      <Button type="button" size="small" variant={value === 'site' ? 'primary' : 'ghost'} aria-pressed={value === 'site'} onClick={() => onChange('site')}>
        {t('按站点')}
      </Button>
    </div>
  )
}

/** In a site's card, equal hashes from distinct private listings are not interchangeable. */
export function siteResultMagnetKey(magnet: WorkMagnet): string {
  const ref = magnet.source_refs[0]
  return ref ? JSON.stringify([ref.source_id, ref.uri]) : magnet.info_hash
}

export interface SearchResultRow {
  key: string
  result: WorkResult
  site: WorkSource | null
}

function workFromSite(work: WorkResult, site: WorkSource): WorkResult {
  const magnets = work.magnets.flatMap((magnet) => {
    const refs = magnet.source_refs.filter((ref) => ref.source_id === site.source_id)
    if (!refs.length) return []
    if (refs.length === magnet.source_refs.length) return [magnet]
    // No tracker, display name or approximate size from another source.
    const ref = refs[0]
    return [{
      ...magnet,
      source_refs: refs,
      display_name: ref.display_name,
      size_bytes: ref.reported_size_bytes,
      size_is_exact: false,
    }]
  })
  return {
    work_id: work.work_id,
    canonical_code: work.canonical_code,
    code: site.raw_code,
    title: site.title.trim() || t('本站未提供标题'),
    release_date: site.release_date,
    release_date_conflict: false,
    actors: [...new Set((site.details?.actors ?? []).map((item) => item.label).filter(Boolean))],
    tags: [...new Set((site.details?.tags ?? []).map((item) => item.label).filter(Boolean))],
    magnet_hint: site.magnet_hint,
    // workCover() can only choose an image from the single source below.
    cover: null,
    sources: [site],
    magnets,
    excluded_torrents: (work.excluded_torrents ?? []).filter((item) => item.source_id === site.source_id),
  }
}

export function searchResultRows(works: readonly WorkResult[], view: SearchResultView): SearchResultRow[] {
  return works.flatMap<SearchResultRow>((work) => (
    view === 'merged' || !work.sources.length
      ? [{ key: work.work_id, result: work, site: null }]
      : work.sources.map((site) => ({
        key: JSON.stringify([work.work_id, site.source_id]),
        result: workFromSite(work, site),
        site,
      }))
  ))
}
