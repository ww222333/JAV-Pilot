import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ArrowUp, Folder, FolderOpen, X } from 'lucide-react'

import { api, ApiError } from '../lib/api'
import { t } from '../lib/i18n'
import '../styles/settings.css'
import { Button, InlineNotice } from './ui'

type BrowsePayload = Awaited<ReturnType<typeof api.browseQbLibraryPath>>

export function LibraryPathPickerButton({
  mountRoot,
  value,
  onPick,
}: {
  mountRoot: string
  value: string
  onPick: (path: string) => void
}) {
  const [open, setOpen] = useState(false)
  if (!mountRoot) return null
  return (
    <>
      <Button type="button" size="small" variant="secondary" onClick={() => setOpen(true)}>
        <FolderOpen aria-hidden="true" />
        {t('选择目录')}
      </Button>
      {open ? (
        <LibraryPathPickerDialog
          mountRoot={mountRoot}
          initialPath={value}
          onClose={() => setOpen(false)}
          onPick={(path) => {
            onPick(path)
            setOpen(false)
          }}
        />
      ) : null}
    </>
  )
}

function LibraryPathPickerDialog({
  mountRoot,
  initialPath,
  onClose,
  onPick,
}: {
  mountRoot: string
  initialPath: string
  onClose: () => void
  onPick: (path: string) => void
}) {
  const dialogRef = useRef<HTMLDialogElement>(null)
  const startPath = initialPath.startsWith(`${mountRoot}/`) || initialPath === mountRoot
    ? initialPath
    : mountRoot
  const [path, setPath] = useState(startPath)
  const [offset, setOffset] = useState(0)
  const [items, setItems] = useState<BrowsePayload['items']>([])

  const browse = useQuery({
    queryKey: ['qb-library-browse', path, offset],
    queryFn: () => api.browseQbLibraryPath(path, offset),
    retry: false,
  })

  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog) return
    if (!dialog.open) dialog.showModal()
  }, [])

  useEffect(() => {
    if (!browse.data?.ok) return
    setItems((current) => (offset === 0 ? browse.data.items : [...current, ...browse.data.items]))
  }, [browse.data, offset])

  function openPath(next: string) {
    setPath(next)
    setOffset(0)
    setItems([])
  }

  return (
    <dialog
      ref={dialogRef}
      className="library-path-picker"
      onClose={onClose}
      onCancel={(event) => {
        event.preventDefault()
        onClose()
      }}
    >
      <div className="library-path-picker-header">
        <div>
          <strong>{t('选择应用内媒体库目录')}</strong>
          <span className="library-path-picker-current" title={path}>{path}</span>
        </div>
        <Button type="button" size="small" variant="ghost" onClick={onClose} aria-label={t('关闭')}>
          <X aria-hidden="true" />
        </Button>
      </div>

      <div className="library-path-picker-toolbar">
        <Button
          type="button"
          size="small"
          variant="secondary"
          disabled={!browse.data?.parent || browse.isFetching}
          onClick={() => browse.data?.parent && openPath(browse.data.parent)}
        >
          <ArrowUp aria-hidden="true" />
          {t('上级')}
        </Button>
        <Button
          type="button"
          size="small"
          variant="secondary"
          disabled={browse.isFetching}
          onClick={() => openPath(mountRoot)}
        >
          {t('回到挂载根')}
        </Button>
      </div>

      {browse.isError ? (
        <InlineNotice tone="danger" role="alert">
          {(browse.error as ApiError | Error).message || t('无法浏览挂载目录')}
        </InlineNotice>
      ) : null}

      <ul className="library-path-picker-list" aria-label={t('子目录')}>
        {items.map((item) => (
          <li key={item.path}>
            <button type="button" onClick={() => openPath(item.path)} disabled={browse.isFetching}>
              <Folder aria-hidden="true" />
              <span>{item.name}</span>
            </button>
          </li>
        ))}
        {!browse.isFetching && !items.length && !browse.isError ? (
          <li className="library-path-picker-empty">{t('此目录下没有子文件夹')}</li>
        ) : null}
      </ul>

      {browse.data?.next !== null && browse.data?.next !== undefined ? (
        <Button
          type="button"
          size="small"
          variant="ghost"
          disabled={browse.isFetching}
          onClick={() => setOffset(browse.data!.next as number)}
        >
          {t('加载更多')}
        </Button>
      ) : null}

      <div className="library-path-picker-footer">
        <Button type="button" variant="ghost" onClick={onClose}>{t('取消')}</Button>
        <Button
          type="button"
          variant="primary"
          disabled={browse.isError}
          onClick={() => onPick(path)}
        >
          {t('选用此目录')}
        </Button>
      </div>
    </dialog>
  )
}
