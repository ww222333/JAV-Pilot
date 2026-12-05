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

## 多媒体库

compose **只挂一次父目录**，例如：

```yaml
environment:
  JAV_PILOT_LIBRARY_MOUNT_ROOT: /media/nas
volumes:
  - /vol4/.../小姐姐:/media/nas
```

然后在 **设置 → qBittorrent** 增加多个媒体库，各自填写：

- qB 保存路径 / 分类 / 标签  
- 容器内库路径：`/media/nas/日本`、`/media/nas/国产` 等（必须落在 `JAV_PILOT_LIBRARY_MOUNT_ROOT` 下）

配置 ≥2 个库后，BT / PT 导入、搜索与详情下载会出现目标媒体库选择；媒体库页也可切换索引根目录。

## 镜像

```sh
# .env 里必须指向本分支镜像，不要用官方 drdon1234/jav-pilot
JAV_PILOT_IMAGE=ghcr.io/ww222333/jav-pilot-pt:latest
# 或钉死版本，例如：ghcr.io/ww222333/jav-pilot-pt:0.3.16-pt.129

docker pull ghcr.io/ww222333/jav-pilot-pt:latest
docker compose up -d --force-recreate
```

页面右下角显示 `jav-pilot-pt 0.3.16-pt.129`（或更新）才是本分支。  
若仍看到「请检查 HTTPS 接口与字段映射」，说明容器还是旧镜像，局域网 `http://内网IP:端口/.../{code}.json` 无法保存。

## 商品详情库

搜索 / 排行榜 / 历史的「查看详情」进入 /meta/{jav|domestic|tv}/{key}。同一番号共用一条持久化详情（SQLite meta_catalog.sqlite3）；已完整的记录直接读库，缺字段才补全，点「刷新详情」才强制重拉。旧 /works/... 路由仍可用。
