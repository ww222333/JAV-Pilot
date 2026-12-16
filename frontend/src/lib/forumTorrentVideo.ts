import { useSyncExternalStore } from 'react'

import type { DownloadResult, TorrentVideoPreview } from '../types'

const LIMIT = 256
const listeners = new Set<() => void>()
let previews = new Map<string, TorrentVideoPreview>()

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

function snapshot() {
  return previews
}

export function rememberForumTorrentVideo(result: DownloadResult) {
  const hash = result.info_hash.toLowerCase()
  const video = result.torrent_video
  if (!result.ok || !/^[a-f0-9]{40}$/.test(hash) || !video?.name.trim()
    || /[/\\]/.test(video.name) || !Number.isSafeInteger(video.size_bytes) || video.size_bytes <= 0) return
  const next = new Map(previews)
  next.delete(hash)
  next.set(hash, video)
  const oldest = next.keys().next().value
  if (next.size > LIMIT && oldest !== undefined) next.delete(oldest)
  previews = next
  listeners.forEach((listener) => listener())
}

export function useForumTorrentVideos() {
  return useSyncExternalStore(subscribe, snapshot, snapshot)
}
