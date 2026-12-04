import { X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import {
  DownloadTargetSelect,
  type DownloadContentType,
  type DownloadPathMode,
} from './DownloadTargetSelect'
import { Button, IconButton } from './ui'
import { t } from '../lib/i18n'
import '../styles/downloadLayout.css'

/** Ignore the opening click/touch so it cannot activate Confirm. */
const CONFIRM_ARM_MS = 400

export function DownloadConfirmDialog({
  open,
  title,
  summary,
  libraryId,
  contentType,
  confirming = false,
  confirmReady = true,
  confirmLabel,
  pathMode = 'bt',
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
  /** False while target libraries are still loading or otherwise unsafe to submit. */
  confirmReady?: boolean
  confirmLabel?: string
  pathMode?: DownloadPathMode
  onLibraryIdChange: (libraryId: string) => void
  onContentTypeChange: (contentType: DownloadContentType) => void
  onConfirm: () => void
  onClose: () => void
}) {
  const dialogRef = useRef<HTMLDialogElement>(null)
  const [confirmArmed, setConfirmArmed] = useState(false)

  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog) return
    if (open && !dialog.open) dialog.showModal()
    if (!open && dialog.open) dialog.close()
  }, [open])

  useEffect(() => {
    if (!open) {
      setConfirmArmed(false)
      return
    }
    setConfirmArmed(false)
    const timer = window.setTimeout(() => setConfirmArmed(true), CONFIRM_ARM_MS)
    return () => window.clearTimeout(timer)
  }, [open])

  const canConfirm = open && confirmArmed && confirmReady && !confirming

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
        pathMode={pathMode}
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
          disabled={!canConfirm}
          onClick={() => {
            if (!canConfirm) return
            onConfirm()
          }}
          aria-busy={confirming}
        >
          {confirming ? t('正在添加') : (confirmLabel || t('确认下载'))}
        </Button>
      </footer>
    </dialog>
  )
}
