// 管理人ダッシュボードフロントエンドロジック

let adminToken = sessionStorage.getItem("jintori_admin_token") || "";
let stateData = null;
let dashData = null;

function showToast(msg) {
  const box = document.getElementById("toastContainer");
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 4500);
}

function adminHeaders(extra = {}) {
  return { "X-Admin-Token": adminToken, ...extra };
}

async function handleAdminLogin(e) {
  e.preventDefault();
  const pin = document.getElementById("adminPinInput").value.trim();
  const res = await fetch("/api/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ role: "admin", pin }),
  });
  const data = await res.json();
  if (!res.ok) {
    showToast(data.detail || "パスワードが違います");
    return;
  }
  adminToken = data.token;
  sessionStorage.setItem("jintori_admin_token", adminToken);
  document.getElementById("adminLoginModal").classList.add("hidden");
  await refreshAll();
}

function openPhotoModal(src) {
  document.getElementById("photoModalImg").src = src;
  document.getElementById("photoPreviewModal").classList.remove("hidden");
}

function closePhotoModal() {
  document.getElementById("photoPreviewModal").classList.add("hidden");
  document.getElementById("photoModalImg").src = "";
}

function logoutAdmin() {
  sessionStorage.removeItem("jintori_admin_token");
  adminToken = "";
  document.getElementById("adminLoginModal").classList.remove("hidden");
}

async function refreshAll() {
  if (!adminToken) {
    document.getElementById("adminLoginModal").classList.remove("hidden");
    return;
  }
  try {
    const [stRes, dRes] = await Promise.all([
      fetch("/api/state?viewer_team=admin", { headers: adminHeaders() }),
      fetch("/api/admin/dashboard", { headers: adminHeaders() }),
    ]);
    if (dRes.status === 401) {
      logoutAdmin();
      return;
    }
    stateData = await stRes.json();
    dashData = await dRes.json();
    renderAll();
  } catch (err) {
    showToast("データ取得エラー: " + err.message);
  }
}

function renderAll() {
  const s = stateData.settings;
  const sc = stateData.scores;
  const rev = stateData.reveal;

  // Header
  const stEl = document.getElementById("adminGameStatus");
  const stLabels = { waiting: "待機中", running: "開催中", paused: "一時停止", finished: "終了" };
  stEl.textContent = stLabels[s.game_status] || s.game_status;
  stEl.className = `badge badge-${s.game_status}`;

  const revEl = document.getElementById("adminRevealBadge");
  revEl.textContent = rev.is_revealed ? `👁️ 公開中: ${rev.reason}` : `🔒 非公開: ${rev.reason}`;
  revEl.className = `badge ${rev.is_revealed ? "badge-reveal-on" : "badge-reveal-off"}`;

  // Scores
  document.getElementById("adminTeamACard").style.borderLeftColor = sc.A.color;
  document.getElementById("aName").textContent = sc.A.name;
  document.getElementById("aCount").textContent = `${sc.A.count} 自治体`;
  document.getElementById("aTotal").textContent = `${sc.A.total_area_km2.toLocaleString()} km²`;
  document.getElementById("aBreakdown").textContent = `陣地 ${sc.A.territory_area_km2} + ボーナス ${sc.A.bonus_area_km2}`;

  document.getElementById("adminTeamBCard").style.borderLeftColor = sc.B.color;
  document.getElementById("bName").textContent = sc.B.name;
  document.getElementById("bCount").textContent = `${sc.B.count} 自治体`;
  document.getElementById("bTotal").textContent = `${sc.B.total_area_km2.toLocaleString()} km²`;
  document.getElementById("bBreakdown").textContent = `陣地 ${sc.B.territory_area_km2} + ボーナス ${sc.B.bonus_area_km2}`;

  const pending = dashData.claims.filter((c) => c.status === "pending").length;
  document.getElementById("pendingCount").textContent = `${pending} 件`;
  document.getElementById("apiMeasuredInfo").textContent =
    `Google Maps実測: ${stateData.stats.api_measured_count} / ${stateData.stats.total_municipalities} 自治体`;

  renderClaims();
  renderTerritoriesTable();
  renderMissions();
  renderSettingsForm();
  renderRevealSchedules();
  renderLogs();
}

function renderClaims() {
  const box = document.getElementById("adminClaimsList");
  const claims = dashData.claims;
  if (claims.length === 0) {
    box.innerHTML = `<div class="card">まだクリア申請はありません。</div>`;
    return;
  }
  box.innerHTML = claims
    .map((c) => {
      const teamLabel = c.team === "A" ? stateData.settings.team_a_name : stateData.settings.team_b_name;
      const isPending = c.status === "pending";
      const badge =
        c.status === "pending"
          ? `<span class="badge badge-waiting">審査待ち</span>`
          : c.status === "approved"
          ? `<span class="badge badge-running">承認済</span>`
          : `<span class="badge badge-finished">却下</span>`;
      const photos = Array.isArray(c.photos) && c.photos.length > 0 ? c.photos : (c.photo_url ? [c.photo_url] : []);
      const photoHtml = photos.length > 0
        ? `
          <div style="margin-top:0.45rem;">
            <div style="font-size:0.74rem;color:var(--text-muted);margin-bottom:0.25rem;">📷 証拠写真 (${photos.length}枚・クリックで拡大)</div>
            <div class="claim-photo-grid">
              ${photos.map((src, idx) => `
                <div class="claim-photo-thumb" style="cursor:pointer;" onclick='openPhotoModal(${JSON.stringify(src)})'>
                  <img src="${src}" alt="証拠写真${idx + 1}" />
                </div>
              `).join("")}
            </div>
          </div>
        `
        : "";
      const actionsHtml = isPending
        ? `
          <div style="display:flex; gap:0.45rem; align-items:center; margin-top:0.65rem; flex-wrap:wrap;">
            <input id="note-${c.id}" class="input" style="max-width:260px;" placeholder="メモ・却下理由（任意）" />
            <button class="btn btn-success btn-sm" onclick="reviewClaim(${c.id}, 'approve')">✅ 承認して陣地付与</button>
            <button class="btn btn-danger btn-sm" onclick="reviewClaim(${c.id}, 'reject')">❌ 却下</button>
          </div>
        `
        : `<div style="font-size:0.78rem;color:var(--text-muted);margin-top:0.3rem;">処理時刻: ${c.reviewed_at || "-"} ${c.admin_note ? "/ メモ: " + c.admin_note : ""}</div>`;
      return `
        <div class="card" style="${isPending ? "border-color:#f59e0b;" : ""}">
          <div class="card-title">
            <span>[${teamLabel}] ${c.prefecture} ${c.municipality_name} (${c.area_km2} km²)</span>
            ${badge}
          </div>
          <div style="font-size:0.78rem;color:var(--text-muted);">
            申請者: ${c.player_name} | ${c.created_at} | 現在の所有: ${c.current_owner || "未獲得"}
          </div>
          ${c.comment ? `<div style="margin-top:0.4rem;font-size:0.88rem;">💬 ${c.comment}</div>` : ""}
          ${photoHtml}
          ${actionsHtml}
        </div>
      `;
    })
    .join("");
}

async function reviewClaim(id, action) {
  const noteEl = document.getElementById(`note-${id}`);
  const admin_note = noteEl ? noteEl.value.trim() : "";
  const res = await fetch(`/api/admin/claims/${id}/review`, {
    method: "POST",
    headers: adminHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ action, admin_note }),
  });
  const data = await res.json();
  if (!res.ok) {
    showToast("エラー: " + (data.detail || "処理失敗"));
    return;
  }
  showToast(action === "approve" ? "✅ 承認しました！" : "❌ 却下しました");
  await refreshAll();
}

function renderTerritoriesTable() {
  if (!stateData) return;
  const kw = document.getElementById("tSearch").value.trim().toLowerCase();
  const pref = document.getElementById("tPref").value;
  const owner = document.getElementById("tOwner").value;

  const list = stateData.municipalities.filter((m) => {
    if (pref && m.prefecture !== pref) return false;
    if (owner === "NONE" && m.owner_team !== "") return false;
    if ((owner === "A" || owner === "B") && m.owner_team !== owner) return false;
    if (kw && !m.name.toLowerCase().includes(kw) && !m.prefecture.toLowerCase().includes(kw)) return false;
    return true;
  });

  const tbody = document.getElementById("territoriesTbody");
  tbody.innerHTML = list
    .slice(0, 150)
    .map((m) => {
      const stars = "★".repeat(m.difficulty);
      return `
        <tr>
          <td><strong>${m.name}</strong><br><span style="font-size:0.74rem;color:var(--text-muted);">${m.prefecture} (${m.code})</span></td>
          <td>${m.area_km2} km²</td>
          <td>${m.transit_minutes}分<br><span style="font-size:0.7rem;color:var(--text-muted);">${m.transit_source === "google_maps_api" ? "実測" : "推定"}</span></td>
          <td class="stars">${stars}</td>
          <td>
            <div style="display:flex; gap:0.25rem;">
              <button class="btn btn-sm ${m.owner_team === "" ? "btn-primary" : ""}" onclick="setOwner('${m.code}', '')">未</button>
              <button class="btn btn-sm" style="${m.owner_team === "A" ? `background:${stateData.settings.team_a_color};border-color:${stateData.settings.team_a_color};color:#fff;` : ""}" onclick="setOwner('${m.code}', 'A')">A</button>
              <button class="btn btn-sm" style="${m.owner_team === "B" ? `background:${stateData.settings.team_b_color};border-color:${stateData.settings.team_b_color};color:#fff;` : ""}" onclick="setOwner('${m.code}', 'B')">B</button>
            </div>
          </td>
          <td>
            <button class="btn btn-sm" onclick="openQuestModal('${m.code}')">✏️ 編集</button>
          </td>
        </tr>
      `;
    })
    .join("");
}

async function setOwner(code, team) {
  const res = await fetch(`/api/admin/municipalities/${code}`, {
    method: "PATCH",
    headers: adminHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ owner_team: team }),
  });
  if (res.ok) {
    showToast("所有チームを更新しました");
    await refreshAll();
  }
}

function openQuestModal(code) {
  const m = stateData.municipalities.find((x) => x.code === code);
  if (!m) return;
  document.getElementById("qmHeader").textContent = `${m.prefecture} ${m.name} のクエスト編集`;
  document.getElementById("qmCode").value = m.code;
  document.getElementById("qmDiff").value = String(m.difficulty);
  document.getElementById("qmTime").value = m.transit_minutes;
  document.getElementById("qmTitle").value = m.quest_title;
  document.getElementById("qmDesc").value = m.quest_description;
  document.getElementById("questModal").classList.remove("hidden");
}

function closeQuestModal() {
  document.getElementById("questModal").classList.add("hidden");
}

async function saveQuestModal(e) {
  e.preventDefault();
  const code = document.getElementById("qmCode").value;
  const payload = {
    difficulty: Number(document.getElementById("qmDiff").value),
    transit_minutes: Number(document.getElementById("qmTime").value),
    quest_title: document.getElementById("qmTitle").value,
    quest_description: document.getElementById("qmDesc").value,
  };
  const res = await fetch(`/api/admin/municipalities/${code}`, {
    method: "PATCH",
    headers: adminHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(payload),
  });
  if (res.ok) {
    closeQuestModal();
    showToast("クエスト情報を保存しました");
    await refreshAll();
  }
}

function renderMissions() {
  const box = document.getElementById("adminMissionsList");
  const list = stateData.missions || [];
  if (list.length === 0) {
    box.innerHTML = `<div class="card">ミッションがありません</div>`;
    return;
  }
  const colorA = stateData.settings.team_a_color || "#ef4444";
  const colorB = stateData.settings.team_b_color || "#3b82f6";
  box.innerHTML = list
    .map((m) => {
      const stBadge =
        m.status === "active"
          ? `<span class="badge badge-running">⚡ 発動中</span>`
          : m.status === "scheduled"
          ? `<span class="badge badge-waiting">🕒 予約済</span>`
          : `<span class="badge badge-paused">終了</span>`;
      const videoUrlBlock = m.video_url
        ? `
          <div style="margin:0.35rem 0;">
            <span class="badge">🔗 動画URL設定済</span>
            <a href="${m.video_url}" target="_blank" rel="noopener" style="font-size:0.78rem;margin-left:0.35rem;word-break:break-all;">${m.video_url}</a>
          </div>
        `
        : "";
      const videoBlock = m.has_video
        ? `
          <div style="margin:0.45rem 0;">
            <span class="badge" style="margin-bottom:0.35rem;">🎬 動画添付済: ${m.video_filename || "video"}</span>
            <video controls playsinline preload="metadata" src="/api/missions/${m.id}/video" style="width:100%;max-height:200px;border-radius:8px;background:#000;display:block;"></video>
          </div>
        `
        : "";
      return `
        <div class="card">
          <div class="card-title"><span>${m.title}</span>${stBadge}</div>
          <div style="font-size:0.78rem;color:var(--text-muted);">🕒 ${m.trigger_time}〜${m.end_time} | 報酬: +${m.reward_area_km2} km²</div>
          <div style="font-size:0.84rem;margin:0.4rem 0;">${m.description}</div>
          ${videoUrlBlock}
          ${videoBlock}
          <div style="display:flex; gap:0.35rem; flex-wrap:wrap; margin-top:0.4rem;">
            ${m.status !== "active" ? `<button class="btn btn-sm btn-warning" onclick="updateMission(${m.id}, {status:'active'})">⚡ 今すぐ発動</button>` : ""}
            ${m.status === "active" ? `<button class="btn btn-sm" onclick="updateMission(${m.id}, {status:'completed'})">完了にする</button>` : ""}
            ${!m.winner_team ? `<button class="btn btn-sm" style="background:${colorA};border-color:${colorA};color:#fff;" onclick="updateMission(${m.id}, {winner_team:'A', status:'completed'})">🏆 A達成(+${m.reward_area_km2})</button>` : ""}
            ${!m.winner_team ? `<button class="btn btn-sm" style="background:${colorB};border-color:${colorB};color:#fff;" onclick="updateMission(${m.id}, {winner_team:'B', status:'completed'})">🏆 B達成(+${m.reward_area_km2})</button>` : ""}
            <button class="btn btn-sm" onclick="editMissionVideoUrl(${m.id}, ${JSON.stringify(m.video_url || "")})">🔗 ${m.video_url ? "URL変更" : "動画URL設定"}</button>
            <label class="btn btn-sm" style="cursor:pointer;">
              🎬 ${m.has_video ? "動画変更" : "動画追加"}
              <input type="file" accept="video/*" style="display:none;" onchange="uploadMissionVideo(${m.id}, this)" />
            </label>
            ${m.has_video ? `<button class="btn btn-sm" onclick="deleteMissionVideo(${m.id})">動画削除</button>` : ""}
            <button class="btn btn-sm" onclick="deleteMission(${m.id})">🗑 削除</button>
          </div>
          ${m.winner_team ? `<div style="margin-top:0.35rem;font-size:0.78rem;color:#86efac;">達成済み: チーム${m.winner_team}</div>` : ""}
        </div>
      `;
    })
    .join("");
}

async function editMissionVideoUrl(id, currentUrl) {
  const next = prompt("動画URL（YouTube限定公開など・空欄で削除）を入力してください:", currentUrl || "");
  if (next === null) return;
  const res = await fetch(`/api/admin/missions/${id}`, {
    method: "PATCH",
    headers: adminHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ video_url: next.trim() }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    showToast("更新エラー: " + (data.detail || "失敗"));
    return;
  }
  showToast(next.trim() ? "🔗 動画URLを更新しました" : "動画URLを削除しました");
  await refreshAll();
}

async function createMission(e) {
  e.preventDefault();
  const btn = document.getElementById("mSubmitBtn");
  btn.disabled = true;
  btn.textContent = "登録中...";
  try {
    const fd = new FormData();
    fd.append("title", document.getElementById("mTitle").value.trim());
    fd.append("description", document.getElementById("mDesc").value.trim());
    fd.append("trigger_time", document.getElementById("mTrigger").value);
    fd.append("end_time", document.getElementById("mEnd").value);
    fd.append("reward_area_km2", document.getElementById("mRewardArea").value || "0");
    fd.append("status", document.getElementById("mStatus").value);
    fd.append("video_url", document.getElementById("mVideoUrl").value.trim());
    const videoInput = document.getElementById("mVideo");
    if (videoInput.files[0]) {
      fd.append("video", videoInput.files[0]);
    }
    const res = await fetch("/api/admin/missions/form", {
      method: "POST",
      headers: adminHeaders(),
      body: fd,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      showToast("エラー: " + (data.detail || "ミッション登録失敗"));
      return;
    }
    document.getElementById("mTitle").value = "";
    document.getElementById("mDesc").value = "";
    document.getElementById("mVideoUrl").value = "";
    videoInput.value = "";
    showToast(data.video_url || data.has_video ? "🎬 動画付きでミッションを登録しました！" : "ミッションを登録しました！");
    await refreshAll();
  } finally {
    btn.disabled = false;
    btn.textContent = "⚡ ミッションを登録";
  }
}

async function uploadMissionVideo(id, inputEl) {
  const file = inputEl.files[0];
  if (!file) return;
  showToast("動画をアップロード中...");
  const fd = new FormData();
  fd.append("video", file);
  const res = await fetch(`/api/admin/missions/${id}/video`, {
    method: "POST",
    headers: adminHeaders(),
    body: fd,
  });
  const data = await res.json().catch(() => ({}));
  inputEl.value = "";
  if (!res.ok) {
    showToast("動画アップロードエラー: " + (data.detail || "失敗"));
    return;
  }
  showToast(`🎬 動画「${data.video_filename}」を添付しました`);
  await refreshAll();
}

async function deleteMissionVideo(id) {
  if (!confirm("このミッションの添付動画を削除しますか？")) return;
  const res = await fetch(`/api/admin/missions/${id}/video`, {
    method: "DELETE",
    headers: adminHeaders(),
  });
  if (res.ok) {
    showToast("添付動画を削除しました");
    await refreshAll();
  }
}

async function updateMission(id, body) {
  const res = await fetch(`/api/admin/missions/${id}`, {
    method: "PATCH",
    headers: adminHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(body),
  });
  if (res.ok) {
    showToast("ミッションを更新しました");
    await refreshAll();
  }
}

async function deleteMission(id) {
  if (!confirm("このミッションを削除しますか？")) return;
  const res = await fetch(`/api/admin/missions/${id}`, {
    method: "DELETE",
    headers: adminHeaders(),
  });
  if (res.ok) {
    showToast("削除しました");
    await refreshAll();
  }
}

function renderRevealSchedules() {
  const box = document.getElementById("revealSchedulesList");
  box.innerHTML = dashData.schedules
    .map(
      (s) => `
      <div style="display:flex;justify-content:space-between;align-items:center;padding:0.45rem 0;border-bottom:1px solid var(--border);font-size:0.84rem;">
        <span><strong>${s.reveal_time}</strong>（${s.duration_minutes}分間） ${s.label || ""}</span>
        <button class="btn btn-sm btn-danger" onclick="deleteRevealSchedule(${s.id})">削除</button>
      </div>
    `
    )
    .join("");
}

async function addRevealSchedule(e) {
  e.preventDefault();
  const payload = {
    reveal_time: document.getElementById("rTime").value,
    duration_minutes: Number(document.getElementById("rDur").value || 15),
    label: document.getElementById("rLabel").value.trim(),
  };
  const res = await fetch("/api/admin/reveal-schedules", {
    method: "POST",
    headers: adminHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(payload),
  });
  if (res.ok) {
    document.getElementById("rLabel").value = "";
    showToast("公開スケジュールを追加しました");
    await refreshAll();
  }
}

async function deleteRevealSchedule(id) {
  await fetch(`/api/admin/reveal-schedules/${id}`, { method: "DELETE", headers: adminHeaders() });
  await refreshAll();
}

function syncColorInput(team, source) {
  const txtEl = document.getElementById(team === "A" ? "sTeamAColor" : "sTeamBColor");
  const pickEl = document.getElementById(team === "A" ? "sTeamAColorPicker" : "sTeamBColorPicker");
  if (source === "picker") {
    txtEl.value = pickEl.value.toLowerCase();
  } else {
    let val = txtEl.value.trim();
    if (/^[0-9a-fA-F]{6}$/.test(val)) {
      val = "#" + val;
    }
    if (/^#[0-9a-fA-F]{6}$/.test(val)) {
      pickEl.value = val.toLowerCase();
    }
  }
}

function renderSettingsForm() {
  const s = stateData.settings;
  document.getElementById("sStartTime").value = s.start_time || "09:00";
  document.getElementById("sEndTime").value = s.end_time || "21:00";
  document.getElementById("sTeamAName").value = s.team_a_name || "";
  document.getElementById("sTeamBName").value = s.team_b_name || "";
  const colorA = /^#[0-9a-fA-F]{6}$/.test(s.team_a_color || "") ? s.team_a_color.toLowerCase() : "#ef4444";
  const colorB = /^#[0-9a-fA-F]{6}$/.test(s.team_b_color || "") ? s.team_b_color.toLowerCase() : "#3b82f6";
  document.getElementById("sTeamAColor").value = colorA;
  document.getElementById("sTeamAColorPicker").value = colorA;
  document.getElementById("sTeamBColor").value = colorB;
  document.getElementById("sTeamBColorPicker").value = colorB;
  document.getElementById("sTeamAPin").value = s.team_a_pin || "";
  document.getElementById("sTeamBPin").value = s.team_b_pin || "";
  document.getElementById("sTeamABonus").value = s.team_a_bonus_area || "0";
  document.getElementById("sTeamBBonus").value = s.team_b_bonus_area || "0";
  document.getElementById("sAllowSteal").value = s.allow_steal || "0";
  document.getElementById("sAnnouncement").value = s.announcement || "";
  document.getElementById("sDiscordAdminUrl").value = s.discord_admin_webhook_url || "";
  document.getElementById("sDiscordPlayerUrl").value = s.discord_player_webhook_url || "";
  document.getElementById("sAppBaseUrl").value = s.app_base_url || window.location.origin;
}

async function saveDiscordSettings(e) {
  e.preventDefault();
  const payload = {
    discord_admin_webhook_url: document.getElementById("sDiscordAdminUrl").value.trim(),
    discord_player_webhook_url: document.getElementById("sDiscordPlayerUrl").value.trim(),
    app_base_url: document.getElementById("sAppBaseUrl").value.trim(),
  };
  const res = await fetch("/api/admin/settings", {
    method: "POST",
    headers: adminHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(payload),
  });
  if (res.ok) {
    showToast("Discord Webhook設定を保存しました！");
    await refreshAll();
  }
}

async function changeAdminPassword(e) {
  e.preventDefault();
  const current_password = document.getElementById("pwCurrent").value;
  const new_password = document.getElementById("pwNew").value.trim();
  const confirm_password = document.getElementById("pwConfirm").value.trim();

  if (new_password.length < 4) {
    showToast("新しいパスワードは4文字以上にしてください");
    return;
  }
  if (new_password !== confirm_password) {
    showToast("新しいパスワード（確認）が一致しません");
    return;
  }

  const res = await fetch("/api/admin/change-password", {
    method: "POST",
    headers: adminHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ current_password, new_password, confirm_password }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    showToast("変更エラー: " + (data.detail || "失敗"));
    return;
  }
  adminToken = data.token;
  sessionStorage.setItem("jintori_admin_token", adminToken);
  document.getElementById("pwCurrent").value = "";
  document.getElementById("pwNew").value = "";
  document.getElementById("pwConfirm").value = "";
  showToast("🔑 管理人パスワードを変更しました！");
  await refreshAll();
}

async function testDiscord(target) {
  const res = await fetch("/api/admin/discord/test", {
    method: "POST",
    headers: adminHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ target }),
  });
  const data = await res.json();
  if (!res.ok) {
    showToast("テスト送信エラー: " + (data.detail || "失敗"));
    return;
  }
  showToast(`✅ Discord (${target === "admin" ? "管理人ch" : "プレイヤーch"}) へテスト送信しました！`);
}

async function saveSettings(e) {
  e.preventDefault();
  const payload = {
    start_time: document.getElementById("sStartTime").value,
    end_time: document.getElementById("sEndTime").value,
    team_a_name: document.getElementById("sTeamAName").value,
    team_b_name: document.getElementById("sTeamBName").value,
    team_a_color: document.getElementById("sTeamAColor").value.trim(),
    team_b_color: document.getElementById("sTeamBColor").value.trim(),
    team_a_pin: document.getElementById("sTeamAPin").value.trim(),
    team_b_pin: document.getElementById("sTeamBPin").value.trim(),
    team_a_bonus_area: document.getElementById("sTeamABonus").value,
    team_b_bonus_area: document.getElementById("sTeamBBonus").value,
    allow_steal: document.getElementById("sAllowSteal").value,
    announcement: document.getElementById("sAnnouncement").value,
    discord_admin_webhook_url: document.getElementById("sDiscordAdminUrl").value.trim(),
    discord_player_webhook_url: document.getElementById("sDiscordPlayerUrl").value.trim(),
    app_base_url: document.getElementById("sAppBaseUrl").value.trim(),
  };
  const res = await fetch("/api/admin/settings", {
    method: "POST",
    headers: adminHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(payload),
  });
  if (res.ok) {
    showToast("設定を保存しました");
    await refreshAll();
  } else {
    const err = await res.json().catch(() => ({}));
    showToast("保存エラー: " + (err.detail || res.status));
  }
}

async function setGameStatus(status) {
  await fetch("/api/admin/settings", {
    method: "POST",
    headers: adminHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ game_status: status }),
  });
  showToast(`ゲーム状態を「${status}」に変更しました`);
  await refreshAll();
}

async function setRevealOverride(mode) {
  await fetch("/api/admin/settings", {
    method: "POST",
    headers: adminHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ manual_reveal_override: mode }),
  });
  showToast("相手チーム公開モードを変更しました");
  await refreshAll();
}

async function publishFinalResults() {
  if (!confirm("最終スコアと全陣地をプレイヤー画面へ公開し、Discordのプレイヤーチャンネルへ最終結果を送信します。よろしいですか？")) {
    return;
  }
  const res = await fetch("/api/admin/publish-final-results", {
    method: "POST",
    headers: adminHeaders(),
  });
  if (res.ok) {
    showToast("🏆 最終結果を公開＆Discord送信しました！");
    await refreshAll();
  } else {
    showToast("最終結果の公開に失敗しました");
  }
}

async function resetGame() {
  if (!confirm("本当に全チームの獲得陣地・申請履歴・ボーナス面積をリセットしますか？")) return;
  await fetch("/api/admin/reset-game", { method: "POST", headers: adminHeaders() });
  showToast("ゲームデータを初期化しました");
  await refreshAll();
}

function renderLogs() {
  const box = document.getElementById("adminLogsList");
  box.innerHTML = dashData.logs
    .map(
      (l) => `
      <div style="padding:0.4rem 0;border-bottom:1px solid var(--border);font-size:0.82rem;">
        <span style="color:var(--text-muted);">${l.created_at}</span>
        <span class="badge" style="margin:0 0.35rem;">${l.event_type}</span>
        <span>${l.message}</span>
      </div>
    `
    )
    .join("");
}

function switchAdminTab(name) {
  for (const t of ["claims", "territories", "missions", "settings", "logs"]) {
    document.getElementById(`atab-${t}`).classList.toggle("active", t === name);
    document.getElementById(`apane-${t}`).classList.toggle("hidden", t !== name);
  }
}

function connectAdminSSE() {
  const es = new EventSource("/api/events");
  es.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.type === "new_claim") {
        showToast(`📥 新着クリア申請: チーム${msg.payload.team} → ${msg.payload.municipality_name}`);
        refreshAll();
      } else if (msg.type === "state_updated" || msg.type === "mission_activated" || msg.type === "reveal_changed") {
        refreshAll();
      }
    } catch {}
  };
  es.onerror = () => {
    es.close();
    setTimeout(connectAdminSSE, 4000);
  };
}

window.addEventListener("DOMContentLoaded", () => {
  if (!adminToken) {
    document.getElementById("adminLoginModal").classList.remove("hidden");
  } else {
    refreshAll();
  }
  connectAdminSSE();
});
