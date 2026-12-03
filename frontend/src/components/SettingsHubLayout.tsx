import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  BellRing,
  Database,
  Globe2,
  KeyRound,
  LogOut,
  ScrollText,
  ServerCog,
  SlidersHorizontal,
  Wrench,
  type LucideIcon,
} from 'lucide-react'
import { type KeyboardEvent, type ReactNode, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'

import { api } from '../lib/api'
import { clearAuthenticatedDetailPrefetchBatch } from '../lib/detailPrefetchSession'
import { t } from '../lib/i18n'
import { serviceErrorMessage } from '../lib/presentation'
import { useSearchSessions } from '../lib/searchSessions'
import { useToast } from './ToastProvider'
import { PageHeader } from './ui'

import '../styles/settings.css'

export type SettingsHubKey =
  | 'workflow-defaults'
  | 'sites'
  | 'qbittorrent-settings'
  | 'source-settings'
  | 'access-settings'
  | 'notification-settings'
  | 'maintenance'
  | 'diagnostic-logs'

const HUB_ITEMS: Array<{ key: SettingsHubKey; label: string; to: string; icon: LucideIcon }> = [
  { key: 'workflow-defaults', label: t('工作流默认参数'), to: '/workflow-defaults', icon: SlidersHorizontal },
  { key: 'sites', label: t('站点'), to: '/sites', icon: Globe2 },
  { key: 'qbittorrent-settings', label: t('下载器'), to: '/settings#qbittorrent-settings', icon: ServerCog },
  { key: 'source-settings', label: t('资料源'), to: '/settings#source-settings', icon: Database },
  { key: 'access-settings', label: t('访问控制'), to: '/settings#access-settings', icon: KeyRound },
  { key: 'notification-settings', label: t('通知'), to: '/settings#notification-settings', icon: BellRing },
  { key: 'maintenance', label: t('维护'), to: '/settings#maintenance', icon: Wrench },
  { key: 'diagnostic-logs', label: t('诊断日志'), to: '/settings#diagnostic-logs', icon: ScrollText },
]

export function SettingsHubLayout({
  active,
  title,
  description,
  actions,
  children,
}: {
  active: SettingsHubKey
  title: string
  description?: string
  actions?: ReactNode
  children: ReactNode
}) {
  const toast = useToast()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const searchSessions = useSearchSessions()
  const auth = useQuery({ queryKey: ['auth'], queryFn: api.authStatus })
  const [loggingOut, setLoggingOut] = useState(false)

  async function logout() {
    if (loggingOut) return
    setLoggingOut(true)
    try {
      const cleanupResults = await Promise.allSettled([
        searchSessions.clearSessions(),
        clearAuthenticatedDetailPrefetchBatch(),
      ])
      const cleanupFailure = cleanupResults.find((result) => result.status === 'rejected')
      if (cleanupFailure?.status === 'rejected') throw cleanupFailure.reason
      await api.logout()
      queryClient.clear()
      toast.push(t('已退出登录'), 'success')
      navigate('/login', { replace: true })
    } catch (error) {
      toast.push(
        t('退出登录失败：{value}', {
          value: serviceErrorMessage(error, t('无法结束当前登录会话，请稍后重试')),
        }),
        'error',
      )
    } finally {
      setLoggingOut(false)
    }
  }

  function handleTabKeyDown(event: KeyboardEvent<HTMLAnchorElement>, key: SettingsHubKey) {
    const currentIndex = HUB_ITEMS.findIndex((item) => item.key === key)
    let nextIndex: number | null = null
    if (event.key === 'ArrowRight' || event.key === 'ArrowDown') nextIndex = (currentIndex + 1) % HUB_ITEMS.length
    if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') {
      nextIndex = (currentIndex - 1 + HUB_ITEMS.length) % HUB_ITEMS.length
    }
    if (event.key === 'Home') nextIndex = 0
    if (event.key === 'End') nextIndex = HUB_ITEMS.length - 1
    if (nextIndex === null) return
    event.preventDefault()
    const next = HUB_ITEMS[nextIndex]
    document.getElementById(`settings-hub-tab-${next.key}`)?.focus()
    navigate(next.to)
  }

  return (
    <div className="page settings-page">
      <PageHeader title={title} description={description} actions={actions} />
      <div className="settings-layout">
        <nav className="settings-index" aria-label={t('设置分类')} role="tablist">
          {HUB_ITEMS.map(({ key, label, to, icon: Icon }) => {
            const selected = active === key
            return (
              <Link
                key={key}
                id={`settings-hub-tab-${key}`}
                to={to}
                role="tab"
                aria-selected={selected}
                tabIndex={selected ? 0 : -1}
                onKeyDown={(event) => handleTabKeyDown(event, key)}
              >
                <Icon aria-hidden="true" />
                <span>{label}</span>
              </Link>
            )
          })}
          {auth.data?.enabled ? (
            <button
              type="button"
              className="settings-index-logout"
              onClick={() => void logout()}
              disabled={loggingOut}
              aria-busy={loggingOut}
            >
              <LogOut aria-hidden="true" />
              <span>{loggingOut ? t('正在退出') : t('退出登录')}</span>
            </button>
          ) : null}
        </nav>
        <div className="settings-content">{children}</div>
      </div>
    </div>
  )
}
