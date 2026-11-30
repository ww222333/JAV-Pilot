# 私有 PT 分支说明

本仓库是 [twobirdsfly/JAV-Pilot](https://github.com/twobirdsfly/JAV-Pilot) 的 fork。

## 与官方的区别

| | 官方种子索引 | 本分支第 9 个：私有 PT 索引 |
|---|---|---|
| 站点 ID | `sukebei` / `tokyotoshokan` | `private-pt` |
| 解析器 | `torznab` | `torznab-private` |
| Jackett | 可用内置 Jackett | **必须**填外部 Jackett/Prowlarr |
| 私有种 | 拒绝 `private=1` | 缓存 `.torrent` 并上传给 qB |

两者互不覆盖，可同时启用。

## 使用

1. 打开 **站点**，找到 **私有PT索引**（或解析器选「私有 PT 索引」）
2. 填写 Jackett 的 **pttime**（或其他私有站）Torznab 地址与 API Key  
   例：`http://192.168.1.4:9117/api/v2.0/indexers/pttime/results/torznab/api`
3. 启用该站点；搜索时勾选它，并打开 **解析磁链**

## 镜像

`ghcr.io/ww222333/jav-pilot-pt:0.3.16-pt.4`

页面右下角显示 `jav-pilot-pt 0.3.16-pt.4` 即为本分支。
