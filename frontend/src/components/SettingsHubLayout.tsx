import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  BellRing,
  Database,
  KeyRound,
  LogOut,
  ScrollText,
  ServerCog,
  Wrench,
} from 'lucide-react'
import { type ReactNode, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'

import { api } from '../lib/api'
import { clearAuthenticatedDetailPrefetchBatch } from '../lib/detailPrefetchSession'
import { t } from '../lib/i18n'
import { serviceErrorMessage } from '../lib/presentation'
import { useSearchSessions } from '../lib/searchSessions'
import { PageSectionLayout, sectionFromHash, type PageSectionItem } from './PageSectionLayout'
import { useToast } from './ToastProvider'

const SETTINGS_SECTIONS: PageSectionItem[] = [
  { id: 'qbittorrent-settings', label: t('下载器'), icon: ServerCog },
  { id: 'source-settings', label: t('资料源'), icon: Database },
  { id: 'access-settings', label: t('访问控制'), icon: KeyRound },
  { id: 'notification-settings', label: t('通知'), icon: BellRing },
  { id: 'maintenance', label: t('维护'), icon: Wrench },
  { id: 'diagnostic-logs', label: t('诊断日志'), icon: ScrollText },
]

export type SettingsHubKey = (typeof SETTINGS_SECTIONS)[number]['id']

export function settingsSectionFromHash(hash: string): SettingsHubKey {
  return sectionFromHash(hash, SETTINGS_SECTIONS, 'qbittorrent-settings') as SettingsHubKey
}

/** Settings-page-only section menu (download / access / notify / maintenance). */
export function SettingsHubLayout({
  title,
  description,
  actions,
  children,
}: {
  title: string
  description?: string
  actions?: ReactNode
  children: ReactNode
}) {
  const toast = useToast()
  const navigate = useNavigate()
  const location = useLocation()
  const queryClient = useQueryClient()
  const searchSessions = useSearchSessions()
  const auth = useQuery({ queryKey: ['auth'], queryFn: api.authStatus })
  const [loggingOut, setLoggingOut] = useState(false)
  const active = settingsSectionFromHash(location.hash)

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

  return (
    <PageSectionLayout
      title={title}
      description={description}
      actions={actions}
      items={SETTINGS_SECTIONS}
      active={active}
      navLabel={t('设置分类')}
      footer={
        auth.data?.enabled ? (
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
        ) : null
      }
    >
      {children}
    </PageSectionLayout>
  )
}
