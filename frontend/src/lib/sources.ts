import type { SiteCapability, SiteSettings, WorkResult } from '../types'
import { t } from './i18n'

export const METADATA_PROFILES = [
  'javbus',
  'javdb',
  'fc2',
  'fanza',
  'mgs',
  'avbase',
  'fc2db',
  'huangguoai',
  'huangguodrama',
  'crdj91',
  'aihuangdou',
  'javday-manju',
] as const
export const MANJU_METADATA_PROFILES = [
  'huangguoai',
  'huangguodrama',
  'crdj91',
  'aihuangdou',
  'javday-manju',
] as const
export const DEFAULT_IMAGE_CDN_HOSTS: Record<string, string[]> = {
  huangguoai: ['pic.qnlycc.cn', 'pic.elcvgx.com', 'pic.adjykj.com'],
  crdj91: ['pic.qnlycc.cn', 'pic.elcvgx.com', 'pic.adjykj.com'],
  aihuangdou: ['pic.qnlycc.cn', 'pic.elcvgx.com', 'pic.adjykj.com'],
  'javday-manju': ['img.javday.app'],
  huangguodrama: [],
}
export const SEARCH_PARSER_PROFILES = new Set<string>([...METADATA_PROFILES, 'torznab', 'torznab-private', '98tang'])
export const SEARCH_CAPABILITIES: SiteCapability[] = ['metadata_search', 'metadata_detail', 'torrent_search']
export const PROFILE_LABELS: Record<string, string> = {
  javbus: 'JavBus', javdb: 'JavDB', fc2: t('FC2（AVSOX + 官方 + PPV DataBank）'),
  fanza: 'FANZA', mgs: 'MGS', avbase: 'AVBase', fc2db: 'FC2DB',
  huangguoai: '黄果短剧',
  huangguodrama: '黄果短剧库',
  crdj91: '91成人短剧',
  aihuangdou: '黄豆短剧',
  'javday-manju': 'JAVDAY漫剧',
  torznab: t('Torznab 种子索引'),
  '98tang': '98堂',
  'torznab-private': t('私有 PT 索引'),
}

export function isManjuMetadataProfile(profile: string | null | undefined): boolean {
  return Boolean(profile && (MANJU_METADATA_PROFILES as readonly string[]).includes(profile))
}

export function isTorznabProfile(profile: string | null | undefined): boolean {
  return profile === 'torznab' || profile === 'torznab-private'
}

/** True when any source can drive online-watch / Web download (not torrent-only). */
export function workOffersWebActions(
  result: WorkResult,
  sites: readonly SiteSettings[],
): boolean {
  const byId = new Map(sites.map((site) => [site.id, site]))
  return result.sources.some((source) => {
    const site = byId.get(source.source_id)
    if (!site) return false
    if (site.parser_profile === '98tang') return false
    return site.capabilities.some((capability) => capability !== 'torrent_search')
  })
}

export function prioritizeMetadataWorks(results: readonly WorkResult[]): WorkResult[] {
  const priorities: Record<string, number> = { javbus: 0, javdb: 1, fc2: 2 }
  const priority = (work: WorkResult) => Math.min(3, ...work.sources.map((source) => (
    priorities[source.detail_provider || source.source_id] ?? 3
  )))
  return [...results].sort((left, right) => priority(left) - priority(right))
}

export function profileCapabilities(profile: string): SiteCapability[] {
  if (profile === '98tang') return ['torrent_search', 'collection']
  if (isTorznabProfile(profile)) return ['torrent_search']
  if (profile === 'fc2db') return ['metadata_detail']
  return ['metadata_search', 'metadata_detail']
}
