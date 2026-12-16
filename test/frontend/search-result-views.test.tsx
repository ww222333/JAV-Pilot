import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ToastProvider } from '../../frontend/src/components/ToastProvider'
import { api, coverImageUrl } from '../../frontend/src/lib/api'
import { rememberForumTorrentVideo } from '../../frontend/src/lib/forumTorrentVideo'
import { SearchResultCard } from '../../frontend/src/pages/SearchResultCard'
import { searchResultRows, SearchResultViewToggle, useSearchResultView } from '../../frontend/src/pages/SearchResultsView'
import type { MagnetSourceRef, WorkMagnet, WorkResult, WorkSource } from '../../frontend/src/types'

vi.mock('../../frontend/src/components/WorkStatus', () => ({ InventoryStatus: () => null }))

const hash = '1'.repeat(40)
const alphaCover = 'https://alpha.example/cover.jpg'
const betaCover = 'https://beta.example/poster.jpg'
function source(id: string, title: string, image?: string): WorkSource {
  return {
    source_id: id, title, raw_code: 'ABC-123', detail_url: 'https://' + id + '.example/thread',
    release_date: id === 'alpha' ? '2020-01-02' : id === 'beta' ? '2021-03-04' : null,
    images: image ? [{ kind: 'cover', url: image, thumbnail_url: null, height: null, width: null }] : [],
    parse_status: 'resolved', error: null,
    details: {
      duration_minutes: null, duration_text: null, rating: null,
      makers: [], publishers: [], series: [], directors: [],
      actors: id === 'alpha' ? [{ kind: 'actor', label: 'Alpha performer', url: null }] : [],
      tags: id === 'alpha' ? [{ kind: 'tag', label: 'Alpha tag', url: null }] : [],
    },
  }
}
function ref(sourceId: string, id: string): MagnetSourceRef {
  const uri = 'magnet:?xt=urn:btih:' + hash + '&x.ptlisting=' + id
  return {
    source_id: sourceId, uri, display_name: 'Same torrent title', trackers: ['https://' + sourceId + '.example/announce'],
    badges: [], reported_size_text: sourceId === 'alpha' ? '7.13 GB' : '8.12 GB',
    reported_size_bytes: null,
  }
}
const listingA = ref('alpha', '001')
const listingB = ref('alpha', '002')
const listingC = ref('beta', '001')
const work: WorkResult = {
  work_id: 'code:ABC-123', canonical_code: 'ABC-123', code: 'ABC-123',
  title: 'Merged title', release_date: '2022-12-31', release_date_conflict: true,
  actors: ['Merged performer'], tags: ['Merged tag'],
  sources: [
    source('alpha', 'Alpha title', alphaCover), source('beta', 'Beta title', betaCover),
    { ...source('gamma', 'Gamma no image'), magnet_error: 'Torznab HTTP 404' },
  ],
  cover: { source_id: 'alpha', kind: 'cover', url: alphaCover, thumbnail_url: null, height: null, width: null },
  magnets: [
    { info_hash: hash, size_bytes: null, display_name: 'Same torrent title', source_refs: [listingA, listingC] },
    { info_hash: hash, size_bytes: null, display_name: 'Same torrent title', source_refs: [listingB] },
  ],
  excluded_torrents: [{ source_id: 'gamma', title: 'No torrent', reason: 'Torznab HTTP 404', listing_id: 'gone' }],
}
const onDownload = vi.fn<(m: WorkMagnet) => void>()

function Screen({ works = [work] }: { works?: WorkResult[] } = {}) {
  const [view, setView] = useSearchResultView()
  return (
    <MemoryRouter>
      <ToastProvider>
        <SearchResultViewToggle value={view} onChange={setView} />
        {searchResultRows(works, view).map(({ key, result, site }) => (
          <SearchResultCard
            key={key} rowId={key} result={result} site={site}
            sites={[]} detailHref="/details" detailState={{}} rating={null}
            downloadStates={{}} onDownload={onDownload} onOpenDownloads={() => {}}
          />
        ))}
      </ToastProvider>
    </MemoryRouter>
  )
}
function pick(site: boolean) {
  const controls = screen.getByRole('group', { name: /Search result view|搜索结果视图/ })
  fireEvent.click(within(controls).getByRole('button', { name: site ? /By site|按站点/ : /^Merged$|^聚合$/ }))
}
function card(title: string): HTMLElement {
  return screen.getByRole('heading', { name: title }).closest('article')!
}

beforeEach(() => {
  localStorage.clear()
  onDownload.mockClear()
})
afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('search result view', () => {
  it('switches between one aggregated work and distinct source cards without borrowing images or metadata', () => {
    render(<Screen />)
    expect(card('Merged title')).not.toBeNull()
    expect(screen.getAllByRole('article')).toHaveLength(1)
    pick(true)
    expect(screen.getAllByRole('article')).toHaveLength(3)
    const alpha = card('Alpha title')
    const beta = card('Beta title')
    const gamma = card('Gamma no image')
    expect(within(alpha).getByRole('img').getAttribute('src')).toBe(coverImageUrl('alpha', alphaCover))
    expect(within(beta).getByRole('img').getAttribute('src')).toBe(coverImageUrl('beta', betaCover))
    expect(gamma.querySelector('img')).toBeNull()
    expect(within(gamma).getByRole('img').className).toContain('stable-image-placeholder')
    expect(within(alpha).getByText('2020-01-02')).toBeTruthy()
    expect(within(alpha).getByText('Alpha performer')).toBeTruthy()
    expect(within(alpha).getByText('Alpha tag')).toBeTruthy()
    expect(within(beta).getByText('2021-03-04')).toBeTruthy()
    expect(within(beta).queryByText('Alpha performer')).toBeNull()
    expect(within(gamma).queryByText('2022-12-31')).toBeNull()
    expect(within(beta).getByRole('link', { name: /Original site|原站详情/ }).getAttribute('href')).toBe('https://beta.example/thread')
    expect(within(alpha).queryByText('Torznab HTTP 404')).toBeNull()
    expect(within(gamma).queryByRole('button', { name: /PT Download|PT 下载/i })).toBeNull()
    pick(false)
    expect(screen.getAllByRole('article')).toHaveLength(1)
    expect(within(card('Merged title')).getByText('Merged performer')).toBeTruthy()
  })

  it('keeps equal-hash PT listings separate within the chosen site and never downloads a sibling site’s torrent', () => {
    render(<Screen />)
    pick(true)
    const buttonsA = within(card('Alpha title')).getAllByRole('button', { name: /PT Download|PT 下载/i })
    const buttonsB = within(card('Beta title')).getAllByRole('button', { name: /PT Download|PT 下载/i })
    expect(buttonsA).toHaveLength(2)
    expect(buttonsB).toHaveLength(1)
    fireEvent.click(buttonsA[0])
    fireEvent.click(buttonsA[1])
    fireEvent.click(buttonsB[0])
    expect(onDownload.mock.calls.map(([magnet]) => magnet.source_refs)).toEqual([[listingA], [listingB], [listingC]])
  })

  it('keeps unverified 98tang out of download actions and counts in both views without hiding PT', async () => {
    const candidate: WorkMagnet = {
      info_hash: hash, size_bytes: null, display_name: 'Forum candidate',
      source_refs: [{ ...ref('98tang', 'ignore'), uri: 'magnet:?xt=urn:btih:' + hash + '&x.98tang=800' }],
    }
    const postedSource = source('98tang', 'Forum attachment card')
    const otherHash = '2'.repeat(40)
    const other = { ...work.magnets[1], info_hash: otherHash, source_refs: [{ ...listingB, uri: listingB.uri.replace(hash, otherHash) }] }
    const mixed = { ...work, sources: [...work.sources, postedSource], magnets: [candidate, work.magnets[0], other] }
    const prepare = vi.spyOn(api, 'prepareForumTorrent').mockResolvedValueOnce({
      ok: true, info_hash: hash, expires_in_seconds: 30,
    })
    render(<Screen works={[mixed]} />)
    const aggregated = within(card('Merged title'))
    expect(aggregated.queryByRole('button', { name: /BT/ })).toBeNull()
    expect(aggregated.getAllByRole('button', { name: /PT Download|PT 下载/i })).toHaveLength(2)
    expect(aggregated.getByText(/2 .*downloadable resources|2 条可下载资源/)).toBeTruthy()
    expect(prepare).not.toHaveBeenCalled()
    pick(true)
    const forum = within(card('Forum attachment card'))
    expect(forum.queryByRole('button', { name: /BT/ })).toBeNull()
    fireEvent.click(forum.getByRole('button', { name: /Parse torrent|解析种子/ }))
    expect(await forum.findByRole('button', { name: /BT/ })).toBeTruthy()
    expect(forum.getByText(/1 .*downloadable resources|1 条可下载资源/)).toBeTruthy()
    expect(onDownload).not.toHaveBeenCalled()
    pick(false)
    const aggregatedReady = within(card('Merged title'))
    expect(aggregatedReady.getByText(/3 .*downloadable resources|3 条可下载资源/)).toBeTruthy()
    fireEvent.click(aggregatedReady.getByRole('button', { name: /BT/ }))
    expect(onDownload).toHaveBeenCalledWith(candidate)
    expect(prepare).toHaveBeenCalledOnce()
  })

  it('keeps 98tang attachment names and marked size estimates in both views', () => {
    const postedSource = source('98tang', 'Local forum title')
    const attachment = {
      ...ref('98tang', 'ignore'), uri: 'magnet:?xt=urn:btih:' + hash + '&x.98tang=51',
      display_name: null, attachment_name: 'Archive sample.torrent', post_size_bytes: 2.75 * 1024**3,
    }
    const bundled: WorkResult = {
      ...work,
      sources: [...work.sources, postedSource],
      magnets: [...work.magnets, { info_hash: hash, display_name: null, size_bytes: null, source_refs: [attachment] }],
    }
    const page = render(<Screen works={[bundled]} />)
    expect(screen.getByText('Archive sample.torrent')).toBeTruthy()
    expect(screen.getByText(/2[.]75 GB.*reported in post|2[.]75 GB.*帖子标注/)).toBeTruthy()
    pick(true)
    expect(within(card('Local forum title')).getByText('Archive sample.torrent')).toBeTruthy()
    expect(within(card('Alpha title')).queryByText('Archive sample.torrent')).toBeNull()
    const cached = {
      ...bundled,
      magnets: [...work.magnets, {
        info_hash: hash, display_name: null, size_bytes: null,
        source_refs: [{ ...attachment, attachment_name: undefined }],
      }],
    }
    page.rerender(<Screen works={[cached]} />)
    expect(within(card('Local forum title')).getByTitle('Local forum title')).toBeTruthy()
    expect(screen.queryByText(hash)).toBeNull()
    page.rerender(<Screen works={[{
      ...bundled,
      magnets: [...work.magnets, {
        info_hash: hash, display_name: null, size_bytes: 1024**3, size_is_exact: true,
        source_refs: [attachment],
      }],
    }]} />)
    expect(within(card('Local forum title')).getByText('1.00 GB')).toBeTruthy()
    expect(screen.queryByText(/2[.]75 GB/)).toBeNull()
  })

  it('updates only the matching 98tang row after obtaining a verified video and keeps the full size separate', () => {
    const otherHash = '3'.repeat(40)
    const videoHash = '4'.repeat(40)
    const forumMagnet = (infoHash: string, filename: string): WorkMagnet => ({
      info_hash: infoHash, size_bytes: 1024**3, size_is_exact: true, display_name: null,
      source_refs: [{
        ...ref('98tang', 'unused'), uri: 'magnet:?xt=urn:btih:' + infoHash + '&x.98tang=51',
        attachment_name: filename,
      }],
    })
    const bundled: WorkResult = {
      ...work,
      sources: [...work.sources, source('98tang', 'Preview forum title')],
      magnets: [...work.magnets, forumMagnet(videoHash, 'Verified download.torrent'), forumMagnet(otherHash, 'Different file.torrent')],
    }
    render(<Screen works={[bundled]} />)
    expect(screen.getByText('Verified download.torrent')).toBeTruthy()
    act(() => rememberForumTorrentVideo({
      ok: true, info_hash: videoHash, display_name: 'App task title', category: '', save_path: '', tags: '',
      torrent_video: { name: 'Main video.mkv', size_bytes: 512 * 1024**2 },
    }))
    expect(screen.getByText('Main video.mkv')).toBeTruthy()
    expect(screen.getByText(/Largest video.*512 MB|最大视频.*512 MB/)).toBeTruthy()
    expect(screen.getByText(/Full torrent 1[.]00 GB|整包 1[.]00 GB/)).toBeTruthy()
    expect(screen.getByText('Different file.torrent')).toBeTruthy()
    pick(true)
    expect(within(card('Preview forum title')).getByText('Main video.mkv')).toBeTruthy()
    expect(within(card('Alpha title')).queryByText('Main video.mkv')).toBeNull()
  })

  it('restores the selected view on the next visit', () => {
    const page = render(<Screen />)
    pick(true)
    page.unmount()
    render(<Screen />)
    expect(card('Alpha title')).not.toBeNull()
    expect(screen.queryByRole('heading', { name: 'Merged title' })).toBeNull()
  })
})
