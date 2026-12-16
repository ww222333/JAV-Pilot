import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from '../../frontend/src/lib/api'
import { ToastProvider } from '../../frontend/src/components/ToastProvider'
import { WorkMagnetList } from '../../frontend/src/pages/WorkUi'
import type { WorkMagnet } from '../../frontend/src/types'

const hash = '1'.repeat(40)
const posted = 'magnet:?xt=urn:btih:' + hash + '&dn=Fixture&tr=udp%3A%2F%2Ftracker.example%3A1234'
const handle = 'magnet:?xt=urn:btih:' + hash + '&x.98tang=101'
const originalClipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard')

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.useRealTimers()
  if (originalClipboard) {
    Object.defineProperty(navigator, 'clipboard', originalClipboard)
  } else {
    Reflect.deleteProperty(navigator, 'clipboard')
  }
})

function draw(postedMagnet?: string, thread = '101') {
  const magnet: WorkMagnet = {
    info_hash: hash, display_name: 'Fixture', size_bytes: null,
    source_refs: [{
      source_id: '98tang', uri: handle.replace('=101', '=' + thread), posted_magnet: postedMagnet,
      display_name: 'Fixture', reported_size_text: null, reported_size_bytes: null,
      badges: [], trackers: [],
    }],
  }
  const submit = vi.fn()
  render(
    <ToastProvider>
      <WorkMagnetList forumFallbackTitle="Fixture" magnets={[magnet]} sites={[]} states={{}} onDownload={submit} onOpenDownloads={vi.fn()} sort="discovered" />
    </ToastProvider>,
  )
  return { magnet, submit }
}

describe('98tang attachment actions', () => {
  it('copies the posted magnet to the left of BT Download without starting a job', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
    const prepare = vi.spyOn(api, 'prepareForumTorrent').mockResolvedValueOnce({
      ok: true, info_hash: hash, expires_in_seconds: 900,
    })
    const { magnet, submit } = draw(posted)
    expect(screen.queryByRole('button', { name: /BT/ })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /Parse torrent|解析种子/ }))
    const bt = await screen.findByRole('button', { name: /BT/ })
    expect(prepare).toHaveBeenCalledOnce()
    expect(prepare).toHaveBeenCalledWith(handle)
    expect(submit).not.toHaveBeenCalled()
    const [copy] = screen.getAllByRole('button', { name: /Fixture/ })
    expect(copy.compareDocumentPosition(bt) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    fireEvent.click(copy)
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(posted))
    expect(submit).not.toHaveBeenCalled()
    fireEvent.click(bt)
    expect(submit).toHaveBeenCalledWith(magnet)
    expect(magnet.source_refs[0].uri).toBe(handle)
  })

  it('does not expose a download action while parsing or when a reply is not verified', async () => {
    let resolve!: (value: Awaited<ReturnType<typeof api.prepareForumTorrent>>) => void
    const prepare = vi.spyOn(api, 'prepareForumTorrent').mockImplementationOnce(() =>
      new Promise((done) => { resolve = done }),
    )
    const { submit } = draw(posted, '103')
    const parse = screen.getByRole('button', { name: /Parse torrent|解析种子/ })
    fireEvent.click(parse)
    expect(screen.queryByRole('button', { name: /BT/ })).toBeNull()
    expect((parse as HTMLButtonElement).disabled).toBe(true)
    fireEvent.click(parse)
    expect(prepare).toHaveBeenCalledOnce()
    resolve({ ok: true, info_hash: 'f'.repeat(40), expires_in_seconds: 900 })
    expect(await screen.findByRole('status')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /BT/ })).toBeNull()
    expect(submit).not.toHaveBeenCalled()
  })

  it('removes BT Download again after the verified cache expires', async () => {
    vi.useFakeTimers()
    vi.spyOn(api, 'prepareForumTorrent').mockResolvedValueOnce({
      ok: true, info_hash: hash, expires_in_seconds: 1,
    })
    const { submit } = draw(undefined, '105')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /Parse torrent|解析种子/ })) })
    expect(screen.getByRole('button', { name: /BT/ })).toBeTruthy()
    act(() => { vi.advanceTimersByTime(1_001) })
    expect(screen.queryByRole('button', { name: /BT/ })).toBeNull()
    expect(screen.getByRole('button', { name: /Parse torrent|解析种子/ })).toBeTruthy()
    expect(submit).not.toHaveBeenCalled()
  })

  it('still hides download after a human-verification response', async () => {
    vi.spyOn(api, 'prepareForumTorrent').mockRejectedValueOnce(new Error('Manual verification required'))
    const { submit } = draw(undefined, '104')
    fireEvent.click(screen.getByRole('button', { name: /Parse torrent|解析种子/ }))
    expect(await screen.findByText('Manual verification required')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /BT/ })).toBeNull()
    expect(submit).not.toHaveBeenCalled()
  })

  it('does not show a copy action when the post did not provide a magnetic link', () => {
    draw(undefined, '102')
    expect(screen.queryByRole('button', { name: /Copy magnet|复制磁链/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /BT/ })).toBeNull()
    expect(screen.getByRole('button', { name: /Parse torrent|解析种子/ })).toBeTruthy()
  })
})
