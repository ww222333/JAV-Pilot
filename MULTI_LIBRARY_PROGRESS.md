# Multi media library — progress

Last updated: 2026-12-01 — **0.3.16-pt.23** fixes mount-root wiping/blocking qB settings load+save

## Done

- Config migrate: `qb_libraries.py`, `app_config` / `runtime_config` / `schema`, settings save `libraries`
- Settings UI: multi-library cards
- Download `library_id`: backend + `LibrarySelect` on BT / PT / Detail / Search
- Media multi-root: `MEDIA_LIBRARIES`, routes accept `library_id`, LibraryPage switcher, shutdown all, reset on qb save
- Docs: `.env.example` + `PRIVATE_PT.md` parent-mount notes
- Version: `__init__.py` + `Dockerfile.private-pt` → **0.3.16-pt.22** (Dockerfile COPY includes new modules)

## Remaining (ops)

- [ ] Commit on `JAV-Pilot` `main`
- [ ] Build/push `ghcr.io/ww222333/jav-pilot-pt:0.3.16-pt.22`
- [ ] On NAS: mount parent → `/media/nas`, set `JAV_PILOT_LIBRARY_MOUNT_ROOT=/media/nas`, fill library subpaths in Settings

## Resume

Do **not** re-audit Done items. Next step is commit + image ship if requested.
