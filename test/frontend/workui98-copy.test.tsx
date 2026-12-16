import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ToastProvider } from '../../frontend/src/components/ToastProvider'
import { WorkMagnetList } from '../../frontend/src/pages/WorkUi'
import type { WorkMagnet } from '../../frontend/src/types'

const hash = '1'.repeat(40)
const posted = 'magnet:?xt=urn:btih:' + hash + '&dn=Fixture&tr=udp%3A%2F%2Ftracker.example%3A1234'
const handle = 'magnet:?xt=urn:btih:' + hash + '&x.98tang=101'
const originalClipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard')

afterEach(() => {
  cleanup()
  if (originalClipboard) {
    Object.defineProperty(navigator, 'clipboard', originalClipboard)
  } else {
    Reflect.deleteProperty(navigator, 'clipboard')
  }
})

function draw(postedMagnet?: string) {
  const magnet: WorkMagnet = {
    info_hash: hash, display_name: 'Fixture', size_bytes: null,
    source_refs: [{
      source_id: '98tang', uri: handle, posted_magnet: postedMagnet,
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
    const { magnet, submit } = draw(posted)
    const [copy] = screen.getAllByRole('button', { name: /Fixture/ })
    const bt = screen.getByText(/BT/).closest('button')!
    expect(copy.compareDocumentPosition(bt) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    fireEvent.click(copy)
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(posted))
    expect(submit).not.toHaveBeenCalled()
    fireEvent.click(bt)
    expect(submit).toHaveBeenCalledWith(magnet)
    expect(magnet.source_refs[0].uri).toBe(handle)
  })

  it('does not show a copy action when the post did not provide a magnetic link', () => {
    draw()
    expect(screen.queryAllByRole('button', { name: /Fixture/ })).toHaveLength(1)
    expect(screen.getByText(/BT/).closest('button')).not.toBeNull()
  })
})
