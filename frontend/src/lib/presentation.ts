import { t, translateKnown } from './i18n'

const ERROR_CODE_LABELS: Record<string, string> = {
  artwork_unavailable: t('图片资源暂不可用'),
  busy: t('诊断任务正忙，请稍后重试'),
  challenge: t('站点验证尚未完成'),
  challenge_active: t('站点验证尚未完成'),
  challenge_detected: t('站点验证尚未完成'),
  code_mismatch: t('验收番号与页面内容不匹配'),
  configuration: t('站点配置无效'),
  configuration_invalid: t('站点配置无效'),
  connection_failed: t('无法连接站点'),
  continuation_in_progress: t('续搜任务仍在进行'),
  continuation_invalid: t('续搜位置已失效'),
  dependency_unavailable: t('所需服务暂不可用'),
  dispatcher_crash: t('通知调度意外中断'),
  discovery_unavailable: t('资源页面暂时无法解析'),
  dns_failed: t('站点域名解析失败'),
  download_failed: t('下载任务失败'),
  image_host_rejected: t('图片地址不受信任'),
  image_invalid: t('图片响应无效'),
  internal_error: t('服务内部处理失败'),
  internal_failure: t('服务内部处理失败'),
  invalid_config: t('站点配置无效'),
  invalid_instruction: t('请求条件无效'),
  media_transport_interrupted: t('媒体传输意外中断'),
  media_host_rejected: t('媒体地址不受信任'),
  manifest_invalid: t('媒体清单无效'),
  metadata_artwork_unavailable: t('元数据图片暂不可用'),
  no_result: t('未找到匹配结果'),
  parse_drift: t('站点页面结构可能已变化'),
  rate_limited: t('站点请求过于频繁'),
  range_unsupported: t('媒体服务器不支持分段读取'),
  redirect_rejected: t('重定向目标不受信任'),
  response_too_large: t('站点响应超过安全限制'),
  side_effect_detected: t('诊断请求触发了非预期操作'),
  snapshot_failed: t('诊断快照保存失败'),
  source_unavailable: t('资源站点暂不可用'),
  stream_invalid: t('搜索数据流格式无效'),
  stream_too_large: t('搜索数据流超过安全限制'),
  subtitle_candidate_invalid: t('这份字幕无法使用：不是中文、格式无效或与影片时长不符'),
  subtitle_candidate_not_found: t('候选字幕已失效，请重新获取'),
  subtitle_disabled: t('字幕功能未启用'),
  subtitle_entry_not_found: t('媒体库中找不到该作品，请刷新后重试'),
  subtitle_file_conflict: t('影片旁已有同名字幕文件，未覆盖'),
  subtitle_file_modified: t('字幕文件已被手动修改，未覆盖'),
  subtitle_job_busy: t('字幕正在获取中，请稍后再试'),
  subtitle_job_not_found: t('字幕任务不存在或已被清除'),
  subtitle_library_unavailable: t('媒体库暂不可用，请稍后重试'),
  subtitle_media_missing: t('影片文件不存在或无法识别番号'),
  subtitle_multipart_unsupported: t('暂不支持为分段影片获取字幕'),
  subtitle_not_present: t('这部影片还没有本功能写入的字幕'),
  subtitle_provider_unavailable: t('字幕来源暂不可用，请稍后重试'),
  subtitle_unavailable: t('字幕服务暂不可用，请稍后重试'),
  timeout: t('站点响应超时'),
  tls_failed: t('站点安全连接失败'),
  transient_browser_failure: t('页面访问暂时失败'),
  transport_failed: t('通知通道连接失败'),
  upstream_http: t('上游站点响应异常'),
  upstream_rate_limited: t('上游站点请求过于频繁'),
  upstream_timeout: t('上游站点响应超时'),
}

const PARSE_STATUS_LABELS: Record<string, string> = {
  complete: t('解析完成'),
  error: t('解析失败'),
  partial: t('部分解析'),
  pending: t('等待解析'),
  resolved: t('详情已解析'),
  summary: t('仅摘要'),
}

const DIAGNOSTIC_STAGE_LABELS: Record<string, string> = {
  configuration: t('配置'),
  connection: t('连接'),
  detail: t('详情'),
  dns: 'DNS',
  image: t('图片'),
  manifest: t('媒体清单'),
  quality: t('画质'),
  search: t('搜索'),
}

const CHINESE_TEXT_PATTERN = /[\u3400-\u9fff]/
const UNSAFE_MESSAGE_PATTERN = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]|\r|\n|\btraceback\b|\bat\s+\S+\s*\(/i

function isSafeChineseMessage(message: string): boolean {
  return Boolean(
    message
    && message.length <= 240
    && CHINESE_TEXT_PATTERN.test(message)
    && !UNSAFE_MESSAGE_PATTERN.test(message)
  )
}

export function errorCodeLabel(code: string | null | undefined, fallback = t('处理失败')): string {
  const cleanCode = code?.trim().toLowerCase() ?? ''
  return cleanCode ? ERROR_CODE_LABELS[cleanCode] ?? fallback : fallback
}

export function parseStatusLabel(status: string): string {
  const cleanStatus = status.trim().toLowerCase()
  return PARSE_STATUS_LABELS[cleanStatus] ?? t('状态未知')
}

export function diagnosticStageLabel(stage: string | null | undefined, fallback = t('站点')): string {
  const cleanStage = stage?.trim().toLowerCase() ?? ''
  return cleanStage ? DIAGNOSTIC_STAGE_LABELS[cleanStage] ?? fallback : fallback
}

// Backend messages are English and technical. The ones a user can act on are
// translated here so a failure names its cause instead of a generic fallback.
const SERVICE_MESSAGE_LABELS: Array<[RegExp, string]> = [
  [/^media library index is (?:unavailable|disabled)$/i, t('媒体库索引尚未就绪，请稍后重试，或在“媒体库”页重建索引')],
  [/^media library (?:root|path) is unavailable$/i, t('媒体库目录当前不可访问，请检查挂载')],
  [/^media library could not be inspected/i, t('暂时无法检查媒体库中的已有作品，请稍后重试')],
  [/^media library (?:metadata could not be inspected|changed)/i, t('媒体库正在更新，请稍后重试')],
  [/^completed downloads could not be inspected$/i, t('暂时无法读取已完成的下载记录，请稍后重试')],
  [/^no web download (?:site|provider) is enabled$/i, t('没有启用的 Web 下载站点，请在“站点”中启用')],
  [/^web downloads? (?:are|is) disabled$/i, t('Web 下载功能未启用')],
  [/^web downloads are unavailable in maintenance mode$/i, t('维护模式下暂停 Web 下载')],
  [/^web download storage is unavailable$/i, t('Web 下载存储暂不可用，请检查下载目录')],
  [/^web download staging path is unsafe$/i, t('Web 下载暂存目录不安全，请检查配置')],
  [/^web download artifacts could not be cleaned; retry removal$/i, t('无法清理该任务的检查点或残留文件，请稍后重试删除')],
  [/^web download checkpoint could not be discarded$/i, t('无法清理旧检查点，请稍后重试从头开始')],
  [/^resource search storage is unavailable$/i, t('资源搜索记录暂时无法读取')],
  [/^resource search (?:source|site configuration) is (?:unavailable|invalid)$/i, t('资源站点未启用或配置无效')],
  [/^resource search revision changed$/i, t('搜索结果已更新，请重新选择后再提交')],
  [/^(?:server|web download batch manager) is shutting down$/i, t('服务正在重启，请稍后重试')],
  [/^batch rule revision is stale$/i, t('批量规则已被修改，请重新载入规则')],
  [/^too many selected catalog codes$/i, t('一次选择的作品过多，请分批提交')],
  [/^metadata (?:sources|details) are temporarily unavailable$/i, t('元数据站点暂时无法访问，稍后会自动重试')],
  [/^media metadata is disabled$/i, t('元数据功能未启用')],
  [/^archive target already exists$/i, t('同目录已有同名文件，可能是重复下载；删除或移走多余的文件后再重试')],
  [/^qbittorrent is not configured$/i, t('尚未配置 qBittorrent')],
  [/^too many active searches$/i, t('同时进行的搜索过多，请稍后再试')],
  [/^selected search sources are not enabled$/i, t('所选搜索站点均未启用，请重新选择站点')],
  [/^JAV_PILOT_LIBRARY_MOUNT_ROOT is not configured$/i, t('未设置媒体库挂载根，请先在 compose 中配置 JAV_PILOT_LIBRARY_MOUNT_ROOT')],
  [/^app library path must be inside JAV_PILOT_LIBRARY_MOUNT_ROOT/i, t('应用内媒体库路径必须位于挂载根下，请用点选或改成如 /nas4/小姐姐/日本')],
  [/^qBittorrent app library path must be inside the metadata library root$/i, t('应用内媒体库路径不在允许的挂载范围内，请检查路径')],
  [/^qBittorrent app library path is not an accessible directory$/i, t('应用内媒体库路径在容器中不存在或不可访问，请确认挂载与子目录')],
  [/^qBittorrent app library path is not writable$/i, t('应用内媒体库路径不可写，请检查目录权限（PUID/PGID）')],
  [/^qBittorrent staging and library paths must not overlap$/i, t('下载暂存目录与完成整理目录不能互相包含')],
  [/^qBittorrent staging path must not use the shared downloads root$/i, t('下载暂存目录不能直接使用 /downloads')],
  [/^qBittorrent staging path must be isolated from MoviePilot and the media library$/i, t('下载暂存目录不能与媒体库或共享下载根重叠')],
  [/^qBittorrent path must be an absolute POSIX container path$/i, t('路径必须是以 / 开头的绝对路径')],
  [/^qBittorrent category must be configured before adding downloads$/i, t('请先在设置页配置 qBittorrent 分类')],
  [/^download category must match the configured qBittorrent category$/i, t('整理规则的分类必须与设置页 qBittorrent 分类一致')],
  [/^download save path must be the configured qBittorrent staging path or one of its child directories$/i, t('下载目录须为设置页下载暂存目录或其子目录')],
  [/^organizer rule .+: download category must match a configured media library category$/i, t('整理规则的分类必须与某个已配置媒体库分类一致')],
  [/^organizer rule .+: download save path must be the configured qBittorrent staging path or one of its child directories$/i, t('该规则的下载目录须为对应媒体库下载暂存目录或其子目录')],
  [/^organizer rule .+: qBittorrent path must be an absolute POSIX container path$/i, t('整理规则路径须为以 / 开头的容器绝对路径')],
  [/^organizer rule .+/i, t('整理规则配置无效，请检查下载/目标目录与分类')],
  [/^organizer history (?:is unavailable|query is invalid|action is invalid|channel is invalid|status is invalid|transfer mode is invalid|record was not found)$/i, t('整理记录不可用或请求无效')],
  [/^media library (?:id|category) (?:is invalid|must be unique|was not found|is required)/i, t('媒体库 ID 或分类无效；分类必填且不能重复')],
  [/^library (?:mount root|browse path)/i, t('无法浏览该挂载目录，请检查 compose 挂载与路径')],
  [/^Torznab cross-origin redirect was rejected$/i, t('Jackett 下载跳转到外部地址被拦截；若索引器开启了跳转下载，请改为代理下载或更新到最新 PT 版')],
  [/^Torznab HTTP (\d+)$/i, t('Jackett 下载种子返回 HTTP $1，请检查索引器登录与 apikey')],
  [/^Jackett returned an empty download$/i, t('Jackett 下载结果为空，请在 Jackett 里测试该索引器下载')],
  [/^Jackett returned a non-torrent response$/i, t('Jackett 返回的不是种子文件（可能是登录失效或错误页）')],
  [/^Jackett download is not a bencoded torrent$/i, t('Jackett 下载内容无法识别为种子文件')],
  [/^索引种子文件解析失败/i, t('索引种子文件解析失败')],
  [/^media library was not found$/i, t('所选媒体库不存在，请重新选择保存目录')],
  [/^media library path is not configured$/i, t('所选媒体库未配置应用内路径，请到设置中补全')],
  [/^content type is invalid$/i, t('下载类型无效，请重新选择')],
  [/^web download library path is required$/i, t('所选媒体库缺少归档路径，请重新选择或改用自动')],
  [/^web download library target is invalid$/i, t('下载保存目标无效，请重新选择')],
  [/^qBittorrent request failed with HTTP (\d+)$/i, t('qBittorrent 请求失败（HTTP $1），请检查下载器状态')],
  [/^qBittorrent add request failed$/i, t('qBittorrent 未能添加任务，请检查下载器连接')],
  [/^qBittorrent did not accept the magnet$/i, t('qBittorrent 拒绝了该磁链')],
  [/^no media libraries are configured$/i, t('尚未配置媒体库')],
  [/^request failed$/i, t('请求失败')],
  [/^web download path is not configured$/i, t('所选媒体库未配置 Web 下载目录')],
  [/^web download path must be inside JAV_PILOT_LIBRARY_MOUNT_ROOT/i, t('Web 下载目录必须位于挂载根下')],
  [/^one or more torrents are missing or outside the configured category$/i, t('任务不在已配置的媒体库分类下，无法操作')],
]


export function translateServiceMessage(message: string): string | null {
  const clean = message.trim()
  if (!clean) return null
  return SERVICE_MESSAGE_LABELS.find(([pattern]) => pattern.test(clean))?.[1] ?? null
}

export function serviceErrorMessage(
  error: unknown,
  fallback = t('操作未完成，请稍后重试'),
): string {
  const candidate = typeof error === 'string'
    ? error
    : error && typeof error === 'object' && 'message' in error
      ? String((error as { message?: unknown }).message ?? '')
      : ''
  const code = error && typeof error === 'object' && 'code' in error
    ? String((error as { code?: unknown }).code ?? '')
    : ''
  const message = candidate.trim()
  if (code) {
    const cleanCode = code.trim().toLowerCase()
    const knownLabel = ERROR_CODE_LABELS[cleanCode]
    if (knownLabel) return knownLabel
  }
  if (isSafeChineseMessage(message)) return translateKnown(message)
  return translateServiceMessage(message) ?? fallback
}
