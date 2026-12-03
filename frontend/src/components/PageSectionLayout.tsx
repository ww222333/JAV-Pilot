import { type LucideIcon } from 'lucide-react'
import { type KeyboardEvent, type ReactNode } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'

import { t } from '../lib/i18n'
import { PageHeader } from './ui'

import '../styles/settings.css'

export interface PageSectionItem {
  id: string
  label: string
  icon: LucideIcon
}

/** Page-local section tabs (hash) — not a shared cross-page settings hub. */
export function PageSectionLayout({
  title,
  description,
  actions,
  items,
  active,
  navLabel = t('设置分类'),
  footer,
  children,
}: {
  title: string
  description?: string
  actions?: ReactNode
  items: readonly PageSectionItem[]
  active: string
  navLabel?: string
  footer?: ReactNode
  children: ReactNode
}) {
  const location = useLocation()
  const navigate = useNavigate()

  function activate(id: string) {
    navigate({ pathname: location.pathname, search: location.search, hash: `#${id}` }, { replace: true })
  }

  function handleTabKeyDown(event: KeyboardEvent<HTMLAnchorElement>, id: string) {
    const currentIndex = items.findIndex((item) => item.id === id)
    if (currentIndex < 0) return
    let nextIndex: number | null = null
    if (event.key === 'ArrowRight' || event.key === 'ArrowDown') nextIndex = (currentIndex + 1) % items.length
    if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') {
      nextIndex = (currentIndex - 1 + items.length) % items.length
    }
    if (event.key === 'Home') nextIndex = 0
    if (event.key === 'End') nextIndex = items.length - 1
    if (nextIndex === null) return
    event.preventDefault()
    const next = items[nextIndex]
    document.getElementById(`page-section-tab-${next.id}`)?.focus()
    activate(next.id)
  }

  return (
    <div className="page settings-page">
      <PageHeader title={title} description={description} actions={actions} />
      <div className="settings-layout">
        <nav className="settings-index" aria-label={navLabel} role="tablist">
          {items.map(({ id, label, icon: Icon }) => {
            const selected = active === id
            return (
              <Link
                key={id}
                replace
                id={`page-section-tab-${id}`}
                to={{ pathname: location.pathname, search: location.search, hash: `#${id}` }}
                role="tab"
                aria-selected={selected}
                aria-controls={id}
                tabIndex={selected ? 0 : -1}
                onKeyDown={(event) => handleTabKeyDown(event, id)}
              >
                <Icon aria-hidden="true" />
                <span>{label}</span>
              </Link>
            )
          })}
          {footer}
        </nav>
        <div className="settings-content">{children}</div>
      </div>
    </div>
  )
}

export function sectionFromHash(hash: string, items: readonly PageSectionItem[], fallback: string): string {
  const candidate = hash.replace(/^#/, '')
  return items.some((item) => item.id === candidate) ? candidate : fallback
}
