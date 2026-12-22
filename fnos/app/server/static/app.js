const state = {
  filter: "all",
  engineFilter: "all",
  galleryPath: "",
  cookies: [],
  activeLogTaskId: null,
  upgradeTimer: null,
  wizard: {
    engine: "auto",
    mediaMode: "video_audio",
    videoQuality: "best",
    videoContainer: "mp4",
    audioFormat: "mp3",
    audioQuality: "0",
  },
};

const VIDEO_DOMAINS = [
  "youtube.com", "youtu.be", "music.youtube.com", "bilibili.com", "b23.tv",
  "vimeo.com", "twitch.tv", "tiktok.com", "douyin.com", "nicovideo.jp",
  "dailymotion.com", "odysee.com", "rumble.com", "acfun.cn", "ixigua.com",
  "youku.com", "iqiyi.com"
];

function classifyUrl(u) {
  try {
    const host = new URL(u).hostname.toLowerCase();
    for (const d of VIDEO_DOMAINS) {
      if (host === d || host.endsWith("." + d)) return "yt-dlp";
    }
    return "gallery-dl";
  } catch {
    return null;
  }
}

function updateWizardUI() {
  const w = state.wizard;
  const raw = ($("taskUrls").value || "").trim();
  const urls = raw.split(/[\r\n]+/).map((s) => s.trim()).filter((s) => /^https?:\/\//i.test(s));
  let videoCount = 0;
  let galleryCount = 0;
  urls.forEach((u) => {
    const k = classifyUrl(u);
    if (k === "yt-dlp") videoCount++;
    else if (k === "gallery-dl") galleryCount++;
  });

  const hintEl = $("smartHint");
  if (urls.length === 0) {
    hintEl.classList.add("hidden");
  } else {
    hintEl.classList.remove("hidden");
    if (videoCount > 0 && galleryCount === 0) {
      hintEl.textContent = `✨ 已识别 ${videoCount} 个视频站点链接 → 推荐使用 yt-dlp（可在下方自由选画质或仅提取音频）`;
    } else if (galleryCount > 0 && videoCount === 0) {
      hintEl.textContent = `✨ 已识别 ${galleryCount} 个图集/社交链接 → 推荐使用 gallery-dl（原图批量抓取）`;
    } else {
      hintEl.textContent = `✨ 已识别混合链接（${videoCount} 个视频 + ${galleryCount} 个图集）→ 推荐使用「智能自动」分别路由`;
    }
  }

  const showYtdlp = w.engine === "yt-dlp" || (w.engine === "auto" && (galleryCount === 0 || videoCount > 0));
  const showGdl = w.engine === "gallery-dl" || (w.engine === "auto" && (videoCount === 0 || galleryCount > 0));
  $("ytdlpGuideSection").classList.toggle("hidden", !showYtdlp);
  $("gdlGuideSection").classList.toggle("hidden", !showGdl);

  const isAudio = w.mediaMode === "audio_only";
  $("videoOptionsBox").classList.toggle("hidden", isAudio);
  $("audioOptionsBox").classList.toggle("hidden", !isAudio);

  // Live summary preview
  const parts = [];
  if (w.engine === "auto") parts.push("内核: 智能自动");
  else parts.push(`内核: ${w.engine}`);

  if (showYtdlp) {
    if (w.mediaMode === "audio_only") {
      const qLabel = w.audioQuality === "0" ? "最高音质" : w.audioQuality;
      parts.push(`音频: ${w.audioFormat.toUpperCase()} (${qLabel})`);
    } else {
      const mLabel = w.mediaMode === "video_only" ? "仅视频" : "视频+音频";
      const vqLabel = w.videoQuality === "best" ? "最高原画" : `${w.videoQuality}P`;
      parts.push(`${mLabel}: ${vqLabel} · ${w.videoContainer.toUpperCase()}`);
    }
  }
  if (showGdl) {
    const r = ($("taskRange").value || "").trim();
    parts.push(`图集范围: ${r || "全部"}`);
  }
  $("taskSummaryPreview").textContent = "当前方案 · " + parts.join(" ｜ ");
}

const STATUS_LABEL = {
  queued: "排队中",
  running: "下载中",
  completed: "已完成",
  failed: "失败",
  cancelled: "已取消",
};

function $(id) {
  return document.getElementById(id);
}

function toast(msg) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(el._timer);
  el._timer = setTimeout(() => el.classList.add("hidden"), 2600);
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.error || `请求失败 (${res.status})`);
  }
  return data;
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function switchTab(tabName) {
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tabName);
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === `tab-${tabName}`);
  });
  if (tabName === "gallery") loadGallery(state.galleryPath);
  if (tabName === "cookies") loadCookies();
  if (tabName === "config") loadConfig();
  if (tabName === "settings") loadSettings();
}

async function loadStatus() {
  try {
    const data = await api("/api/status");
    const gdl = data.gallery_dl || {};
    const ytdlp = data.yt_dlp || {};

    $("gdlVerMini").textContent = gdl.installed ? `v${gdl.version}` : "未安装";
    $("ytdlpVerMini").textContent = ytdlp.installed ? `${ytdlp.version}` : "未安装";

    $("gdlDetailVer").textContent = gdl.installed ? `v${gdl.version}` : "未安装";
    $("ytdlpDetailVer").textContent = ytdlp.installed ? `${ytdlp.version}` : "未安装";
    $("ffmpegDetailVer").textContent = data.ffmpeg ? "已检测到" : "未检测到（不影响基础下载）";

    const missing = !gdl.installed || !ytdlp.installed;
    $("missingCoreBanner").classList.toggle("hidden", !missing);
    if (missing) {
      $("missingCoreText").textContent = data.upgrade && data.upgrade.running
        ? "正在后台自动安装 gallery-dl 与 yt-dlp 内核，请稍候..."
        : "检测到内核尚未完整安装，可前往「代理与内核更新」点击一键安装（支持配置代理或国内镜像源）。";
    }

    const au = data.auto_update || {};
    $("lastUpdateText").textContent = au.last_text
      ? `上次更新：${au.last_text}（自动更新：${au.enabled ? `每 ${au.interval_hours} 小时` : "已关闭"}）`
      : `自动更新：${au.enabled ? `每 ${au.interval_hours} 小时` : "已关闭"}`;

    const counts = data.counts || {};
    $("runningBadge").textContent = counts.running || 0;
    $("statQueued").textContent = counts.queued || 0;
    $("statDone").textContent = counts.completed || 0;
    $("statFailed").textContent = counts.failed || 0;

    const dirCheck = data.download_dir_check || {};
    $("internalDirBanner").classList.toggle("hidden", !dirCheck.is_internal);
    if (dirCheck.is_internal) {
      $("internalDirText").textContent = `⚠️ 当前下载目录（${dirCheck.path}）属于应用内部目录，在「文件管理」里看不到！请到飞牛应用中心 → Media-DL → 文件夹权限 授权「我的文件」下的目录后设为下载根目录。`;
    }

    if (data.upgrade && data.upgrade.running) {
      showUpgradeLog(data.upgrade.log);
      if (!state.upgradeTimer) pollUpgrade();
    }
  } catch (e) {
    $("gdlVerMini").textContent = "离线";
    $("ytdlpVerMini").textContent = "离线";
  }
}

async function loadTasks() {
  try {
    const url = `/api/tasks?status=${encodeURIComponent(state.filter)}&engine=${encodeURIComponent(state.engineFilter)}`;
    const data = await api(url);
    const list = $("taskList");
    const tasks = data.tasks || [];
    if (!tasks.length) {
      list.innerHTML = `<div class="empty-state">暂无任务，在上方粘贴视频或图集链接开始下载。</div>`;
      return;
    }
    list.innerHTML = tasks
      .map((t) => {
        const label = STATUS_LABEL[t.status] || t.status;
        const canCancel = t.status === "queued" || t.status === "running";
        const canRetry = t.status === "failed" || t.status === "cancelled" || t.status === "completed";
        const eng = t.engine || "gallery-dl";
        return `
          <div class="task-card">
            <div class="task-top">
              <div class="task-url">${escapeHtml(t.url)}</div>
              <div class="task-actions">
                <span class="engine-tag engine-${escapeHtml(eng)}">${escapeHtml(eng)}</span>
                <span class="status-pill status-${escapeHtml(t.status)}">${escapeHtml(label)}</span>
                <button class="btn btn-ghost btn-sm" onclick="openTaskLog(${t.id})">日志</button>
                ${canCancel ? `<button class="btn btn-danger btn-sm" onclick="cancelTask(${t.id})">取消</button>` : ""}
                ${canRetry ? `<button class="btn btn-ghost btn-sm" onclick="retryTask(${t.id})">重试</button>` : ""}
                <button class="btn btn-danger btn-sm" onclick="deleteTask(${t.id})">删除</button>
              </div>
            </div>
            <div class="task-meta">
              <span>#${t.id}</span>
              <span>已处理文件: ${t.downloaded_count || 0}</span>
              ${t.subdir ? `<span>子目录: ${escapeHtml(t.subdir)}</span>` : ""}
              <span>更新: ${escapeHtml(t.updated_at)}</span>
              ${t.error_msg ? `<span style="color:var(--danger)">${escapeHtml(t.error_msg)}</span>` : ""}
            </div>
          </div>
        `;
      })
      .join("");

    if (state.activeLogTaskId) {
      const current = tasks.find((x) => x.id === state.activeLogTaskId);
      if (current) {
        $("logModalBody").textContent = current.log_text || "(暂无日志)";
      }
    }
  } catch (e) {
    toast(e.message);
  }
}

async function submitTask() {
  const urls = $("taskUrls").value.trim();
  if (!urls) {
    toast("请输入至少一个链接");
    return;
  }
  const w = state.wizard;
  try {
    const res = await api("/api/tasks", {
      method: "POST",
      body: JSON.stringify({
        urls,
        engine: w.engine,
        media_mode: w.mediaMode,
        video_quality: w.videoQuality,
        video_container: w.videoContainer,
        audio_format: w.audioFormat,
        audio_quality: w.audioQuality,
        embed_thumbnail: $("taskEmbedThumb").checked,
        embed_metadata: $("taskEmbedMeta").checked,
        subdir: $("taskSubdir").value.trim(),
        range: $("taskRange").value.trim(),
        cookie: $("taskCookie").value,
        proxy: $("taskProxy").value.trim(),
        use_archive: $("taskArchive").checked,
        write_subs: $("taskSubs").checked,
        write_metadata: $("taskMetadata").checked,
      }),
    });
    $("taskUrls").value = "";
    updateWizardUI();
    toast(`已添加 ${res.count} 个任务到队列`);
    loadStatus();
    loadTasks();
  } catch (e) {
    toast(e.message);
  }
}

window.openTaskLog = async function (id) {
  state.activeLogTaskId = id;
  $("logModalTitle").textContent = `任务 #${id} 日志`;
  $("logModal").classList.remove("hidden");
  try {
    const data = await api(`/api/tasks/${id}`);
    $("logModalBody").textContent = (data.task && data.task.log_text) || "(暂无日志)";
  } catch (e) {
    $("logModalBody").textContent = e.message;
  }
};

window.cancelTask = async function (id) {
  await api(`/api/tasks/${id}/cancel`, { method: "POST" });
  toast("已发送取消请求");
  loadTasks();
  loadStatus();
};

window.retryTask = async function (id) {
  await api(`/api/tasks/${id}/retry`, { method: "POST" });
  toast("任务已重新加入队列");
  loadTasks();
  loadStatus();
};

window.deleteTask = async function (id) {
  await api(`/api/tasks/${id}`, { method: "DELETE" });
  toast("已删除任务");
  loadTasks();
  loadStatus();
};

async function loadGallery(relPath = "") {
  try {
    const data = await api(`/api/files?path=${encodeURIComponent(relPath)}`);
    state.galleryPath = data.current || "";
    $("galleryPathText").textContent = `${data.root}/${state.galleryPath}`;

    $("folderGrid").innerHTML = (data.folders || [])
      .map(
        (f) =>
          `<div class="folder-tile" onclick="loadGallery('${escapeHtml(f.path).replace(/'/g, "\\'")}')">📁 <span>${escapeHtml(f.name)}</span></div>`
      )
      .join("");

    const mediaGrid = $("mediaGrid");
    const files = data.files || [];
    if (!files.length && !(data.folders || []).length) {
      mediaGrid.innerHTML = `<div class="empty-state" style="grid-column:1/-1">该目录下暂无文件</div>`;
      return;
    }
    mediaGrid.innerHTML = files
      .map((f) => {
        const mediaUrl = `/api/media?path=${encodeURIComponent(f.path)}`;
        const safeName = escapeHtml(f.name).replace(/'/g, "\\'");
        if (f.kind === "image") {
          return `<div class="media-tile" onclick="openLightbox('image', '${mediaUrl}', '${safeName}')">
            <img class="media-thumb" src="${mediaUrl}" loading="lazy" alt="" />
            <div class="media-name">${escapeHtml(f.name)}</div>
          </div>`;
        }
        if (f.kind === "video") {
          return `<div class="media-tile" onclick="openLightbox('video', '${mediaUrl}', '${safeName}')">
            <div class="media-thumb" style="display:flex;align-items:center;justify-content:center;font-size:28px;">🎬</div>
            <div class="media-name">${escapeHtml(f.name)}</div>
          </div>`;
        }
        if (f.kind === "audio") {
          return `<div class="media-tile" onclick="openLightbox('audio', '${mediaUrl}', '${safeName}')">
            <div class="media-thumb" style="display:flex;align-items:center;justify-content:center;font-size:28px;">🎵</div>
            <div class="media-name">${escapeHtml(f.name)}</div>
          </div>`;
        }
        return `<div class="media-tile">
          <div class="media-thumb" style="display:flex;align-items:center;justify-content:center;font-size:24px;">📄</div>
          <div class="media-name">${escapeHtml(f.name)}</div>
        </div>`;
      })
      .join("");
  } catch (e) {
    toast(e.message);
  }
}

window.loadGallery = loadGallery;

window.openLightbox = function (kind, url, name) {
  const img = $("lightboxImg");
  const vid = $("lightboxVideo");
  const aud = $("lightboxAudio");
  vid.pause();
  aud.pause();
  img.classList.add("hidden");
  vid.classList.add("hidden");
  aud.classList.add("hidden");

  if (kind === "image") {
    img.src = url;
    img.classList.remove("hidden");
  } else if (kind === "video") {
    vid.src = url;
    vid.classList.remove("hidden");
  } else if (kind === "audio") {
    aud.src = url;
    aud.classList.remove("hidden");
  }
  $("lightboxName").textContent = name;
  $("lightbox").classList.remove("hidden");
};

function syncCookieSelects() {
  const options = state.cookies
    .map((c) => `<option value="${escapeHtml(c.name)}">${escapeHtml(c.name)}</option>`)
    .join("");
  $("taskCookie").innerHTML = `<option value="">跟随全局设置</option>${options}`;
  $("setActiveCookie").innerHTML = `<option value="">不使用</option>${options}`;
}

async function loadCookies() {
  try {
    const data = await api("/api/cookies");
    state.cookies = data.cookies || [];
    syncCookieSelects();
    const list = $("cookieList");
    if (!state.cookies.length) {
      list.innerHTML = `<div class="empty-state">暂未保存任何 Cookies 文件</div>`;
      return;
    }
    list.innerHTML = state.cookies
      .map(
        (c) => `
          <div class="simple-row">
            <div>
              <strong>${escapeHtml(c.name)}</strong>
              <span class="subtitle" style="margin-left:8px">${c.size} B · ${escapeHtml(c.mtime)}</span>
            </div>
            <button class="btn btn-danger btn-sm" onclick="deleteCookie('${escapeHtml(c.name).replace(/'/g, "\\'")}')">删除</button>
          </div>
        `
      )
      .join("");
  } catch (e) {
    toast(e.message);
  }
}

window.deleteCookie = async function (name) {
  await api(`/api/cookies/${encodeURIComponent(name)}`, { method: "DELETE" });
  toast("已删除 Cookies");
  loadCookies();
};

async function loadConfig() {
  try {
    const data = await api("/api/config");
    $("gdlConfigEditor").value = data.content || "{}";
  } catch (e) {
    toast(e.message);
  }
}

async function loadSettings() {
  await loadCookies();
  try {
    const data = await api("/api/settings");
    const s = data.settings || {};
    $("setProxy").value = s.proxy || "";
    $("setNoProxy").value = s.no_proxy || "localhost,127.0.0.1";
    $("setProxyDownloads").checked = s.proxy_for_downloads !== false;
    $("setProxyUpdates").checked = s.proxy_for_updates !== false;

    $("setAutoUpdate").checked = s.auto_update_enabled !== false;
    $("setAutoUpdateHours").value = s.auto_update_interval_hours || 24;
    $("setAutoInstallStart").checked = s.auto_install_on_start !== false;
    $("setPipIndex").value = s.pip_index_url || "";

    $("setDownloadDir").value = s.download_dir || "";
    renderDownloadPerm(data.download_dir_check, data.authorized_paths);
    $("setDownloadSubdir").value = s.download_subdir || "";
    $("setConcurrency").value = s.concurrency || 2;
    $("setActiveCookie").value = s.active_cookie || "";
    $("setYtdlpFormat").value = s.ytdlp_format || "best";
    $("setYtdlpTpl").value = s.ytdlp_output_template || "%(title)s [%(id)s].%(ext)s";
    $("setGdlExtra").value = s.gdl_extra_args || "";
    $("setYtdlpExtra").value = s.ytdlp_extra_args || "";
    $("setUseArchive").checked = s.use_archive !== false;
    $("setYtdlpSubs").checked = !!s.ytdlp_write_subs;
    $("setWriteMetadata").checked = !!s.write_metadata;
  } catch (e) {
    toast(e.message);
  }
}

function showUpgradeLog(text) {
  const el = $("upgradeLog");
  el.textContent = text || "";
  el.classList.remove("hidden");
  el.scrollTop = el.scrollHeight;
}

function pollUpgrade() {
  clearInterval(state.upgradeTimer);
  state.upgradeTimer = setInterval(async () => {
    try {
      const data = await api("/api/upgrade/status");
      const up = data.upgrade || {};
      showUpgradeLog(up.log);
      if (!up.running) {
        clearInterval(state.upgradeTimer);
        state.upgradeTimer = null;
        toast(up.status === "completed" ? "内核安装/更新成功" : "内核更新失败，请查看日志");
        loadStatus();
      }
    } catch (e) {
      clearInterval(state.upgradeTimer);
      state.upgradeTimer = null;
    }
  }, 1500);
}

async function triggerUpgrade(target) {
  try {
    const res = await api("/api/upgrade", {
      method: "POST",
      body: JSON.stringify({
        target,
        pip_index_url: $("setPipIndex").value.trim(),
      }),
    });
    showUpgradeLog(res.upgrade.log);
    pollUpgrade();
  } catch (e) {
    toast(e.message);
  }
}

function bindEvents() {
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  $("jumpToSettingsBtn").addEventListener("click", () => switchTab("settings"));
  $("jumpToDirSettingsBtn").addEventListener("click", () => switchTab("settings"));
  $("submitTaskBtn").addEventListener("click", submitTask);
  $("taskUrls").addEventListener("input", updateWizardUI);
  $("taskRange").addEventListener("input", () => {
    document.querySelectorAll("#gdlRangePills .pill-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.range === $("taskRange").value.trim());
    });
    updateWizardUI();
  });

  document.querySelectorAll("#engineCards .choice-card").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#engineCards .choice-card").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.wizard.engine = btn.dataset.enginePick;
      updateWizardUI();
    });
  });

  document.querySelectorAll("#mediaModeCards .choice-card").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#mediaModeCards .choice-card").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.wizard.mediaMode = btn.dataset.mediaMode;
      updateWizardUI();
    });
  });

  document.querySelectorAll("#videoQualityPills .pill-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#videoQualityPills .pill-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.wizard.videoQuality = btn.dataset.vq;
      updateWizardUI();
    });
  });

  document.querySelectorAll("#videoContainerPills .pill-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#videoContainerPills .pill-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.wizard.videoContainer = btn.dataset.vc;
      updateWizardUI();
    });
  });

  document.querySelectorAll("#audioFormatPills .pill-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#audioFormatPills .pill-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.wizard.audioFormat = btn.dataset.af;
      updateWizardUI();
    });
  });

  document.querySelectorAll("#audioQualityPills .pill-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#audioQualityPills .pill-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.wizard.audioQuality = btn.dataset.aq;
      updateWizardUI();
    });
  });

  document.querySelectorAll("#gdlRangePills .pill-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#gdlRangePills .pill-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      $("taskRange").value = btn.dataset.range;
      updateWizardUI();
    });
  });
  $("refreshTasksBtn").addEventListener("click", () => {
    loadStatus();
    loadTasks();
  });
  $("clearArchiveBtn").addEventListener("click", async () => {
    try {
      await api("/api/archive/clear", { method: "POST" });
      toast("已清空 yt-dlp 与 gallery-dl 的去重归档记录");
    } catch (e) {
      toast(e.message);
    }
  });
  $("clearFinishedBtn").addEventListener("click", async () => {
    await api("/api/tasks/clear", { method: "POST" });
    toast("已清理已完成/失败/取消的任务");
    loadTasks();
    loadStatus();
  });

  document.querySelectorAll(".chip[data-filter]").forEach((chip) => {
    chip.addEventListener("click", () => {
      document.querySelectorAll(".chip[data-filter]").forEach((c) => c.classList.remove("active"));
      chip.classList.add("active");
      state.filter = chip.dataset.filter;
      loadTasks();
    });
  });

  document.querySelectorAll(".chip[data-engine]").forEach((chip) => {
    chip.addEventListener("click", () => {
      document.querySelectorAll(".chip[data-engine]").forEach((c) => c.classList.remove("active"));
      chip.classList.add("active");
      state.engineFilter = chip.dataset.engine;
      loadTasks();
    });
  });

  $("refreshGalleryBtn").addEventListener("click", () => loadGallery(state.galleryPath));
  $("galleryUpBtn").addEventListener("click", () => {
    if (!state.galleryPath) return;
    const parts = state.galleryPath.split("/").filter(Boolean);
    parts.pop();
    loadGallery(parts.join("/"));
  });

  $("cookieFileInput").addEventListener("change", (ev) => {
    const file = ev.target.files[0];
    if (!file) return;
    $("cookieName").value = file.name;
    const reader = new FileReader();
    reader.onload = () => {
      $("cookieContent").value = String(reader.result || "");
    };
    reader.readAsText(file);
  });

  $("saveCookieBtn").addEventListener("click", async () => {
    try {
      await api("/api/cookies", {
        method: "POST",
        body: JSON.stringify({
          name: $("cookieName").value.trim(),
          content: $("cookieContent").value,
        }),
      });
      $("cookieContent").value = "";
      toast("Cookies 保存成功");
      loadCookies();
    } catch (e) {
      toast(e.message);
    }
  });

  $("saveConfigBtn").addEventListener("click", async () => {
    try {
      await api("/api/config", {
        method: "POST",
        body: JSON.stringify({ content: $("gdlConfigEditor").value }),
      });
      toast("gallery-dl.json 已保存");
    } catch (e) {
      toast(e.message);
    }
  });

  $("saveSettingsBtn").addEventListener("click", async () => {
    try {
      await api("/api/settings", {
        method: "POST",
        body: JSON.stringify({
          proxy: $("setProxy").value.trim(),
          no_proxy: $("setNoProxy").value.trim(),
          proxy_for_downloads: $("setProxyDownloads").checked,
          proxy_for_updates: $("setProxyUpdates").checked,
          auto_update_enabled: $("setAutoUpdate").checked,
          auto_update_interval_hours: Number($("setAutoUpdateHours").value) || 24,
          auto_install_on_start: $("setAutoInstallStart").checked,
          pip_index_url: $("setPipIndex").value.trim(),
          download_dir: $("setDownloadDir").value.trim(),
          download_subdir: $("setDownloadSubdir").value.trim(),
          concurrency: Number($("setConcurrency").value) || 2,
          active_cookie: $("setActiveCookie").value,
          ytdlp_format: $("setYtdlpFormat").value,
          ytdlp_output_template: $("setYtdlpTpl").value.trim(),
          gdl_extra_args: $("setGdlExtra").value.trim(),
          ytdlp_extra_args: $("setYtdlpExtra").value.trim(),
          use_archive: $("setUseArchive").checked,
          ytdlp_write_subs: $("setYtdlpSubs").checked,
          write_metadata: $("setWriteMetadata").checked,
        }),
      });
      toast("全部设置已保存");
      loadStatus();
    } catch (e) {
      toast(e.message);
    }
  });

  $("upgradeAllBtn").addEventListener("click", () => triggerUpgrade("all"));
  $("upgradeGdlBtn").addEventListener("click", () => triggerUpgrade("gallery-dl"));
  $("upgradeYtdlpBtn").addEventListener("click", () => triggerUpgrade("yt-dlp"));

  $("closeLogModalBtn").addEventListener("click", () => {
    state.activeLogTaskId = null;
    $("logModal").classList.add("hidden");
  });
  $("closeLightboxBtn").addEventListener("click", () => {
    $("lightboxVideo").pause();
    $("lightboxAudio").pause();
    $("lightbox").classList.add("hidden");
  });
  document.querySelectorAll(".modal-backdrop").forEach((el) => {
    el.addEventListener("click", () => {
      state.activeLogTaskId = null;
      $("lightboxVideo").pause();
      $("lightboxAudio").pause();
      $("logModal").classList.add("hidden");
      $("lightbox").classList.add("hidden");
    });
  });
}

bindEvents();
updateWizardUI();
loadCookies();
loadStatus();
loadTasks();
setInterval(() => {
  loadStatus();
  if ($("tab-tasks").classList.contains("active")) {
    loadTasks();
  }
}, 2500);


function renderDownloadPerm(check, authPaths) {
  const badge = $("downloadPermBadge");
  if (badge && check) {
    if (!check.writable) {
      badge.textContent = "❌ 无写入权限（请在飞牛应用中心 → Media-DL → 文件夹权限 授权该目录）";
      badge.style.color = "var(--danger)";
    } else if (check.is_internal) {
      badge.textContent = "⚠️ 内部目录（文件管理不可见，请改选下方「我的文件」授权目录）";
      badge.style.color = "#d97706";
    } else {
      badge.textContent = "✅ 可写（文件管理可见）";
      badge.style.color = "var(--success)";
    }
  }
  const bar = $("authorizedPathsBar");
  if (bar && Array.isArray(authPaths)) {
    bar.innerHTML = authPaths.map((p) => {
      const icon = !p.writable ? "🔒" : (p.is_internal ? "⚠️ 内部" : "✅ 推荐");
      const safe = escapeHtml(p.path).replace(/'/g, "\'");
      return `<button type="button" class="chip" onclick="pickDownloadDir('${safe}')">${icon} · ${escapeHtml(p.path)}</button>`;
    }).join("");
  }
}

window.pickDownloadDir = function (p) {
  $("setDownloadDir").value = p;
  toast("已填入路径，请点击右上角「保存全部设置」生效");
};
