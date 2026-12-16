import { useSyncExternalStore } from 'react'

import type { TorrentVideoPreview, WorkMagnet } from '../types'
import { api, ApiError } from './api'
import { t } from './i18n'

type Preparation =
  | { phase: 'loading' }
  | { phase: 'error'; error: string }
  | { phase: 'ready'; expiresAt: number; video?: TorrentVideoPreview }

const listeners = new Set<() => void>()
let preparations = new Map<string, Preparation>()
let expireTimer: number | undefined

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

function snapshot() {
  return preparations
}

function publish(next: Map<string, Preparation>) {
  preparations = next
  listeners.forEach((listener) => listener())
  if (expireTimer !== undefined) window.clearTimeout(expireTimer)
  const expires = [...next.values()]
    .filter((entry) => entry.phase === 'ready')
    .map((entry) => entry.expiresAt)
  if (!expires.length) {
    expireTimer = undefined
    return
  }
  expireTimer = window.setTimeout(() => {
    const now = Date.now()
    publish(new Map([...preparations].filter(([, entry]) => entry.phase !== 'ready' || entry.expiresAt > now)))
  }, Math.max(0, Math.min(...expires) - Date.now()))
}

function setPreparation(key: string, state?: Preparation) {
  const next = new Map(preparations)
  next.delete(key)
  if (state) next.set(key, state)
  if (next.size > 256) {
    const oldest = [...next].find(([, entry]) => entry.phase !== 'loading')
    if (oldest) next.delete(oldest[0])
  }
  publish(next)
}

export function isForumTorrent(magnet: WorkMagnet) {
  // Forum results are real magnets and use the normal qB submission path.
  return false
}

export function forumTorrentKey(magnet: WorkMagnet): string {
  if (!isForumTorrent(magnet) || !/^[a-f0-9]{40}$/i.test(magnet.info_hash)) return ''
  try {
    const parsed = new URL(magnet.source_refs[0].uri)
    const tids = parsed.searchParams.getAll('x.98tang')
    return parsed.protocol === 'magnet:' && tids.length === 1 && /^[0-9]{1,15}$/.test(tids[0])
      ? tids[0] + ':' + magnet.info_hash.toLowerCase()
      : ''
  } catch {
    return ''
  }
}

export function useForumTorrentPreparations() {
  return useSyncExternalStore(subscribe, snapshot, snapshot)
}

export function forumPreparation(magnet: WorkMagnet, entries: ReadonlyMap<string, Preparation> = preparations) {
  const value = entries.get(forumTorrentKey(magnet))
  return value?.phase === 'ready' && value.expiresAt <= Date.now() ? undefined : value
}

export function clearExpiredForumTorrent(magnet: WorkMagnet, error: unknown): boolean {
  if (!(error instanceof ApiError) || error.code !== 'forum98_prepare_required') return false
  const key = forumTorrentKey(magnet)
  if (key) setPreparation(key)
  return Boolean(key)
}

export async function parseForumTorrent(magnet: WorkMagnet) {
  const key = forumTorrentKey(magnet)
  const previous = forumPreparation(magnet)
  if (!key || previous?.phase === 'loading' || previous?.phase === 'ready') return
  setPreparation(key, { phase: 'loading' })
  const fallback = t('种子解析失败')
  try {
    const result = await api.prepareForumTorrent(magnet.source_refs[0].uri)
    if (!result.ok || result.info_hash !== magnet.info_hash.toLowerCase()
      || !Number.isInteger(result.expires_in_seconds) || result.expires_in_seconds < 1) throw new Error(fallback)
    setPreparation(key, {
      phase: 'ready',
      expiresAt: Date.now() + Math.min(result.expires_in_seconds, 900) * 1000,
      video: result.torrent_video ?? undefined,
    })
  } catch (error) {
    setPreparation(key, { phase: 'error', error: (error as Error).message || fallback })
  }
}
