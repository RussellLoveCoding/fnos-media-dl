# Media-DL for fnOS（飞牛原生双内核下载器）

面向 **飞牛 fnOS** 的原生 `.fpk` 桌面应用，集成 **[yt-dlp](https://github.com/yt-dlp/yt-dlp)** 与 **[gallery-dl](https://github.com/mikf/gallery-dl)** 双下载内核。**无需 Docker**，后端仅依赖 Python 3 标准库，直接在飞牛网页桌面原生窗口中运行。

## 核心特性

- **飞牛桌面原生窗口**：以 `iframe` 形式嵌入飞牛网页桌面，自动适配浅色 / 深色主题，无外部 CDN 依赖。
- **双内核智能路由（yt-dlp + gallery-dl）**：
  - 粘贴链接后实时识别站点并给出内核推荐，混合粘贴多行 URL 自动分流（YouTube / Bilibili / Twitch / TikTok 等走 `yt-dlp`，Pixiv / X(Twitter) / Instagram / 漫画图集等走 `gallery-dl`）。
- **可视化下载参数引导**：
  - **yt-dlp**：直观选择「视频 + 音频 / 仅音频 / 仅视频」、画质上限（4K 原画 / 2K / 1080P / 720P / 480P）、封装格式（MP4 / MKV / WEBM）、音频格式与码率（MP3 / M4A / FLAC / OPUS，320k / 192k / 128k），以及字幕、封面缩略图、元信息标签开关。
  - **gallery-dl**：抓取范围快捷选择（全部 / 前 10 / 前 50 / 前 100 / 自定义）、在线编辑 `gallery-dl.json`。
- **内置去重归档**：独立维护 `ytdlp-archive.txt` 与 `gdl-archive.sqlite3`，支持任务级开关与一键清空归档记录。
- **代理参数与内核自动更新**：
  - 支持全局 HTTP / HTTPS / SOCKS5 代理、`NO_PROXY` 直连例外、单任务临时代理覆盖（填 `direct` 可强制直连），以及分别控制下载任务与内核更新是否走代理。
  - 首次启动自动在应用独立虚拟环境（`venv`）中安装双内核，内置后台定时自动更新（默认 24 小时，支持 1–720 小时自定义）与一键手动更新。
- **安全与权限友好**：
  - 最小权限 `package` 用户运行，不申请 `root`。
  - 重定向 `HOME` / `PIP_CACHE_DIR` / `XDG_*` 到应用可写数据目录；`umask 0000` 确保下载文件可在飞牛「文件管理」与 SMB 中直接管理。
  - 强制禁止下载到 `/@appshare`、`/@appdata` 等用户不可见内部目录，并实时检测授权目录可写状态。

## 安装指南

1. 前往本仓库 **Releases** 页面下载最新的 `media-dl-<version>.fpk`。
2. 打开飞牛 **应用中心**，确保已安装官方依赖 **Python 3.12**。
3. 点击应用中心右上角 **设置 → 手动安装应用**，上传 `.fpk` 完成安装（安装向导中可选填全局代理与 PyPI 镜像源）。
4. 在应用中心打开 **Media-DL 下载器 → 文件夹权限**，为你希望存放文件的「我的文件」目录授权读写权限。
5. 从飞牛桌面打开 **Media-DL 下载器** → 进入 **代理与内核更新** → 一键选择刚才授权的目录并保存，即可开始下载。

## 本地打包与 CI 发布

### 本地打包
需先下载飞牛官方 `fnpack 1.2.3`（`https://static2.fnnas.com/fnpack/`）：

```bash
# Linux / macOS
./scripts/build.sh

# Windows PowerShell
.\scripts\build.ps1
```

产物输出在 `dist/media-dl-<version>.fpk` 及其 `.sha256` 校验文件。

### GitHub Actions 自动发布
推送符合 `v*` 规则的 Tag（如 `git tag v1.0.7 && git push origin v1.0.7`），仓库内置的 `.github/workflows/release.yml` 会自动完成语法校验、调用官方 `fnpack` 打包并发布到 GitHub Releases。

## 目录结构

```text
media-dl-fnos/
├── .github/workflows/release.yml   # 自动构建并发布 FPK 到 GitHub Release
├── fnos/                           # 飞牛 .fpk 源码目录
│   ├── manifest
│   ├── ICON.PNG / ICON_256.PNG
│   ├── config/                     # privilege & resource
│   ├── wizard/                     # 安装向导
│   ├── cmd/                        # 生命周期脚本
│   └── app/
│       ├── ui/                     # 桌面窗口入口配置与图标
│       └── server/                 # Python 零依赖后端 + 原生前端
├── scripts/
│   ├── build.sh
│   └── build.ps1
├── LICENSE
└── README.md
```

## 开源协议

[MIT License](LICENSE)
# fnos-media-dl
