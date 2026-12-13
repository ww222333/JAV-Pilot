import { Check, X } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'

import { Button, IconButton } from './ui'
import { t } from '../lib/i18n'
import {
  buildMergedSource,
  countMergeChanges,
  displayMergeValue,
  fieldsWithAnyValue,
  getSourceFieldValue,
  groupFieldCandidates,
  mergeFieldLabel,
  mergeMapsEqual,
  type MergeFieldId,
  type MergeFieldValue,
  type SourceMergeMap,
} from '../lib/sourceMerge'
import type { SiteSettings, WorkResult } from '../types'
import { StableImage } from '../pages/WorkUi'
import '../styles/sourceCompare.css'

function siteLabel(sourceId: string, sites: readonly SiteSettings[]): string {
  const match = sites.find((site) => site.id === sourceId)
  const name = match?.name?.trim()
  return name || sourceId
}

function sourceLabels(sourceIds: readonly string[], sites: readonly SiteSettings[]): string {
  return sourceIds.map((id) => siteLabel(id, sites)).join(', ')
}

function ValuePreview({ value }: { value: MergeFieldValue }) {
  if (value.kind === 'image') {
    return (
      <StableImage
        src={value.thumbnail_url || value.url}
        alt=""
        loading="lazy"
        referrerPolicy="no-referrer"
      />
    )
  }
  return <span title={displayMergeValue(value)}>{displayMergeValue(value)}</span>
}

export function SourceCompareModal({
  open,
  work,
  sites,
  appliedMap,
  onApply,
  onClose,
}: {
  open: boolean
  work: WorkResult
  sites: readonly SiteSettings[]
  appliedMap: SourceMergeMap
  onApply: (map: SourceMergeMap) => void
  onClose: () => void
}) {
  const dialogRef = useRef<HTMLDialogElement>(null)
  const [draft, setDraft] = useState<SourceMergeMap>(appliedMap)
  const sources = work.sources
  const fields = useMemo(() => fieldsWithAnyValue(sources), [sources])
  const changed = !mergeMapsEqual(appliedMap, draft)
  const changeCount = countMergeChanges(appliedMap, draft)
  const preview = useMemo(() => buildMergedSource(work, draft), [work, draft])

  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog) return
    if (open && !dialog.open) dialog.showModal()
    if (!open && dialog.open) dialog.close()
  }, [open])

  useEffect(() => {
    if (open) setDraft(appliedMap)
  }, [open, appliedMap])

  function selectField(field: MergeFieldId, sourceId: string) {
    setDraft((current) => ({ ...current, [field]: sourceId }))
  }

  function resultValue(field: MergeFieldId): MergeFieldValue | null {
    return getSourceFieldValue(preview, field)
  }

  function resultSourceLabel(field: MergeFieldId): string {
    const sourceId = draft[field]
    if (!sourceId) return t('当前')
    return siteLabel(sourceId, sites)
  }

  return (
    <dialog
      ref={dialogRef}
      className="source-compare-dialog"
      aria-labelledby="source-compare-title"
      onCancel={(event) => {
        event.preventDefault()
        onClose()
      }}
    >
      <header>
        <h2 id="source-compare-title">
          {t('对比来源')}
          {work.title || work.code ? ` — ${work.title || work.code}` : ''}
        </h2>
        <IconButton label={t('关闭')} onClick={onClose}>
          <X aria-hidden="true" />
        </IconButton>
      </header>

      <div className="source-compare-body">
        <section className="source-compare-pane" aria-label={t('结果')}>
          <div className="source-compare-pane-head">
            <span>{t('结果')}</span>
          </div>
          <div className="source-compare-pane-scroll">
            {fields.length === 0 ? (
              <p className="source-compare-empty">{t('没有可对比的字段')}</p>
            ) : (
              <dl>
                {fields.map((field) => {
                  const value = resultValue(field)
                  if (!value) return null
                  return (
                    <div className="source-compare-result-row" key={field}>
                      <dt>{t(mergeFieldLabel(field))}</dt>
                      <dd>
                        <ValuePreview value={value} />
                      </dd>
                      <span className="source-compare-badge">{resultSourceLabel(field)}</span>
                    </div>
                  )
                })}
              </dl>
            )}
          </div>
        </section>

        <section className="source-compare-pane" aria-label={t('对比')}>
          <div className="source-compare-pane-head">
            <span>{t('对比')}</span>
            <span>
              {sources.map((source) => siteLabel(source.source_id, sites)).join(', ')}
            </span>
          </div>
          <div className="source-compare-pane-scroll">
            {fields.map((field) => {
              const groups = groupFieldCandidates(sources, field)
              if (!groups.length) return null
              const selected = draft[field] || ''
              return (
                <div className="source-compare-field" key={field}>
                  <h3>{t(mergeFieldLabel(field))}</h3>
                  <div className="source-compare-options" role="listbox" aria-label={t(mergeFieldLabel(field))}>
                    {groups.map((group) => {
                      const isSelected = group.sourceIds.includes(selected)
                      const pickId = group.sourceIds[0]
                      return (
                        <button
                          type="button"
                          role="option"
                          aria-selected={isSelected}
                          className={`source-compare-option${isSelected ? ' is-selected' : ''}`}
                          key={group.key}
                          onClick={() => selectField(field, pickId)}
                        >
                          <span className="source-compare-option-sources" title={sourceLabels(group.sourceIds, sites)}>
                            {sourceLabels(group.sourceIds, sites)}
                            {group.value.kind === 'image' ? ` (${group.sourceIds.length})` : ''}
                          </span>
                          <span className="source-compare-option-value">
                            <ValuePreview value={group.value} />
                          </span>
                          <span className="source-compare-check" aria-hidden="true">
                            <Check size={14} />
                          </span>
                        </button>
                      )
                    })}
                  </div>
                </div>
              )
            })}
          </div>
        </section>
      </div>

      <footer className="source-compare-footer">
        <span className="source-compare-footer-status">
          {changed ? t('已修改 {count} 项', { count: changeCount }) : t('无修改')}
        </span>
        <div className="source-compare-footer-actions">
          <Button type="button" variant="secondary" onClick={onClose}>
            {t('取消')}
          </Button>
          <Button
            type="button"
            disabled={!changed}
            onClick={() => {
              onApply(draft)
              onClose()
            }}
          >
            {t('应用合并')}
          </Button>
        </div>
      </footer>
    </dialog>
  )
}
