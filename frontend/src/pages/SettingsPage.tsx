import '../styles/settings.css'
import { useIsFetching, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { BellRing, Database, KeyRound, RefreshCw, Save, ScrollText, ServerCog, Wrench } from 'lucide-react'
import { type FormEvent, useEffect, useRef, useState } from 'react'
import { useLocation } from 'react-router-dom'

import { LibraryPathPickerButton } from '../components/LibraryPathPicker'
import { SettingsHubLayout, settingsSectionFromHash } from '../components/SettingsHubLayout'
import { useToast } from '../components/ToastProvider'
import { Button, Field, IconButton, InlineNotice, SkeletonRows, StatusBadge, Toggle } from '../components/ui'
import { api } from '../lib/api'
import { SourceSettings } from './SourceSettings'
import { DiagnosticLogPanel } from './DiagnosticLogPanel'
import { HistoryMaintenancePanel } from './HistoryMaintenancePanel'
import { NotificationSettingsPanel } from './NotificationSettingsPanel'
import { t } from '../lib/i18n'
import { serverText } from '../lib/serverTexts'

interface QbLibraryForm {
  id: string
  name: string
  category: string
  tags: string
  save_path: string
  library_path: string
  app_library_path: string
  web_download_path: string
  kind: 'jav' | 'domestic' | 'tv'
}

interface QbForm {
  url: string
  username: string
  password: string
  libraries: QbLibraryForm[]
  clearPassword: boolean
}

function defaultAppLibraryPath(index: number, mountRoot = ''): string {
  const root = mountRoot.replace(/\/+$/, '')
  if (root) {
    return index === 0 ? `${root}/日本` : `${root}/库${index + 1}`
  }
  return '/media/JAV'
}

function emptyLibrary(index = 0, mountRoot = ''): QbLibraryForm {
  if (index === 0) {
    return {
      id: 'jav',
      name: '日本',
      category: 'jav',
      tags: 'jav-pilot',
      save_path: '/downloads/jav/日本',
      library_path: '',
      app_library_path: defaultAppLibraryPath(0, mountRoot),
      web_download_path: '',
      kind: 'jav',
    }
  }
  return {
    id: `lib${index + 1}`,
    name: t('新媒体库'),
    category: `lib${index + 1}`,
    tags: 'jav-pilot',
    save_path: `/downloads/jav/${index + 1}`,
    library_path: '',
    app_library_path: defaultAppLibraryPath(index, mountRoot),
    web_download_path: '',
    kind: 'jav',
  }
}

const emptyQbForm: QbForm = {
  url: '',
  username: '',
  password: '',
  libraries: [emptyLibrary(0)],
  clearPassword: false,
}

/** Old tab anchors that now live in another tab. */
const legacySectionIds: Record<string, string> = {
  'runtime-status': 'maintenance',
}

export function SettingsPage() {
  const toast = useToast()
  const location = useLocation()
  const queryClient = useQueryClient()
  const runtime = useQuery({ queryKey: ['runtime'], queryFn: api.runtime })
  const auth = useQuery({ queryKey: ['auth'], queryFn: api.authStatus })
  const downloader = useQuery({
    queryKey: ['downloader-status'],
    queryFn: api.downloaderStatus,
  })
  const historyStatusFetching = useIsFetching({ queryKey: ['history-status'] }) > 0
  const [qbForm, setQbForm] = useState<QbForm>(emptyQbForm)
  const qbEditRevision = useRef(0)
  const qbDirty = useRef(false)
  function updateQbForm(value: QbForm) {
    qbEditRevision.current += 1
    qbDirty.current = true
    setQbForm(value)
  }
  const [passwordForm, setPasswordForm] = useState({
    current: '',
    next: '',
    confirm: '',
    username: 'admin',
  })

  useEffect(() => {
    const qb = runtime.data?.config.qbittorrent
    if (!qb || qbDirty.current) return
    const mountRoot = qb.library_mount_root || ''
    const fallbackApp = defaultAppLibraryPath(0, mountRoot)
    const libraries = Array.isArray(qb.libraries) && qb.libraries.length
      ? qb.libraries.map((item, index) => ({
          id: item.id || 'jav',
          name: item.name || item.id || '日本',
          category: item.category || 'jav',
          tags: item.tags || 'jav-pilot',
          save_path: item.save_path || `/downloads/jav/${item.name || '日本'}`,
          library_path: item.library_path || '',
          app_library_path: item.app_library_path || defaultAppLibraryPath(index, mountRoot),
          web_download_path: item.web_download_path || '',
          kind: (item.kind === 'domestic' || item.kind === 'tv' ? item.kind : 'jav') as 'jav' | 'domestic' | 'tv',
        }))
      : [{
          id: 'jav',
          name: '日本',
          category: qb.category || 'jav',
          tags: qb.tags || 'jav-pilot',
          save_path: qb.save_path || '/downloads/jav/日本',
          library_path: qb.library_path || '',
          app_library_path: qb.app_library_path || fallbackApp,
          web_download_path: '',
          kind: 'jav' as const,
        }]
    setQbForm((current) => ({
      ...current,
      url: qb.url || '',
      username: qb.username || '',
      libraries,
      password: '',
      clearPassword: false,
    }))
  }, [runtime.data])
  useEffect(() => {
    const username = auth.data?.username
    if (username)
      setPasswordForm((current) => ({
        ...current,
        username,
      }))
  }, [auth.data])

  const saveQb = useMutation({
    mutationFn: ({ form }: { form: QbForm; revision: number }) =>
      api.saveQbittorrent({
        url: form.url.trim(),
        username: form.username.trim(),
        password: form.password,
        password_action: form.clearPassword ? 'clear' : form.password ? 'set' : 'keep',
        libraries: form.libraries.map((item) => ({
          id: item.id.trim().toLowerCase(),
          name: item.name.trim(),
          category: item.category.trim(),
          tags: item.tags.trim(),
          save_path: item.save_path.trim(),
          library_path: item.library_path.trim(),
          app_library_path: item.app_library_path.trim(),
          web_download_path: item.web_download_path.trim(),
          kind: item.kind || 'jav',
        })),
      }),
    onSuccess: (_value, submission) => {
      const current = qbEditRevision.current === submission.revision
      if (current) qbDirty.current = false
      if (current) setQbForm((current) => ({
        ...current,
        password: '',
        clearPassword: false,
      }))
      toast.push(current ? t('qBittorrent 设置已保存') : t('qBittorrent 设置已保存，当前仍有未保存修改'), 'success')
      void queryClient.invalidateQueries({ queryKey: ['runtime'] })
      void queryClient.invalidateQueries({ queryKey: ['downloader-status'] })
      void queryClient.invalidateQueries({ queryKey: ['downloads'] })
    },
    onError: (error) => toast.push((error as Error).message, 'error'),
  })
  const changePassword = useMutation({
    mutationFn: () =>
      api.changePassword({
        username: passwordForm.username.trim() || 'admin',
        current_password: passwordForm.current,
        new_password: passwordForm.next,
      }),
    onSuccess: (value) => {
      setPasswordForm((current) => ({
        ...current,
        current: '',
        next: '',
        confirm: '',
      }))
      queryClient.setQueryData(['auth'], { ...value.auth, authenticated: true })
      toast.push(t('WebUI 账号密码已更新'), 'success')
    },
    onError: (error) => toast.push((error as Error).message, 'error'),
  })

  function submitPassword(event: FormEvent) {
    event.preventDefault()
    if (passwordForm.next.length < 12) {
      toast.push(t('新密码至少需要 12 个字符'), 'error')
      return
    }
    if (passwordForm.next !== passwordForm.confirm) {
      toast.push(t('两次输入的新密码不一致'), 'error')
      return
    }
    changePassword.mutate()
  }

  const activeSection = settingsSectionFromHash(
    legacySectionIds[location.hash.replace(/^#/, '')]
      ? `#${legacySectionIds[location.hash.replace(/^#/, '')]}`
      : location.hash,
  )


  if (runtime.isLoading)
    return (
      <div className="page">
        <SkeletonRows count={5} />
      </div>
    )

  const qb = runtime.data?.config.qbittorrent
  const securityFindings = auth.data?.security?.findings ?? []
  const criticalSecurityFindings = securityFindings.filter((finding) => finding.severity === 'critical').length
  return (
    <SettingsHubLayout
      title={t('系统设置')}
      description={t('下载器、访问控制、通知与系统维护')}
    >
      {runtime.isError ? <InlineNotice tone="danger">{(runtime.error as Error).message}</InlineNotice> : null}
          <section
            className="settings-section"
            id="qbittorrent-settings"
            role="tabpanel"
            aria-labelledby="page-section-tab-qbittorrent-settings"
            hidden={activeSection !== 'qbittorrent-settings'}
          >
            <div className="settings-section-header">
              <div>
                <ServerCog aria-hidden="true" />
                <div>
                  <h2>qBittorrent</h2>
                  <span>{t('Web API、隔离分类与下载目录')}</span>
                </div>
              </div>
              <div className="settings-section-actions">
                <StatusBadge tone={downloader.data?.ok ? 'success' : downloader.data?.configured ? 'warning' : 'neutral'}>
                  {downloader.data?.ok ? downloader.data.version || t('在线') : downloader.data?.auth_required ? t('等待密码') : downloader.data?.configured ? t('连接异常') : t('未配置')}
                </StatusBadge>
                <Button size="small" variant="ghost" onClick={() => void downloader.refetch()} disabled={downloader.isFetching}>
                  <RefreshCw className={downloader.isFetching ? 'spin' : ''} aria-hidden="true" />
                  {t('检测连接')}
                </Button>
              </div>
            </div>
            {downloader.data?.error && downloader.data.configured ? <InlineNotice tone="warning">{downloader.data.error}</InlineNotice> : null}
            <form
              className="settings-form-grid"
              onSubmit={(event) => {
                event.preventDefault()
                saveQb.mutate({ form: { ...qbForm }, revision: qbEditRevision.current })
              }}
            >
              <Field label={t('Web API 地址')} className="field-span-2">
                <input type="url" value={qbForm.url} onChange={(event) => updateQbForm({ ...qbForm, url: event.target.value })} placeholder="http://jav-pilot-qbittorrent:8080" required />
              </Field>
              <Field label={t('账号')}>
                <input value={qbForm.username} onChange={(event) => updateQbForm({ ...qbForm, username: event.target.value })} autoComplete="username" />
              </Field>
              <Field label={t('密码')} hint={qb?.has_password ? t('已配置，留空保持不变') : undefined}>
                <input
                  type="password"
                  value={qbForm.password}
                  onChange={(event) =>
                    updateQbForm({
                      ...qbForm,
                      password: event.target.value,
                      clearPassword: false,
                    })
                  }
                  disabled={qbForm.clearPassword}
                  autoComplete="new-password"
                />
              </Field>
              <div className="field-span-full qb-library-list" aria-label={t('媒体库列表')}>
                {qbForm.libraries.map((library, index) => (
                  <div className="qb-library-card" key={`${library.id}-${index}`}>
                    <div className="qb-library-card-header">
                      <strong>{t('媒体库 {index}', { index: index + 1 })} · {library.name || library.id}</strong>
                      {qbForm.libraries.length > 1 ? (
                        <Button
                          type="button"
                          size="small"
                          variant="ghost"
                          onClick={() =>
                            updateQbForm({
                              ...qbForm,
                              libraries: qbForm.libraries.filter((_, itemIndex) => itemIndex !== index),
                            })
                          }
                        >
                          {t('删除')}
                        </Button>
                      ) : null}
                    </div>
                    <div className="settings-form-grid qb-library-card-grid">
                      <Field label={t('媒体库名称')}>
                        <input
                          value={library.name}
                          onChange={(event) => {
                            const libraries = qbForm.libraries.map((item, itemIndex) =>
                              itemIndex === index ? { ...item, name: event.target.value } : item,
                            )
                            updateQbForm({ ...qbForm, libraries })
                          }}
                          required
                        />
                      </Field>
                      <Field label={t('媒体库 ID')} hint={t('小写字母开头，保存后尽量不要改')}>
                        <input
                          value={library.id}
                          onChange={(event) => {
                            const libraries = qbForm.libraries.map((item, itemIndex) =>
                              itemIndex === index ? { ...item, id: event.target.value } : item,
                            )
                            updateQbForm({ ...qbForm, libraries })
                          }}
                          pattern="[a-z][a-z0-9_-]{0,31}"
                          required
                        />
                      </Field>
                      <Field label={t('qB 分类名称')} hint={t('必填；与 qBittorrent 里显示的分类名一致，该库新任务固定使用此分类')}>
                        <input
                          value={library.category}
                          onChange={(event) => {
                            const libraries = qbForm.libraries.map((item, itemIndex) =>
                              itemIndex === index ? { ...item, category: event.target.value } : item,
                            )
                            updateQbForm({ ...qbForm, libraries })
                          }}
                          required
                        />
                      </Field>
                      <Field label={t('内容类型')} hint={t('该库补全元数据时只使用对应类型的刮削站点')}>
                        <select
                          value={library.kind || 'jav'}
                          onChange={(event) => {
                            const libraries = qbForm.libraries.map((item, itemIndex) =>
                              itemIndex === index
                                ? { ...item, kind: event.target.value as 'jav' | 'domestic' | 'tv' }
                                : item,
                            )
                            updateQbForm({ ...qbForm, libraries })
                          }}
                        >
                          <option value="jav">JAV</option>
                          <option value="domestic">{t('国产')}</option>
                          <option value="tv">{t('电视剧')}</option>
                        </select>
                      </Field>
                      <Field label={t('默认标签')}>
                        <input
                          value={library.tags}
                          onChange={(event) => {
                            const libraries = qbForm.libraries.map((item, itemIndex) =>
                              itemIndex === index ? { ...item, tags: event.target.value } : item,
                            )
                            updateQbForm({ ...qbForm, libraries })
                          }}
                        />
                      </Field>
                      <Field label={t('下载暂存目录')} hint={t('必填；填 qB 看到的路径')} className="field-span-2">
                        <input
                          value={library.save_path}
                          onChange={(event) => {
                            const libraries = qbForm.libraries.map((item, itemIndex) =>
                              itemIndex === index ? { ...item, save_path: event.target.value } : item,
                            )
                            updateQbForm({ ...qbForm, libraries })
                          }}
                          placeholder="/vol4/.../downloads"
                          required
                        />
                      </Field>
                      <Field label={t('完成整理目录')} hint={t('留空将停用完成后自动移动；填 qB 路径')}>
                        <input
                          value={library.library_path}
                          onChange={(event) => {
                            const libraries = qbForm.libraries.map((item, itemIndex) =>
                              itemIndex === index ? { ...item, library_path: event.target.value } : item,
                            )
                            updateQbForm({ ...qbForm, libraries })
                          }}
                          placeholder="/vol4/.../library"
                        />
                      </Field>
                      <Field
                        label={t('应用内媒体库路径')}
                        hint={
                          runtime.data?.config.qbittorrent?.library_mount_root
                            ? t('Pilot 容器内路径；可点选挂载根下的目录，也可手改')
                            : t('Pilot 容器内路径；未设置挂载根时请手填（如 /media/JAV）')
                        }
                        className="field-span-2"
                      >
                        <div className="library-path-field">
                          <input
                            value={library.app_library_path}
                            onChange={(event) => {
                              const libraries = qbForm.libraries.map((item, itemIndex) =>
                                itemIndex === index ? { ...item, app_library_path: event.target.value } : item,
                              )
                              updateQbForm({ ...qbForm, libraries })
                            }}
                            placeholder={
                              runtime.data?.config.qbittorrent?.library_mount_root
                                ? `${runtime.data.config.qbittorrent.library_mount_root}/小姐姐/日本`
                                : '/media/JAV'
                            }
                            required
                          />
                          <LibraryPathPickerButton
                            mountRoot={runtime.data?.config.qbittorrent?.library_mount_root || ''}
                            value={library.app_library_path}
                            onPick={(path) => {
                              const libraries = qbForm.libraries.map((item, itemIndex) =>
                                itemIndex === index ? { ...item, app_library_path: path } : item,
                              )
                              updateQbForm({ ...qbForm, libraries })
                            }}
                          />
                        </div>
                      </Field>
                      <Field
                        label={t('Web 下载目录')}
                        hint={t('留空则用「应用内媒体库路径」；Web 下载会写入此目录')}
                        className="field-span-2"
                      >
                        <div className="library-path-field">
                          <input
                            value={library.web_download_path}
                            onChange={(event) => {
                              const libraries = qbForm.libraries.map((item, itemIndex) =>
                                itemIndex === index ? { ...item, web_download_path: event.target.value } : item,
                              )
                              updateQbForm({ ...qbForm, libraries })
                            }}
                            placeholder={
                              library.app_library_path || (
                                runtime.data?.config.qbittorrent?.library_mount_root
                                  ? `${runtime.data.config.qbittorrent.library_mount_root}/...`
                                  : '/media/JAV'
                              )
                            }
                          />
                          <LibraryPathPickerButton
                            mountRoot={runtime.data?.config.qbittorrent?.library_mount_root || ''}
                            value={library.web_download_path || library.app_library_path}
                            onPick={(path) => {
                              const libraries = qbForm.libraries.map((item, itemIndex) =>
                                itemIndex === index ? { ...item, web_download_path: path } : item,
                              )
                              updateQbForm({ ...qbForm, libraries })
                            }}
                          />
                        </div>
                      </Field>
                    </div>
                  </div>
                ))}
                <Button
                  type="button"
                  variant="secondary"
                  disabled={qbForm.libraries.length >= 8}
                  onClick={() =>
                    updateQbForm({
                      ...qbForm,
                      libraries: [
                        ...qbForm.libraries,
                        emptyLibrary(
                          qbForm.libraries.length,
                          runtime.data?.config.qbittorrent?.library_mount_root || '',
                        ),
                      ],
                    })
                  }
                >
                  {t('添加媒体库')}
                </Button>
              </div>
              <div className="form-footer field-span-full">
                <Toggle
                  label={t('清空已保存的 qB 密码')}
                  checked={qbForm.clearPassword}
                  onChange={(event) =>
                    updateQbForm({
                      ...qbForm,
                      clearPassword: event.target.checked,
                      password: '',
                    })
                  }
                />
                <Button type="submit" variant="primary" disabled={saveQb.isPending}>
                  <Save aria-hidden="true" />
                  {saveQb.isPending ? t('保存中') : t('保存下载器')}
                </Button>
              </div>
            </form>
          </section>

          <section className="settings-section" id="source-settings" role="tabpanel"
            aria-labelledby="page-section-tab-source-settings" hidden={activeSection !== 'source-settings'}>
            {activeSection === 'source-settings' && <SourceSettings />}
          </section>
          <section
            className="settings-section"
            id="access-settings"
            role="tabpanel"
            aria-labelledby="page-section-tab-access-settings"
            hidden={activeSection !== 'access-settings'}
          >
            <div className="settings-section-header">
              <div>
                <KeyRound aria-hidden="true" />
                <div>
                  <h2>{t('WebUI 访问控制')}</h2>
                  <span>{auth.data?.enabled ? t('已启用') : t('当前未启用')}</span>
                </div>
              </div>
              <div className="settings-section-actions">
                <StatusBadge tone={securityFindings.length ? (criticalSecurityFindings ? 'danger' : 'warning') : 'success'}>
                  {securityFindings.length ? t('{count} 项安全风险', { count: securityFindings.length }) : t('安全基线通过')}
                </StatusBadge>
                <StatusBadge tone={auth.data?.configured ? 'success' : 'warning'}>{auth.data?.configured ? t('密码已配置') : t('密码未配置')}</StatusBadge>
              </div>
            </div>
            {securityFindings.map((finding) => (
              <InlineNotice key={finding.code} tone={finding.severity === 'critical' ? 'danger' : 'warning'}>
                <strong>{serverText(finding.message)}</strong> {serverText(finding.remediation)}
              </InlineNotice>
            ))}
            <form className="settings-form-grid" onSubmit={submitPassword}>
              <Field label={t('账号')}>
                <input
                  value={passwordForm.username}
                  onChange={(event) =>
                    setPasswordForm({
                      ...passwordForm,
                      username: event.target.value,
                    })
                  }
                  autoComplete="username"
                />
              </Field>
              <Field label={t('当前密码')}>
                <input
                  type="password"
                  value={passwordForm.current}
                  onChange={(event) =>
                    setPasswordForm({
                      ...passwordForm,
                      current: event.target.value,
                    })
                  }
                  autoComplete="current-password"
                />
              </Field>
              <Field label={t('新密码')}>
                <input
                  type="password"
                  value={passwordForm.next}
                  onChange={(event) =>
                    setPasswordForm({
                      ...passwordForm,
                      next: event.target.value,
                    })
                  }
                  autoComplete="new-password"
                  minLength={12}
                  required
                />
              </Field>
              <Field label={t('确认新密码')}>
                <input
                  type="password"
                  value={passwordForm.confirm}
                  onChange={(event) =>
                    setPasswordForm({
                      ...passwordForm,
                      confirm: event.target.value,
                    })
                  }
                  autoComplete="new-password"
                  minLength={12}
                  required
                />
              </Field>
              <div className="form-footer field-span-full">
                <span />
                <Button type="submit" variant="primary" disabled={changePassword.isPending}>
                  <Save aria-hidden="true" />
                  {changePassword.isPending ? t('更新中') : t('更新账号密码')}
                </Button>
              </div>
            </form>
          </section>

          <section
            className="settings-section notification-settings-section"
            id="notification-settings"
            role="tabpanel"
            aria-labelledby="page-section-tab-notification-settings"
            hidden={activeSection !== 'notification-settings'}
          >
            <div className="settings-section-header">
              <div>
                <BellRing aria-hidden="true" />
                <div>
                  <h2>{t('通知')}</h2>
                  <span>{t('长任务、磁盘与站点异常')}</span>
                </div>
              </div>
            </div>
            <NotificationSettingsPanel active={activeSection === 'notification-settings'} />
          </section>

          <section
            className="settings-section maintenance-section"
            id="maintenance"
            role="tabpanel"
            aria-labelledby="page-section-tab-maintenance"
            hidden={activeSection !== 'maintenance'}
          >
            <div className="settings-section-header">
              <div>
                <Wrench aria-hidden="true" />
                <div>
                  <h2>{t('维护')}</h2>
                  <span>{t('运行状态、任务记录清理与数据库空间回收')}</span>
                </div>
              </div>
              <div className="settings-section-actions">
                <IconButton
                  label={t('刷新维护状态')}
                  onClick={() => {
                    void runtime.refetch()
                    void queryClient.invalidateQueries({ queryKey: ['history-status'] })
                  }}
                  disabled={runtime.isFetching || historyStatusFetching}
                >
                  <RefreshCw className={runtime.isFetching || historyStatusFetching ? 'spin' : ''} aria-hidden="true" />
                </IconButton>
              </div>
            </div>
            <dl className="runtime-grid">
              <div>
                <dt>{t('应用')}</dt>
                <dd>
                  {runtime.data?.app || 'jav-pilot'} {runtime.data?.version || ''}
                </dd>
              </div>
              <div>
                <dt>{t('JavDB 抓取器')}</dt>
                <dd>{runtime.data?.javdb_fetcher || 'auto'}</dd>
              </div>
              <div>
                <dt>{t('搜索缓存')}</dt>
                <dd>
                  {runtime.data?.cache.items ?? 0} / {runtime.data?.cache.max_items ?? 0}
                </dd>
              </div>
              <div>
                <dt>{t('缓存 TTL')}</dt>
                <dd>{t('{value} 秒', { value: runtime.data?.cache.ttl_seconds ?? 0 })}</dd>
              </div>
              <div>
                <dt>{t('启用站点')}</dt>
                <dd>{runtime.data?.settings.sites.filter((site) => site.enabled).length ?? 0}</dd>
              </div>
              <div>
                <dt>{t('qB 地址')}</dt>
                <dd>{qb?.url || t('未配置')}</dd>
              </div>
            </dl>
            <HistoryMaintenancePanel active={activeSection === 'maintenance'} />
          </section>

          <section
            className="settings-section diagnostic-logs-section"
            id="diagnostic-logs"
            role="tabpanel"
            aria-labelledby="page-section-tab-diagnostic-logs"
            hidden={activeSection !== 'diagnostic-logs'}
          >
            <div className="settings-section-header">
              <div>
                <ScrollText aria-hidden="true" />
                <div>
                  <h2>{t('诊断日志')}</h2>
                  <span>{t('查看最近搜索与磁链解析问题（进程内保留，重启后清空）')}</span>
                </div>
              </div>
            </div>
            <DiagnosticLogPanel active={activeSection === 'diagnostic-logs'} />
          </section>
    </SettingsHubLayout>
  )
}
