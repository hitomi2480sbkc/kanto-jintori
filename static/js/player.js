// 参加者向けフロントエンドロジック（Leaflet地図・SSEリアルタイム同期・申請フォーム）

let map;
let geoLayer;
let railLayer = null;
let stationLayer = null;
let showRailways = true;
let userMarker = null;
let gameState = null;
let muniByCode = {};
let selectedCode = null;
let geojsonCache = null;

const RAIL_STYLES = {
  jr: { color: "#22c55e", weight: 2.5, opacity: 0.9 },
  subway: { color: "#38bdf8", weight: 2.2, opacity: 0.9, dashArray: "6, 4" },
  major_private: { color: "#f59e0b", weight: 2.2, opacity: 0.9 },
  other_private: { color: "#c084fc", weight: 1.8, opacity: 0.85, dashArray: "2, 4" },
};

// ローカルストレージからログイン情報復元
let viewerTeam = localStorage.getItem("jintori_team") || "";
let playerName = localStorage.getItem("jintori_name") || "";

const TAMA_PLAZA = [35.5772, 139.5582];

function showToast(msg) {
  const box = document.getElementById("toastContainer");
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 5500);
}

function starsText(d) {
  return "★".repeat(d) + "☆".repeat(Math.max(0, 5 - d));
}

function initMap() {
  map = L.map("map", { zoomControl: true }).setView([35.72, 139.65], 9);

  L.tileLayer("https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png", {
    attribution: "&copy; OpenStreetMap &copy; CARTO",
    maxZoom: 18,
  }).addTo(map);

  // スタート地：たまプラーザ駅マーカー
  const startIcon = L.divIcon({
    className: "start-pin",
    html: `<div style="background:#f59e0b;color:#0f172a;font-weight:800;font-size:11px;padding:3px 7px;border-radius:999px;border:2px solid #fff;white-space:nowrap;box-shadow:0 2px 8px rgba(0,0,0,0.6);">🚉 たまプラーザ駅</div>`,
    iconSize: [120, 24],
    iconAnchor: [60, 12],
  });
  L.marker(TAMA_PLAZA, { icon: startIcon, zIndexOffset: 1000 })
    .addTo(map)
    .bindPopup("<b>スタート地: たまプラーザ駅</b><br>ゲーム時間: 09:00〜21:00");

  // 鉄道・駅レイヤー専用のペインを作成（市区町村ポリゴンの上、かつクリック透過で操作を邪魔しない）
  map.createPane("railPane");
  map.getPane("railPane").style.zIndex = 450;
  map.getPane("railPane").style.pointerEvents = "none";

  map.createPane("stationPane");
  map.getPane("stationPane").style.zIndex = 460;
  map.getPane("stationPane").style.pointerEvents = "none";
}

async function loadRailwaysAndStations() {
  try {
    const [rwRes, stRes] = await Promise.all([fetch("/api/railways"), fetch("/api/stations")]);
    if (rwRes.ok) {
      const rwData = await rwRes.json();
      const canvasRenderer = L.canvas({ pane: "railPane" });
      railLayer = L.geoJSON(rwData, {
        pane: "railPane",
        renderer: canvasRenderer,
        interactive: false,
        style: (feat) => RAIL_STYLES[feat.properties.category] || RAIL_STYLES.other_private,
      });
      if (showRailways) railLayer.addTo(map);
    }
    if (stRes.ok) {
      const stData = await stRes.json();
      const stRenderer = L.canvas({ pane: "stationPane" });
      const markers = stData.map(([lat, lon, cat]) => {
        const stStyle = RAIL_STYLES[cat] || RAIL_STYLES.other_private;
        return L.circleMarker([lat, lon], {
          pane: "stationPane",
          renderer: stRenderer,
          interactive: false,
          radius: 2.6,
          color: "#0f172a",
          weight: 1,
          fillColor: stStyle.color,
          fillOpacity: 0.95,
        });
      });
      stationLayer = L.layerGroup(markers);
      if (showRailways) stationLayer.addTo(map);
    }
  } catch (e) {
    console.warn("鉄道・駅データの読み込みをスキップ:", e);
  }
}

function toggleRailways() {
  showRailways = !showRailways;
  const btn = document.getElementById("railToggleBtn");
  const leg = document.getElementById("railLegend");
  if (showRailways) {
    if (railLayer) railLayer.addTo(map);
    if (stationLayer) stationLayer.addTo(map);
    btn.textContent = "🚃 路線・駅 ON";
    leg.classList.remove("hidden");
  } else {
    if (railLayer) map.removeLayer(railLayer);
    if (stationLayer) map.removeLayer(stationLayer);
    btn.textContent = "🚃 路線・駅 OFF";
    leg.classList.add("hidden");
  }
}

function getPolygonStyle(code) {
  const m = muniByCode[code];
  const isSelected = code === selectedCode;
  let fillColor = "#334155";
  let fillOpacity = 0.25;
  let color = "#64748b";
  let weight = 0.8;

  if (m && m.owner_team === "A") {
    fillColor = (gameState?.settings?.team_a_color) || "#ef4444";
    fillOpacity = 0.62;
    color = fillColor;
    weight = 1.6;
  } else if (m && m.owner_team === "B") {
    fillColor = (gameState?.settings?.team_b_color) || "#3b82f6";
    fillOpacity = 0.62;
    color = fillColor;
    weight = 1.6;
  }

  if (isSelected) {
    color = "#facc15";
    weight = 2.8;
    fillOpacity = Math.max(fillOpacity, 0.45);
  }
  return { fillColor, fillOpacity, color, weight };
}

async function loadGeoJSON() {
  const res = await fetch("/api/geojson");
  geojsonCache = await res.json();
  renderGeoLayer();
}

function renderGeoLayer() {
  if (!geojsonCache) return;
  if (geoLayer) {
    geoLayer.setStyle((feat) => getPolygonStyle(feat.properties.code));
    return;
  }
  geoLayer = L.geoJSON(geojsonCache, {
    style: (feat) => getPolygonStyle(feat.properties.code),
    onEachFeature: (feat, layer) => {
      const code = feat.properties.code;
      layer.on("click", () => {
        selectMunicipality(code);
      });
      layer.bindTooltip(
        () => {
          const m = muniByCode[code];
          if (!m) return feat.properties.name;
          const ownerTxt =
            m.owner_team === "A"
              ? `【${gameState.settings.team_a_name}】`
              : m.owner_team === "B"
              ? `【${gameState.settings.team_b_name}】`
              : "【未獲得】";
          return `<b>${m.name}</b> ${ownerTxt}<br>${m.area_km2} km² / 約${m.transit_minutes}分 / ${starsText(m.difficulty)}`;
        },
        { sticky: true, direction: "top" }
      );
    },
  }).addTo(map);
}

async function fetchState() {
  const q = viewerTeam ? `?viewer_team=${encodeURIComponent(viewerTeam)}` : "";
  const res = await fetch(`/api/state${q}`);
  gameState = await res.json();

  muniByCode = {};
  for (const m of gameState.municipalities) {
    muniByCode[m.code] = m;
  }

  updateHeaderUI();
  renderGeoLayer();
  if (selectedCode) {
    renderSelectedDetail();
  }
  renderMissions();
  renderMyClaims();
  applyFilters();
}

function updateHeaderUI() {
  const s = gameState.settings;
  const sc = gameState.scores;
  const rev = gameState.reveal;

  // ゲームステータス
  const stMap = {
    waiting: ["待機中", "badge-waiting"],
    running: ["開催中", "badge-running"],
    paused: ["一時停止", "badge-paused"],
    finished: ["終了", "badge-finished"],
  };
  const [stLabel, stClass] = stMap[s.game_status] || ["待機中", "badge-waiting"];
  const stEl = document.getElementById("gameStatusBadge");
  stEl.textContent = stLabel;
  stEl.className = `badge ${stClass}`;

  // 時刻表示
  const timePart = (gameState.server_time_jst || "").slice(11, 16);
  document.getElementById("clockBadge").textContent = `現在 ${timePart} / ${s.start_time}〜${s.end_time}`;

  // 相手情報公開バッジ
  const revEl = document.getElementById("revealBadge");
  if (rev.is_revealed) {
    revEl.className = "badge badge-reveal-on";
    revEl.textContent = `👁️ 相手公開中: ${rev.reason}`;
  } else {
    revEl.className = "badge badge-reveal-off";
    revEl.textContent = `🔒 ${rev.reason}`;
  }

  // ログイン表示
  const pEl = document.getElementById("playerBadge");
  if (viewerTeam) {
    const tName = viewerTeam === "A" ? s.team_a_name : s.team_b_name;
    pEl.textContent = `${tName} / ${playerName || "メンバー"}`;
  } else {
    pEl.textContent = "ログイン（観戦中）";
  }

  // スコアボード Team A
  document.getElementById("teamAName").textContent = sc.A.name;
  document.getElementById("teamACard").style.borderLeftColor = sc.A.color;
  if (sc.A.hidden) {
    document.getElementById("teamACount").textContent = "🔒 非公開";
    document.getElementById("teamAScore").textContent = "??? km²";
    document.getElementById("teamASub").textContent = rev.reason;
  } else {
    document.getElementById("teamACount").textContent = `${sc.A.count} 自治体`;
    document.getElementById("teamAScore").textContent = `${sc.A.total_area_km2.toLocaleString()} km²`;
    document.getElementById("teamASub").textContent = `陣地 ${sc.A.territory_area_km2} + ボーナス ${sc.A.bonus_area_km2}`;
  }

  // スコアボード Team B
  document.getElementById("teamBName").textContent = sc.B.name;
  document.getElementById("teamBCard").style.borderLeftColor = sc.B.color;
  if (sc.B.hidden) {
    document.getElementById("teamBCount").textContent = "🔒 非公開";
    document.getElementById("teamBScore").textContent = "??? km²";
    document.getElementById("teamBSub").textContent = rev.reason;
  } else {
    document.getElementById("teamBCount").textContent = `${sc.B.count} 自治体`;
    document.getElementById("teamBScore").textContent = `${sc.B.total_area_km2.toLocaleString()} km²`;
    document.getElementById("teamBSub").textContent = `陣地 ${sc.B.territory_area_km2} + ボーナス ${sc.B.bonus_area_km2}`;
  }

  // 全体アナウンス
  const annEl = document.getElementById("announcementBanner");
  if (s.announcement && s.announcement.trim()) {
    annEl.textContent = `📢 管理人アナウンス: ${s.announcement}`;
    annEl.classList.remove("hidden");
  } else {
    annEl.classList.add("hidden");
  }

  // 発動中ミッションバナー
  const activeMissions = (gameState.missions || []).filter((m) => m.status === "active");
  const mBan = document.getElementById("missionBanner");
  if (activeMissions.length > 0) {
    document.getElementById("missionBannerText").textContent =
      `⚡ ミッション発動中（${activeMissions.length}件）: ${activeMissions[0].title}`;
    mBan.classList.remove("hidden");
  } else {
    mBan.classList.add("hidden");
  }
}

function selectMunicipality(code, panTo = false) {
  selectedCode = code;
  renderGeoLayer();
  renderSelectedDetail();
  switchTab("detail");
  const m = muniByCode[code];
  if (panTo && m) {
    map.setView([m.lat, m.lon], 12);
  }
}

function renderSelectedDetail() {
  const m = muniByCode[selectedCode];
  if (!m) return;
  document.getElementById("noSelectionMsg").classList.add("hidden");
  document.getElementById("muniDetailCard").classList.remove("hidden");

  document.getElementById("dName").textContent = m.name;
  document.getElementById("dPref").textContent = `${m.prefecture}（コード: ${m.code}）`;
  document.getElementById("dArea").textContent = `${m.area_km2} km²`;
  const srcTag = m.transit_source === "google_maps_api" ? "実測" : "推定";
  document.getElementById("dTime").textContent = `約 ${m.transit_minutes} 分 (${srcTag})`;
  document.getElementById("dDiff").textContent = `${starsText(m.difficulty)} (Lv.${m.difficulty})`;
  document.getElementById("dEff").textContent = `${(m.area_km2 / Math.max(1, m.transit_minutes)).toFixed(2)} km²/分`;
  document.getElementById("dTransitSummary").textContent = m.transit_summary ? `🚆 経路: ${m.transit_summary}` : "";
  document.getElementById("dQuestTitle").textContent = m.quest_title || `${m.name}クエスト`;
  document.getElementById("dQuestDesc").textContent = m.quest_description || "クエスト未設定";

  const badge = document.getElementById("dOwnerBadge");
  if (m.owner_team === "A") {
    badge.textContent = `${gameState.settings.team_a_name} 獲得済`;
    badge.style.background = gameState.settings.team_a_color;
    badge.style.color = "#fff";
  } else if (m.owner_team === "B") {
    badge.textContent = `${gameState.settings.team_b_name} 獲得済`;
    badge.style.background = gameState.settings.team_b_color;
    badge.style.color = "#fff";
  } else {
    badge.textContent = "未獲得（または非公開）";
    badge.style.background = "#334155";
    badge.style.color = "#e2e8f0";
  }
}

let selectedClaimFiles = [];

function handleClaimPhotosSelected(e) {
  const incoming = Array.from(e.target.files || []);
  if (incoming.length === 0) return;

  for (const file of incoming) {
    if (selectedClaimFiles.length >= 5) {
      showToast("写真は最大5枚まで選択できます");
      break;
    }
    const dup = selectedClaimFiles.some(
      (f) => f.name === file.name && f.size === file.size && f.lastModified === file.lastModified
    );
    if (!dup) {
      selectedClaimFiles.push(file);
    }
  }
  e.target.value = "";
  renderClaimPhotoPreview();
}

function removeClaimPhoto(idx) {
  selectedClaimFiles.splice(idx, 1);
  renderClaimPhotoPreview();
}

function renderClaimPhotoPreview() {
  const box = document.getElementById("claimPhotoPreview");
  if (!box) return;
  if (selectedClaimFiles.length === 0) {
    box.innerHTML = "";
    return;
  }
  box.innerHTML =
    `<div style="grid-column:1/-1;font-size:0.75rem;color:var(--text-muted);">選択中: ${selectedClaimFiles.length} / 5 枚</div>` +
    selectedClaimFiles
      .map((file, idx) => {
        const url = URL.createObjectURL(file);
        return `
          <div class="claim-photo-thumb">
            <img src="${url}" alt="プレビュー${idx + 1}" onload="URL.revokeObjectURL(this.src)" />
            <button type="button" class="claim-photo-remove" onclick="removeClaimPhoto(${idx})" title="削除">×</button>
          </div>
        `;
      })
      .join("");
}

async function submitClaim(e) {
  e.preventDefault();
  if (!viewerTeam) {
    openLoginModal();
    showToast("先に所属チームでログインしてください");
    return;
  }
  if (!selectedCode) return;

  const btn = document.getElementById("claimSubmitBtn");
  btn.disabled = true;
  btn.textContent = "送信中...";

  try {
    const fd = new FormData();
    fd.append("municipality_code", selectedCode);
    fd.append("team", viewerTeam);
    fd.append("player_name", playerName || `チーム${viewerTeam}`);
    fd.append("comment", document.getElementById("claimComment").value);
    for (const file of selectedClaimFiles.slice(0, 5)) {
      fd.append("photos", file);
    }
    const res = await fetch("/api/claims", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || "送信に失敗しました");
    }
    document.getElementById("claimComment").value = "";
    document.getElementById("claimPhoto").value = "";
    selectedClaimFiles = [];
    renderClaimPhotoPreview();
    showToast("🚩 クリア申請を管理人に送信しました！承認をお待ちください。");
    await fetchState();
  } catch (err) {
    showToast(`エラー: ${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = "🚩 クエストクリア申請を送る";
  }
}

function extractYouTubeId(url) {
  if (!url) return "";
  try {
    const u = new URL(url);
    if (u.hostname.includes("youtu.be")) {
      return u.pathname.replace(/^\//, "").split("/")[0];
    }
    if (u.hostname.includes("youtube.com")) {
      if (u.searchParams.get("v")) return u.searchParams.get("v");
      const m = u.pathname.match(/\/(?:shorts|embed|live)\/([^/?#]+)/);
      if (m) return m[1];
    }
  } catch {}
  return "";
}

function renderMissions() {
  const box = document.getElementById("missionsList");
  const list = gameState?.missions || [];
  if (list.length === 0) {
    box.innerHTML = `<div class="card"><div class="card-title">現在発動中のミッションはありません</div><p style="font-size:0.82rem;color:var(--text-muted);">指定時刻になると自動でミッションが発動し、通知が届きます。</p></div>`;
    return;
  }
  box.innerHTML = list
    .map((m) => {
      const isAct = m.status === "active";
      const stBadge = isAct
        ? `<span class="badge badge-running">⚡ 発動中</span>`
        : `<span class="badge badge-paused">終了</span>`;
      const winner = m.winner_team
        ? `<div style="margin-top:0.4rem;font-size:0.8rem;color:#86efac;">🏆 達成: ${m.winner_team === "A" ? gameState.settings.team_a_name : gameState.settings.team_b_name}</div>`
        : "";
      const ytId = extractYouTubeId(m.video_url);
      const videoUrlHtml = m.video_url
        ? ytId
          ? `
            <div style="margin-top:0.55rem;">
              <div style="position:relative;padding-bottom:56.25%;height:0;overflow:hidden;border-radius:8px;background:#000;">
                <iframe src="https://www.youtube.com/embed/${ytId}" title="ミッション動画" frameborder="0" allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture" allowfullscreen style="position:absolute;top:0;left:0;width:100%;height:100%;"></iframe>
              </div>
              <a href="${m.video_url}" target="_blank" rel="noopener" style="display:inline-block;margin-top:0.3rem;font-size:0.78rem;">▶ YouTubeで開く</a>
            </div>
          `
          : `<div style="margin-top:0.5rem;"><a href="${m.video_url}" target="_blank" rel="noopener" class="btn btn-sm btn-primary">🎬 ミッション動画を開く</a></div>`
        : "";
      const videoHtml = m.has_video
        ? `<video controls playsinline preload="metadata" src="/api/missions/${m.id}/video" style="width:100%;max-height:240px;border-radius:8px;margin-top:0.5rem;background:#000;display:block;"></video>`
        : "";
      return `
        <div class="card" style="${isAct ? "border-color:#f59e0b;" : ""}">
          <div class="card-title"><span>${m.title}</span>${stBadge}</div>
          <div style="font-size:0.78rem;color:var(--text-muted);margin-bottom:0.4rem;">🕒 ${m.trigger_time} 〜 ${m.end_time} | 🎁 ${m.reward_text || "特別報酬"}</div>
          <div style="font-size:0.86rem;">${m.description}</div>
          ${videoUrlHtml}
          ${videoHtml}
          ${winner}
        </div>
      `;
    })
    .join("");
}

function renderMyClaims() {
  const box = document.getElementById("claimsList");
  if (!viewerTeam) {
    box.innerHTML = `<div class="card">チームログインすると自チームの申請履歴が確認できます。</div>`;
    return;
  }
  const list = gameState?.my_claims || [];
  if (list.length === 0) {
    box.innerHTML = `<div class="card">まだクリア申請はありません。</div>`;
    return;
  }
  const stMap = {
    pending: ["審査待ち", "badge-waiting"],
    approved: ["承認・獲得！", "badge-running"],
    rejected: ["却下", "badge-finished"],
  };
  box.innerHTML = list
    .map((c) => {
      const [lbl, cls] = stMap[c.status] || [c.status, ""];
      return `
        <div class="card">
          <div class="card-title">
            <span>${c.prefecture} ${c.municipality_name}</span>
            <span class="badge ${cls}">${lbl}</span>
          </div>
          <div style="font-size:0.76rem;color:var(--text-muted);">${c.created_at} / 申請者: ${c.player_name}</div>
          ${c.comment ? `<div style="font-size:0.84rem;margin-top:0.35rem;">${c.comment}</div>` : ""}
          ${c.admin_note ? `<div style="font-size:0.8rem;color:#fde68a;margin-top:0.3rem;">管理人メモ: ${c.admin_note}</div>` : ""}
        </div>
      `;
    })
    .join("");
}

function applyFilters() {
  if (!gameState) return;
  const kw = document.getElementById("searchInput").value.trim().toLowerCase();
  const pref = document.getElementById("prefFilter").value;
  const diff = document.getElementById("diffFilter").value;

  const filtered = gameState.municipalities.filter((m) => {
    if (pref && m.prefecture !== pref) return false;
    if (diff && String(m.difficulty) !== diff) return false;
    if (kw && !m.name.toLowerCase().includes(kw) && !m.prefecture.toLowerCase().includes(kw)) return false;
    return true;
  });

  const box = document.getElementById("muniList");
  box.innerHTML =
    `<div style="font-size:0.78rem;color:var(--text-muted);margin-bottom:0.5rem;">${filtered.length} 件表示（クリックで地図移動）</div>` +
    filtered
      .slice(0, 120)
      .map((m) => {
        const dot =
          m.owner_team === "A"
            ? `<span style="color:${gameState.settings.team_a_color}">●</span>`
            : m.owner_team === "B"
            ? `<span style="color:${gameState.settings.team_b_color}">●</span>`
            : `<span style="color:#64748b">○</span>`;
        return `
          <div class="card" style="padding:0.55rem 0.75rem;cursor:pointer;" onclick="selectMunicipality('${m.code}', true)">
            <div style="display:flex;justify-content:space-between;align-items:center;">
              <strong>${dot} ${m.name}</strong>
              <span class="stars" style="font-size:0.76rem;">${starsText(m.difficulty)}</span>
            </div>
            <div style="font-size:0.76rem;color:var(--text-muted);">
              ${m.prefecture} | ${m.area_km2} km² | 約${m.transit_minutes}分
            </div>
          </div>
        `;
      })
      .join("");
}

function switchTab(name) {
  for (const t of ["detail", "missions", "claims", "list"]) {
    document.getElementById(`tab-${t}`).classList.toggle("active", t === name);
    document.getElementById(`pane-${t}`).classList.toggle("hidden", t !== name);
  }
}

function openLoginModal() {
  document.getElementById("loginModal").classList.remove("hidden");
  if (viewerTeam) document.getElementById("loginTeam").value = viewerTeam;
  if (playerName) document.getElementById("loginName").value = playerName;
}

function closeLoginModal() {
  document.getElementById("loginModal").classList.add("hidden");
}

async function handleLogin(e) {
  e.preventDefault();
  const role = document.getElementById("loginTeam").value;
  const name = document.getElementById("loginName").value.trim();
  const pin = document.getElementById("loginPin").value.trim();

  const res = await fetch("/api/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ role, pin, player_name: name }),
  });
  const data = await res.json();
  if (!res.ok) {
    showToast(data.detail || "ログイン失敗");
    return;
  }
  viewerTeam = role;
  playerName = data.player_name;
  localStorage.setItem("jintori_team", viewerTeam);
  localStorage.setItem("jintori_name", playerName);
  closeLoginModal();
  showToast(`ようこそ、${playerName}さん！`);
  await fetchState();
}

function focusStart() {
  map.setView(TAMA_PLAZA, 12);
}

function locateMe() {
  if (!navigator.geolocation) {
    showToast("このブラウザは位置情報に対応していません");
    return;
  }
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      const ll = [pos.coords.latitude, pos.coords.longitude];
      if (userMarker) userMarker.remove();
      userMarker = L.circleMarker(ll, {
        radius: 8,
        color: "#fff",
        fillColor: "#22c55e",
        fillOpacity: 1,
        weight: 2,
      })
        .addTo(map)
        .bindPopup("あなたの現在地")
        .openPopup();
      map.setView(ll, 12);
    },
    () => showToast("位置情報の取得が許可されませんでした")
  );
}

function connectSSE() {
  const es = new EventSource("/api/events");
  es.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.type === "mission_activated") {
        showToast(`⚡ 新ミッション発動: ${msg.payload.title}`);
        fetchState();
      } else if (msg.type === "reveal_changed") {
        showToast(`👁️ ${msg.payload.message}`);
        fetchState();
      } else if (msg.type === "game_finished" || msg.type === "final_results_published") {
        showToast(`${msg.payload.message}`);
        fetchState();
      } else if (msg.type === "state_updated") {
        fetchState();
      }
    } catch {}
  };
  es.onerror = () => {
    es.close();
    setTimeout(connectSSE, 4000);
  };
}

// 初期化
window.addEventListener("DOMContentLoaded", async () => {
  initMap();
  await fetchState();
  await loadGeoJSON();
  loadRailwaysAndStations();
  connectSSE();
  if (!viewerTeam) {
    openLoginModal();
  }
  // 1分ごとに時計・公開ウィンドウ状態を再同期
  setInterval(fetchState, 60000);
});
