(() => {
  "use strict";

  const STORAGE_KEYS = {
    theme: "my_aihot_radar_theme_v1",
    watchTags: "my_aihot_radar_watch_tags_v1",
    bookmarks: "my_aihot_radar_bookmarks_v1",
    clips: "my_aihot_radar_clips_v1",
    hideNoise: "my_aihot_radar_hide_noise_v1",
    view: "my_aihot_radar_view_v1",
  };

  const DEFAULT_WATCH_TAGS = [
    "Agent",
    "Claude",
    "Gemini",
    "AI网关",
    "政企",
    "开源",
    "视频",
    "MCP",
  ];

  const WATCH_SYNONYMS = {
    agent: ["agent", "智能体", "agentic", "multi-agent", "codex", "browser-use", "openclaw"],
    claude: ["claude", "anthropic", "claude code"],
    gemini: ["gemini", "google ai", "deepmind", "antigravity"],
    "ai网关": ["ai网关", "ai 网关", "higress", "gateway", "api gateway", "网关", "代理网关"],
    "政企": ["政企", "企业", "enterprise", "电信", "telecom", "运营商", "私有化", "合规"],
    "开源": ["开源", "open source", "open-source", "github", "apache", "mit", "weights", "模型权重"],
    "视频": ["视频", "video", "sora", "veo", "kling", "可灵", "漫剧", "动效"],
    mcp: ["mcp", "model context protocol", "modelcontextprotocol"],
  };

  const state = {
    mode: "loading", // "local" | "static"
    snapshot: null,
    view: loadStoredString(STORAGE_KEYS.view, "brief"),
    theme: loadStoredString(STORAGE_KEYS.theme, "light"),
    tier: "ALL",
    search: "",
    activeWatchTag: null,
    onlyBookmarked: false,
    hideNoise: loadStoredBool(STORAGE_KEYS.hideNoise, true),
    watchTags: loadStoredArray(STORAGE_KEYS.watchTags, DEFAULT_WATCH_TAGS),
    bookmarks: new Set(loadStoredArray(STORAGE_KEYS.bookmarks, [])),
    clips: new Set(loadStoredArray(STORAGE_KEYS.clips, [])),
    refreshing: false,
  };

  const dom = {};
  let toastTimer = null;

  function loadStoredString(key, fallback) {
    try {
      const val = localStorage.getItem(key);
      return val || fallback;
    } catch (_) {
      return fallback;
    }
  }

  function loadStoredBool(key, fallback) {
    try {
      const val = localStorage.getItem(key);
      if (val === null) return fallback;
      return val === "true";
    } catch (_) {
      return fallback;
    }
  }

  function loadStoredArray(key, fallback) {
    try {
      const raw = localStorage.getItem(key);
      if (!raw) return [...fallback];
      const parsed = JSON.parse(raw);
      return Array.isArray(parsed) ? parsed : [...fallback];
    } catch (_) {
      return [...fallback];
    }
  }

  function saveStorage(key, value) {
    try {
      localStorage.setItem(key, typeof value === "string" ? value : JSON.stringify(value));
    } catch (_) {
      // Ignore storage quota / privacy mode failures
    }
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeExternalUrl(url) {
    const text = String(url || "").trim();
    if (/^https?:\/\//i.test(text)) {
      return text;
    }
    return "#";
  }

  function showToast(message) {
    if (!dom.toast) return;
    dom.toast.textContent = message;
    dom.toast.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      dom.toast.classList.add("hidden");
    }, 2600);
  }

  function escapeRegExp(s) {
    return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }

  function computeMatchedKeywords(item, watchTags) {
    const haystack = [
      item.title || "",
      item.raw_title || "",
      item.summary || "",
      item.source_name || "",
      item.category || "",
    ]
      .join(" ")
      .toLowerCase();

    const hits = [];
    for (const rawTag of watchTags) {
      const tag = String(rawTag || "").trim();
      if (!tag) continue;
      const key = tag.toLowerCase();
      const candidates = WATCH_SYNONYMS[key] || [key];
      let matched = false;
      for (const cand of candidates) {
        const c = cand.toLowerCase();
        if (/^[a-z0-9-]+$/.test(c) && c.length <= 4) {
          const re = new RegExp(`\\b${escapeRegExp(c)}\\b`, "i");
          if (re.test(haystack)) {
            matched = true;
            break;
          }
        } else if (haystack.includes(c)) {
          matched = true;
          break;
        }
      }
      if (matched && !hits.includes(tag)) {
        hits.push(tag);
      }
    }
    return hits;
  }

  function enrichItemWithWatchTags(item) {
    const matched = computeMatchedKeywords(item, state.watchTags);
    const tierBonus = item.tier === "T1" ? 10 : item.tier === "T1.5" ? 5 : 0;
    const baseHeat = Number(item.base_heat || 60);
    const mergedBonus = Number(item.merged_count || 1) > 1 ? 3 : 0;
    const kwBoost = Math.min(24, matched.length * 10);
    const noisePenalty = item.is_noise ? -30 : 0;
    const radarScore = Math.max(
      10,
      Math.min(99, baseHeat + tierBonus + kwBoost + mergedBonus + noisePenalty)
    );
    return {
      ...item,
      matched_keywords: matched,
      radar_boost: kwBoost,
      radar_score: radarScore,
    };
  }

  function getEnrichedItems() {
    if (!state.snapshot || !Array.isArray(state.snapshot.items)) return [];
    return state.snapshot.items
      .map(enrichItemWithWatchTags)
      .sort((a, b) => {
        if (Boolean(b.is_headline) !== Boolean(a.is_headline)) {
          return b.is_headline ? 1 : -1;
        }
        if (Boolean(a.is_noise) !== Boolean(b.is_noise)) {
          return a.is_noise ? 1 : -1;
        }
        if (b.radar_score !== a.radar_score) {
          return b.radar_score - a.radar_score;
        }
        return (b.base_heat || 0) - (a.base_heat || 0);
      });
  }

  function getEnrichedWall() {
    const wall = (state.snapshot && state.snapshot.wall) || {};
    return {
      aihot_daily: (wall.aihot_daily || []).map(enrichItemWithWatchTags),
      aihot_hot: (wall.aihot_hot || []).map(enrichItemWithWatchTags),
      hn_github: (wall.hn_github || []).map(enrichItemWithWatchTags),
    };
  }

  function itemPassesFilters(item) {
    if (state.hideNoise && item.is_noise) return false;
    if (state.tier !== "ALL" && item.tier !== state.tier) return false;
    if (state.onlyBookmarked && !state.bookmarks.has(item.id)) return false;
    if (state.activeWatchTag && !(item.matched_keywords || []).includes(state.activeWatchTag)) {
      return false;
    }
    if (state.search.trim()) {
      const q = state.search.trim().toLowerCase();
      const hay = [
        item.title,
        item.summary,
        item.source_name,
        item.category,
        (item.matched_keywords || []).join(" "),
      ]
        .join(" ")
        .toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  }

  function applyTheme(theme) {
    state.theme = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", state.theme);
    saveStorage(STORAGE_KEYS.theme, state.theme);

    if (dom.themeIconSun && dom.themeIconMoon && dom.themeToggleLabel) {
      if (state.theme === "dark") {
        dom.themeIconSun.classList.remove("hidden");
        dom.themeIconMoon.classList.add("hidden");
        dom.themeToggleLabel.textContent = "亮色";
      } else {
        dom.themeIconSun.classList.add("hidden");
        dom.themeIconMoon.classList.remove("hidden");
        dom.themeToggleLabel.textContent = "暗夜";
      }
    }
  }

  function setRuntimeMode(mode) {
    state.mode = mode;
    dom.runtimeModePill.classList.remove("mode-loading", "mode-local", "mode-static");
    const aihotUrl =
      state.snapshot && state.snapshot.meta && state.snapshot.meta.aihot_home_url
        ? safeExternalUrl(state.snapshot.meta.aihot_home_url)
        : "#";

    if (aihotUrl !== "#") {
      dom.aihotExternalLink.href = aihotUrl;
      dom.aihotExternalLink.classList.remove("hidden");
    }

    if (mode === "local") {
      dom.runtimeModePill.textContent = "本地实时服务";
      dom.runtimeModePill.classList.add("mode-local");
      dom.refreshBtnLabel.textContent = "立即刷新抓取";
      dom.staticModeNotice.classList.add("hidden");
    } else {
      dom.runtimeModePill.textContent = "GitHub Pages 静态快照";
      dom.runtimeModePill.classList.add("mode-static");
      dom.refreshBtnLabel.textContent = "重载静态快照";
      dom.staticModeNotice.classList.remove("hidden");
    }
  }

  function isLocalHost() {
    const h = (window.location && window.location.hostname) || "";
    return h === "127.0.0.1" || h === "localhost" || h === "[::1]";
  }

  async function loadInitialSnapshot() {
    // Only probe local /api/snapshot when running on localhost/127.0.0.1
    // so static GitHub Pages never triggers a noisy 404 console error.
    if (isLocalHost()) {
      try {
        const resp = await fetch("./api/snapshot", { cache: "no-store" });
        if (resp.ok) {
          const ct = resp.headers.get("content-type") || "";
          if (ct.includes("application/json")) {
            const data = await resp.json();
            if (data && Array.isArray(data.items)) {
              state.snapshot = data;
              setRuntimeMode(data.runtime_mode === "local" ? "local" : "static");
              renderAll();
              return;
            }
          }
        }
      } catch (_) {
        // Fallback to static snapshot below
      }
    }

    try {
      const resp = await fetch("./data/snapshot.json", { cache: "no-store" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      state.snapshot = data;
      setRuntimeMode("static");
      renderAll();
    } catch (err) {
      dom.headlineText.textContent = "快照载入失败，请检查服务或 snapshot.json。";
      showToast(`载入失败：${err.message || err}`);
    }
  }

  async function handleRefresh() {
    if (state.refreshing) return;
    state.refreshing = true;
    dom.refreshBtn.disabled = true;
    dom.refreshIcon.classList.add("spin");

    try {
      if (state.mode === "local") {
        dom.refreshBtnLabel.textContent = "正在多源抓取…";
        const resp = await fetch("./api/refresh", { method: "POST" });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const data = await resp.json();
        state.snapshot = data;
        setRuntimeMode("local");
        renderAll();
        const okCount = data.meta ? data.meta.sources_ok : 0;
        const total = data.meta ? data.meta.sources_total : 4;
        showToast(`刷新完成：${okCount}/${total} 个信源成功，共 ${data.items.length} 条去重情报`);
      } else {
        dom.refreshBtnLabel.textContent = "正在重载快照…";
        const resp = await fetch(`./data/snapshot.json?t=${Date.now()}`, { cache: "no-store" });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        state.snapshot = await resp.json();
        setRuntimeMode("static");
        renderAll();
        showToast(`已重载静态快照（${state.snapshot.generated_at || "最新"}），实时抓源请访问 AIHOT 官网或本地服务`);
      }
    } catch (err) {
      showToast(`刷新遇到问题：${err.message || err}`);
    } finally {
      state.refreshing = false;
      dom.refreshBtn.disabled = false;
      dom.refreshIcon.classList.remove("spin");
      dom.refreshBtnLabel.textContent = state.mode === "local" ? "立即刷新抓取" : "重载静态快照";
    }
  }

  function renderHeaderAndSources(allItems) {
    const snap = state.snapshot;
    if (!snap) return;

    dom.snapshotTimeText.textContent = `快照时间：${snap.generated_at || "--"}`;
    const meta = snap.meta || {};
    const mergedText = meta.merged_duplicates ? ` · 跨源去重 ${meta.merged_duplicates} 条` : "";
    dom.snapshotStatsText.textContent = `共 ${allItems.length} 条去重情报${mergedText}`;

    // Source health chips
    const sources = snap.sources || {};
    const keys = Object.keys(sources);
    dom.sourceHealthList.innerHTML = keys
      .map((k) => {
        const st = sources[k];
        const dotClass = st.ok ? "status-dot" : "status-dot err";
        const detail = st.ok ? `${st.count} 条` : "暂不可用(已隔离)";
        return `<span class="source-chip" title="${escapeHtml(st.error || `${st.latency_ms || 0}ms`)}">
          <span class="${dotClass}"></span>
          <span>${escapeHtml(st.label || k)}</span>
          <span class="chip-num">${escapeHtml(detail)}</span>
        </span>`;
      })
      .join("");

    // Headline spotlight
    dom.headlineText.textContent = snap.headline || (allItems[0] ? allItems[0].title : "暂无今日头条");
    const hitCount = allItems.filter((it) => (it.matched_keywords || []).length > 0).length;
    dom.headlineMeta.textContent = `雷达命中 ${hitCount} 条 · ${snap.date_label || ""}`;
  }

  function renderWatchTags(allItems) {
    // Count hits per watch tag across non-noise (or current noise setting) items
    const pool = state.hideNoise ? allItems.filter((it) => !it.is_noise) : allItems;
    dom.watchTagsList.innerHTML = state.watchTags
      .map((tag) => {
        const hitCount = pool.filter((it) => (it.matched_keywords || []).includes(tag)).length;
        const isSelected = state.activeWatchTag === tag;
        const classes = ["watch-tag-chip"];
        if (hitCount > 0) classes.push("has-hits");
        if (isSelected) classes.push("selected");
        return `<span class="${classes.join(" ")}">
          <button class="watch-tag-btn" type="button" data-action="filter-tag" data-tag="${escapeHtml(tag)}">
            <span>${escapeHtml(tag)}</span>
            <span class="watch-tag-count">${hitCount}</span>
          </button>
          <button class="watch-tag-remove" type="button" data-action="remove-tag" data-tag="${escapeHtml(tag)}" title="移除 ${escapeHtml(tag)}" aria-label="移除 ${escapeHtml(tag)}">×</button>
        </span>`;
      })
      .join("");
  }

  function tierClass(tier) {
    if (tier === "T1") return "tier-T1";
    if (tier === "T1.5") return "tier-T15";
    return "tier-T2";
  }

  function renderBriefView(filteredItems) {
    dom.briefCountBadge.textContent = String(filteredItems.length);

    if (filteredItems.length === 0) {
      dom.briefGrid.innerHTML = "";
      dom.briefEmpty.classList.remove("hidden");
      return;
    }
    dom.briefEmpty.classList.add("hidden");

    dom.briefGrid.innerHTML = filteredItems
      .map((it) => {
        const isBookmarked = state.bookmarks.has(it.id);
        const isClipped = state.clips.has(it.id);
        const safeHref = safeExternalUrl(it.source_url);
        const cardClasses = ["brief-card"];
        if (isClipped) cardClasses.push("is-clipped");
        if (it.is_noise) cardClasses.push("is-noise");

        const mergedBadge =
          Number(it.merged_count || 1) > 1
            ? `<span class="merged-pill">多源验证 ×${it.merged_count}</span>`
            : "";

        const noiseBadge = it.is_noise
          ? `<span class="noise-pill" title="${escapeHtml(it.noise_reason || "低信号杂讯")}">低噪</span>`
          : "";

        const kwBadges = (it.matched_keywords || []).length
          ? `<div class="card-keywords">${it.matched_keywords
              .map((kw) => `<span class="kw-badge"># ${escapeHtml(kw)}</span>`)
              .join("")}</div>`
          : "";

        const relatedHtml = (it.related || []).length
          ? `<div class="card-related">${it.related
              .slice(0, 2)
              .map(
                (r) =>
                  `<a href="${escapeHtml(safeExternalUrl(r.url))}" target="_blank" rel="noopener noreferrer">↳ 相关：${escapeHtml(r.title)}</a>`
              )
              .join("")}</div>`
          : "";

        const scoreHot = it.radar_score >= 85 ? "hot" : "";

        return `<article class="${cardClasses.join(" ")}" data-id="${escapeHtml(it.id)}">
          <div class="card-top-meta">
            <div class="card-badges-left">
              <span class="tier-badge ${tierClass(it.tier)}">${escapeHtml(it.tier_label || it.tier)}</span>
              <span class="source-pill" title="${escapeHtml(it.source_name || "")}">${escapeHtml(it.source_name || it.channel_label || "")}</span>
              ${mergedBadge}
              ${noiseBadge}
            </div>
            <div class="card-score-right">
              ${it.published_at ? `<span class="card-time">${escapeHtml(it.published_at)}</span>` : ""}
              <span class="radar-score-pill ${scoreHot}" title="雷达综合分（含关注词加权）">⚡ ${it.radar_score}</span>
            </div>
          </div>

          <h3 class="card-title">
            <a href="${escapeHtml(safeHref)}" target="_blank" rel="noopener noreferrer">${escapeHtml(it.title)}</a>
          </h3>

          <p class="card-summary">${escapeHtml(it.summary || "")}</p>
          ${relatedHtml}
          ${kwBadges}

          <div class="card-footer">
            <div class="card-actions-left">
              <button class="card-action-btn ${isBookmarked ? "bookmarked" : ""}" type="button" data-action="toggle-bookmark" data-id="${escapeHtml(it.id)}">
                <span>${isBookmarked ? "★ 已收藏" : "☆ 收藏"}</span>
              </button>
              <label class="clip-label ${isClipped ? "checked" : ""}">
                <input type="checkbox" data-action="toggle-clip" data-id="${escapeHtml(it.id)}" ${isClipped ? "checked" : ""}>
                <span>加入剪报</span>
              </label>
              <button class="card-action-btn" type="button" data-action="copy-one" data-id="${escapeHtml(it.id)}">复制</button>
            </div>
            <a class="source-open-link" href="${escapeHtml(safeHref)}" target="_blank" rel="noopener noreferrer">原文 ↗</a>
          </div>
        </article>`;
      })
      .join("");
  }

  function renderWallColumn(container, countEl, items) {
    const filtered = items.filter(itemPassesFilters);
    countEl.textContent = String(filtered.length);
    if (filtered.length === 0) {
      container.innerHTML = `<div class="wall-empty">当前筛选下该栏目暂无条目</div>`;
      return;
    }

    container.innerHTML = filtered
      .map((it, idx) => {
        const rankNum = it.rank || idx + 1;
        const isBookmarked = state.bookmarks.has(it.id);
        const isClipped = state.clips.has(it.id);
        const safeHref = safeExternalUrl(it.source_url);
        const kwHtml = (it.matched_keywords || [])
          .slice(0, 2)
          .map((kw) => `<span class="kw-badge">${escapeHtml(kw)}</span>`)
          .join("");

        return `<div class="wall-item ${isClipped ? "is-clipped" : ""}" data-id="${escapeHtml(it.id)}">
          <span class="wall-rank ${rankNum <= 3 ? "top3" : ""}">${rankNum}</span>
          <div class="wall-item-main">
            <a class="wall-item-title" href="${escapeHtml(safeHref)}" target="_blank" rel="noopener noreferrer">${escapeHtml(it.title)}</a>
            <div class="wall-item-meta">
              <span class="tier-badge ${tierClass(it.tier)}">${escapeHtml(it.tier)}</span>
              <span>${escapeHtml(it.source_name || "")}</span>
              ${it.published_at ? `<span>· ${escapeHtml(it.published_at)}</span>` : ""}
              <span>· ⚡${it.radar_score}</span>
              ${kwHtml}
            </div>
          </div>
          <div class="wall-mini-actions">
            <button class="mini-icon-btn ${isBookmarked ? "active-star" : ""}" type="button" data-action="toggle-bookmark" data-id="${escapeHtml(it.id)}" title="收藏">${isBookmarked ? "★" : "☆"}</button>
            <button class="mini-icon-btn ${isClipped ? "active-clip" : ""}" type="button" data-action="toggle-clip" data-id="${escapeHtml(it.id)}" title="加入剪报">${isClipped ? "✓" : "+"}</button>
          </div>
        </div>`;
      })
      .join("");
  }

  function getExportCandidateItems(allEnriched, visibleItems) {
    // Build lookup across both deduplicated brief items and wall items
    const byId = new Map();
    for (const it of allEnriched) byId.set(it.id, it);
    const wall = getEnrichedWall();
    for (const arr of [wall.aihot_daily, wall.aihot_hot, wall.hn_github]) {
      for (const it of arr) {
        if (!byId.has(it.id)) byId.set(it.id, it);
      }
    }

    if (state.clips.size > 0) {
      const picked = [];
      for (const id of state.clips) {
        if (byId.has(id)) picked.push(byId.get(id));
      }
      if (picked.length > 0) {
        return { modeLabel: `已选剪报 ${picked.length} 条`, items: picked };
      }
    }
    if (state.onlyBookmarked && state.bookmarks.size > 0) {
      const starred = visibleItems.slice(0, 20);
      return { modeLabel: `已收藏 ${starred.length} 条`, items: starred };
    }
    const topItems = visibleItems.slice(0, 12);
    return { modeLabel: `未手选，默认导出当前前 ${topItems.length} 条`, items: topItems };
  }

  function buildObsidianMarkdown(items) {
    const snap = state.snapshot || {};
    const dateLabel = snap.date_label || new Date().toISOString().slice(0, 10);
    const heading = `AI 热点每日简报 · ${dateLabel}`;
    const nowStr = new Date().toLocaleString("zh-CN", { hour12: false });

    const lines = [
      "---",
      `title: "${heading}"`,
      `date: ${dateLabel}`,
      "tags: [AI热点, 每日简报, AIHOT雷达]",
      `count: ${items.length}`,
      "---",
      "",
      `# ${heading}`,
      "",
      `> 生成时间：${nowStr} · 收录 **${items.length}** 条精选情报 · 雷达关注词：${state.watchTags.join(" / ")}`,
      "",
      "## 核心速览（结论先行）",
      "",
    ];

    items.forEach((it, idx) => {
      const kws = (it.matched_keywords || []).length
        ? ` · 命中：\`${it.matched_keywords.join("`, `")}\``
        : "";
      lines.push(`### ${idx + 1}. ${it.title}`);
      lines.push(
        `- **分级**：\`${it.tier_label || it.tier}\` · **雷达分**：\`${it.radar_score}\` · **来源**：${it.source_name || it.channel_label || "AIHOT"}${kws}`
      );
      if (it.summary) {
        lines.push(`- **要点**：${it.summary}`);
      }
      lines.push(`- **原文**：[${it.source_url}](${it.source_url})`);
      lines.push("");
    });

    lines.push("---");
    lines.push("*由「我的个人 AI 热点雷达站 (my-aihot-radar)」自动整理导出，重要事实请以原文链接为准。*");
    return lines.join("\n") + "\n";
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (_) {
      // Fallback below
    }
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    return ok;
  }

  function downloadMarkdownFile(md, filename) {
    const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function renderExportDock(allEnriched, visibleItems) {
    const candidate = getExportCandidateItems(allEnriched, visibleItems);
    dom.clipStatusText.textContent = candidate.modeLabel;
    dom.clipSummaryPill.textContent =
      state.clips.size > 0 ? `已选 ${state.clips.size} 条` : "剪报栏";
    if (state.clips.size > 0) {
      dom.clearClipsBtn.classList.remove("hidden");
    } else {
      dom.clearClipsBtn.classList.add("hidden");
    }
  }

  function renderViewSwitch() {
    const isBrief = state.view !== "wall";
    dom.tabBrief.classList.toggle("active", isBrief);
    dom.tabBrief.setAttribute("aria-selected", String(isBrief));
    dom.tabWall.classList.toggle("active", !isBrief);
    dom.tabWall.setAttribute("aria-selected", String(!isBrief));
    dom.briefView.classList.toggle("hidden", !isBrief);
    dom.wallView.classList.toggle("hidden", isBrief);
  }

  function renderAll() {
    if (!state.snapshot) return;
    const allEnriched = getEnrichedItems();
    const noiseCount = allEnriched.filter((it) => it.is_noise).length;
    const visibleBrief = allEnriched.filter(itemPassesFilters);

    renderHeaderAndSources(allEnriched);
    renderWatchTags(allEnriched);
    renderViewSwitch();

    // Update filter chip counts/states
    dom.bookmarkCountBadge.textContent = String(state.bookmarks.size);
    dom.bookmarkFilterBtn.classList.toggle("active", state.onlyBookmarked);
    dom.bookmarkFilterBtn.setAttribute("aria-pressed", String(state.onlyBookmarked));

    dom.noiseCountBadge.textContent = String(noiseCount);
    dom.noiseToggleBtn.classList.toggle("active", state.hideNoise);
    dom.noiseToggleBtn.setAttribute("aria-pressed", String(state.hideNoise));
    dom.noiseToggleText.textContent = state.hideNoise ? "已隐藏杂讯" : "显示含杂讯";

    document.querySelectorAll(".tier-pills .filter-pill").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tier === state.tier);
    });

    renderBriefView(visibleBrief);

    const wall = getEnrichedWall();
    renderWallColumn(dom.wallColDaily, dom.wallCountDaily, wall.aihot_daily);
    renderWallColumn(dom.wallColHot, dom.wallCountHot, wall.aihot_hot);
    renderWallColumn(dom.wallColHnGh, dom.wallCountHnGh, wall.hn_github);

    renderExportDock(allEnriched, visibleBrief);
  }

  function toggleBookmark(id) {
    if (state.bookmarks.has(id)) {
      state.bookmarks.delete(id);
      showToast("已取消收藏");
    } else {
      state.bookmarks.add(id);
      showToast("已加入收藏 ★");
    }
    saveStorage(STORAGE_KEYS.bookmarks, [...state.bookmarks]);
    renderAll();
  }

  function toggleClip(id) {
    if (state.clips.has(id)) {
      state.clips.delete(id);
    } else {
      state.clips.add(id);
    }
    saveStorage(STORAGE_KEYS.clips, [...state.clips]);
    renderAll();
  }

  function bindEvents() {
    dom.themeToggleBtn.addEventListener("click", () => {
      applyTheme(state.theme === "dark" ? "light" : "dark");
    });

    dom.refreshBtn.addEventListener("click", handleRefresh);

    dom.tabBrief.addEventListener("click", () => {
      state.view = "brief";
      saveStorage(STORAGE_KEYS.view, "brief");
      renderAll();
    });

    dom.tabWall.addEventListener("click", () => {
      state.view = "wall";
      saveStorage(STORAGE_KEYS.view, "wall");
      renderAll();
    });

    dom.searchInput.addEventListener("input", (e) => {
      state.search = e.target.value || "";
      renderAll();
    });

    document.querySelectorAll(".tier-pills .filter-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.tier = btn.dataset.tier || "ALL";
        renderAll();
      });
    });

    dom.bookmarkFilterBtn.addEventListener("click", () => {
      state.onlyBookmarked = !state.onlyBookmarked;
      renderAll();
    });

    dom.noiseToggleBtn.addEventListener("click", () => {
      state.hideNoise = !state.hideNoise;
      saveStorage(STORAGE_KEYS.hideNoise, String(state.hideNoise));
      renderAll();
    });

    dom.clearFiltersBtn.addEventListener("click", () => {
      state.tier = "ALL";
      state.search = "";
      state.activeWatchTag = null;
      state.onlyBookmarked = false;
      state.hideNoise = false;
      dom.searchInput.value = "";
      renderAll();
    });

    // Watch tags delegation
    dom.watchTagsList.addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-action]");
      if (!btn) return;
      const action = btn.dataset.action;
      const tag = btn.dataset.tag;
      if (action === "filter-tag") {
        state.activeWatchTag = state.activeWatchTag === tag ? null : tag;
        renderAll();
      } else if (action === "remove-tag") {
        state.watchTags = state.watchTags.filter((t) => t !== tag);
        if (state.activeWatchTag === tag) state.activeWatchTag = null;
        saveStorage(STORAGE_KEYS.watchTags, state.watchTags);
        renderAll();
        showToast(`已移除雷达词「${tag}」`);
      }
    });

    dom.addWatchTagForm.addEventListener("submit", (e) => {
      e.preventDefault();
      const val = (dom.newWatchTagInput.value || "").trim();
      if (!val) return;
      if (!state.watchTags.some((t) => t.toLowerCase() === val.toLowerCase())) {
        state.watchTags.push(val);
        saveStorage(STORAGE_KEYS.watchTags, state.watchTags);
        showToast(`已添加雷达词「${val}」，已实时重算命中`);
      } else {
        showToast(`雷达词「${val}」已存在`);
      }
      dom.newWatchTagInput.value = "";
      renderAll();
    });

    dom.resetWatchTagsBtn.addEventListener("click", () => {
      state.watchTags = [...DEFAULT_WATCH_TAGS];
      state.activeWatchTag = null;
      saveStorage(STORAGE_KEYS.watchTags, state.watchTags);
      renderAll();
      showToast("已恢复默认个人关注雷达词");
    });

    // Item actions delegation (both brief cards & wall rows)
    const handleItemAction = async (e) => {
      const el = e.target.closest("[data-action]");
      if (!el) return;
      const action = el.dataset.action;
      const id = el.dataset.id;
      if (!id) return;

      if (action === "toggle-bookmark") {
        toggleBookmark(id);
      } else if (action === "toggle-clip") {
        toggleClip(id);
      } else if (action === "copy-one") {
        const all = getEnrichedItems();
        const found = all.find((x) => x.id === id);
        if (found) {
          const singleMd = `- **${found.title}**（${found.tier_label} · ${found.source_name}）\n  ${found.summary}\n  原文：${found.source_url}`;
          await copyText(singleMd);
          showToast("已复制该条简报 Markdown");
        }
      }
    };

    dom.briefGrid.addEventListener("click", handleItemAction);
    dom.wallView.addEventListener("click", handleItemAction);

    // Export dock actions
    dom.selectTopBtn.addEventListener("click", () => {
      const visible = getEnrichedItems().filter(itemPassesFilters).slice(0, 10);
      visible.forEach((it) => state.clips.add(it.id));
      saveStorage(STORAGE_KEYS.clips, [...state.clips]);
      renderAll();
      showToast(`已勾选当前前 ${visible.length} 条加入剪报`);
    });

    dom.clearClipsBtn.addEventListener("click", () => {
      state.clips.clear();
      saveStorage(STORAGE_KEYS.clips, []);
      renderAll();
      showToast("已清空剪报选择");
    });

    const getCurrentMarkdownBundle = () => {
      const all = getEnrichedItems();
      const visible = all.filter(itemPassesFilters);
      const { items } = getExportCandidateItems(all, visible);
      const md = buildObsidianMarkdown(items);
      const dateStr = (state.snapshot && state.snapshot.date_label) || new Date().toISOString().slice(0, 10);
      return { md, filename: `${dateStr}-AI热点简报.md`, count: items.length };
    };

    dom.copyMdBtn.addEventListener("click", async () => {
      const bundle = getCurrentMarkdownBundle();
      await copyText(bundle.md);
      showToast(`已复制 ${bundle.count} 条 Obsidian 简报 Markdown`);
    });

    dom.exportMdBtn.addEventListener("click", () => {
      const bundle = getCurrentMarkdownBundle();
      downloadMarkdownFile(bundle.md, bundle.filename);
      showToast(`已导出 ${bundle.filename}（${bundle.count} 条）`);
    });

    dom.previewMdBtn.addEventListener("click", () => {
      const bundle = getCurrentMarkdownBundle();
      dom.mdPreviewContent.textContent = bundle.md;
      dom.mdModal.classList.remove("hidden");
    });

    dom.closeModalBtn.addEventListener("click", () => {
      dom.mdModal.classList.add("hidden");
    });

    dom.mdModal.addEventListener("click", (e) => {
      if (e.target === dom.mdModal) {
        dom.mdModal.classList.add("hidden");
      }
    });

    dom.modalCopyBtn.addEventListener("click", async () => {
      const bundle = getCurrentMarkdownBundle();
      await copyText(bundle.md);
      showToast(`已复制 ${bundle.count} 条 Markdown`);
    });

    dom.modalDownloadBtn.addEventListener("click", () => {
      const bundle = getCurrentMarkdownBundle();
      downloadMarkdownFile(bundle.md, bundle.filename);
      showToast(`已导出 ${bundle.filename}`);
    });
  }

  function cacheDom() {
    const ids = [
      "runtimeModePill",
      "snapshotTimeText",
      "snapshotStatsText",
      "aihotExternalLink",
      "themeToggleBtn",
      "themeIconSun",
      "themeIconMoon",
      "themeToggleLabel",
      "refreshBtn",
      "refreshIcon",
      "refreshBtnLabel",
      "sourceHealthList",
      "staticModeNotice",
      "headlineText",
      "headlineMeta",
      "tabBrief",
      "tabWall",
      "briefCountBadge",
      "wallCountBadge",
      "searchInput",
      "bookmarkFilterBtn",
      "bookmarkCountBadge",
      "noiseToggleBtn",
      "noiseToggleText",
      "noiseCountBadge",
      "watchTagsList",
      "addWatchTagForm",
      "newWatchTagInput",
      "resetWatchTagsBtn",
      "briefView",
      "briefGrid",
      "briefEmpty",
      "clearFiltersBtn",
      "wallView",
      "wallColDaily",
      "wallColHot",
      "wallColHnGh",
      "wallCountDaily",
      "wallCountHot",
      "wallCountHnGh",
      "clipSummaryPill",
      "clipStatusText",
      "selectTopBtn",
      "clearClipsBtn",
      "previewMdBtn",
      "copyMdBtn",
      "exportMdBtn",
      "mdModal",
      "mdPreviewContent",
      "closeModalBtn",
      "modalCopyBtn",
      "modalDownloadBtn",
      "toast",
    ];
    for (const id of ids) {
      dom[id] = document.getElementById(id);
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    cacheDom();
    applyTheme(state.theme);
    bindEvents();
    loadInitialSnapshot();
  });
})();
