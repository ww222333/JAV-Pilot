import { X } from 'lucide-react'
import { useEffect, useRef } from 'react'

import {
  DownloadTargetSelect,
  type DownloadContentType,
} from './DownloadTargetSelect'
import { Button, IconButton } from './ui'
import { t } from '../lib/i18n'
import '../styles/downloadLayout.css'

export function DownloadConfirmDialog({
  open,
  title,
  summary,
  libraryId,
  contentType,
  confirming = false,
  confirmLabel,
  onLibraryIdChange,
  onContentTypeChange,
  onConfirm,
  onClose,
}: {
  open: boolean
  title: string
  summary?: string
  libraryId: string
  contentType: DownloadContentType
  confirming?: boolean
  confirmLabel?: string
  onLibraryIdChange: (libraryId: string) => void
  onContentTypeChange: (contentType: DownloadContentType) => void
  onConfirm: () => void
  onClose: () => void
}) {
  const dialogRef = useRef<HTMLDialogElement>(null)

  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog) return
    if (open && !dialog.open) dialog.showModal()
    if (!open && dialog.open) dialog.close()
  }, [open])

  if (!open) return null

  return (
    <dialog
      ref={dialogRef}
      className="download-confirm-dialog"
      aria-labelledby="download-confirm-title"
      onCancel={(event) => {
        event.preventDefault()
        if (!confirming) onClose()
      }}
    >
      <header>
        <h2 id="download-confirm-title">{title}</h2>
        <IconButton label={t('关闭')} disabled={confirming} onClick={onClose}>
          <X aria-hidden="true" />
        </IconButton>
      </header>
      {summary ? <p className="download-confirm-summary">{summary}</p> : null}
      <DownloadTargetSelect
        libraryId={libraryId}
        contentType={contentType}
        onLibraryIdChange={onLibraryIdChange}
        onContentTypeChange={onContentTypeChange}
      />
      <footer>
        <Button type="button" variant="ghost" disabled={confirming} onClick={onClose}>
          {t('取消')}
        </Button>
        <Button
          type="button"
          variant="primary"
          disabled={confirming}
          onClick={onConfirm}
          aria-busy={confirming}
        >
          {confirming ? t('正在添加') : (confirmLabel || t('确认下载'))}
        </Button>
      </footer>
    </dialog>
  )
}
