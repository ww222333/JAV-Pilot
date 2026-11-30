# 私有 PT 分支说明

本仓库是 [twobirdsfly/JAV-Pilot](https://github.com/twobirdsfly/JAV-Pilot) 的 fork，在源码里直接支持 Jackett 私有种子（`private=1`），**不是**运行时挂载补丁。

## 改了什么

1. Torznab 解析私有 `.torrent` 时缓存到 `/app/data/private-torrents/`
2. 下载时若有缓存，向 qBittorrent **上传种子文件**；否则仍走磁链

## 镜像（与官方互不影响）

推送到 `main` 后，GitHub Actions 会构建并推送：

`ghcr.io/<你的用户名小写>/jav-pilot-pt:latest`

本地也可构建：

```bash
docker build -f Dockerfile.private-pt -t ghcr.io/<user>/jav-pilot-pt:latest .
docker push ghcr.io/<user>/jav-pilot-pt:latest
```

## NAS compose 只改一行 image

```yaml
    image: ghcr.io/<user>/jav-pilot-pt:latest
```

**删掉**之前的：

- `entrypoint: ["python", "/patches/apply_and_run.py"]`
- `./patches:/patches:ro`

其余 volumes / env 不变。然后：

```bash
docker compose pull
docker compose up -d
```

搜索时打开 **解析磁链**。
