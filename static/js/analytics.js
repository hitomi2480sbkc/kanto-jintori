// 所要時間 × 面積 インタラクティブグラフ描画ロジック

let allItems = [];
let scatterChart = null;

const PREF_COLORS = {
  神奈川県: "#3b82f6",
  東京都: "#ef4444",
  埼玉県: "#22c55e",
  千葉県: "#f97316",
  茨城県: "#a855f7",
  栃木県: "#06b6d4",
  群馬県: "#eab308",
};
const PREF_ORDER = ["神奈川県", "東京都", "埼玉県", "千葉県", "茨城県", "栃木県", "群馬県"];

async function loadAnalytics() {
  const res = await fetch("/api/analytics/data");
  const data = await res.json();
  allItems = data.items.map((x) => ({
    ...x,
    efficiency: x.area_km2 / Math.max(1, x.transit_minutes),
  }));

  const apiCnt = allItems.filter((x) => x.transit_source === "google_maps_api").length;
  const badge = document.getElementById("sourceBadge");
  if (apiCnt === allItems.length) {
    badge.textContent = "✅ Google Maps API 実測値 (全346自治体)";
    badge.className = "badge badge-running";
  } else if (apiCnt > 0) {
    badge.textContent = `Google Maps実測 ${apiCnt}件 / 推定 ${allItems.length - apiCnt}件`;
    badge.className = "badge badge-waiting";
  } else {
    badge.textContent = "初期推定モデル値（APIキー設定で実測値に一括更新可）";
    badge.className = "badge badge-waiting";
  }

  updateScatter();
  renderTable();
}

function updateScatter() {
  const prefFilter = document.getElementById("aPrefFilter").value;
  const scaleType = document.getElementById("aScaleSelect").value;
  const kw = document.getElementById("aSearch").value.trim().toLowerCase();

  const prefsToShow = prefFilter ? [prefFilter] : PREF_ORDER;
  const datasets = prefsToShow.map((pref) => {
    const pts = allItems
      .filter((x) => x.prefecture === pref)
      .map((x) => {
        const hit = kw && x.name.toLowerCase().includes(kw);
        return {
          x: x.transit_minutes,
          y: x.area_km2,
          r: hit ? 11 : Math.max(4, Math.min(14, 3 + Math.sqrt(x.area_km2) * 0.42)),
          raw: x,
          hit,
        };
      });
    return {
      label: `${pref} (${pts.length})`,
      data: pts,
      backgroundColor: pts.map((p) => (p.hit ? "#facc15" : PREF_COLORS[pref] + "cc")),
      borderColor: pts.map((p) => (p.hit ? "#ffffff" : "#f8fafc")),
      borderWidth: pts.map((p) => (p.hit ? 2.5 : 0.7)),
    };
  });

  if (scatterChart) scatterChart.destroy();
  const ctx = document.getElementById("scatterCanvas").getContext("2d");
  scatterChart = new Chart(ctx, {
    type: "bubble",
    data: { datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: {
          labels: { color: "#e2e8f0", font: { size: 12 } },
        },
        tooltip: {
          backgroundColor: "#0f172a",
          borderColor: "#38bdf8",
          borderWidth: 1,
          titleColor: "#f8fafc",
          bodyColor: "#cbd5e1",
          callbacks: {
            title: (items) => {
              const r = items[0].raw.raw;
              return `${r.prefecture} ${r.name}`;
            },
            label: (ctx) => {
              const r = ctx.raw.raw;
              return [
                `所要時間: 約 ${r.transit_minutes} 分 (${r.transit_source === "google_maps_api" ? "実測" : "推定"})`,
                `面積: ${r.area_km2} km²`,
                `面積効率: ${r.efficiency.toFixed(2)} km²/分`,
                `推奨難易度: ${"★".repeat(r.difficulty)} (Lv.${r.difficulty})`,
                `経路: ${r.transit_summary}`,
              ];
            },
          },
        },
      },
      scales: {
        x: {
          title: {
            display: true,
            text: "たまプラーザ駅（土曜8:30発）からの公共交通機関 所要時間（分）",
            color: "#cbd5e1",
          },
          ticks: { color: "#94a3b8" },
          grid: { color: "#1e293b" },
          min: 0,
        },
        y: {
          type: scaleType,
          title: {
            display: true,
            text: scaleType === "logarithmic" ? "市区町村の面積 (km²・対数スケール)" : "市区町村の面積 (km²)",
            color: "#cbd5e1",
          },
          ticks: {
            color: "#94a3b8",
            callback: (val) => `${val} km²`,
          },
          grid: { color: "#1e293b" },
        },
      },
    },
  });
}

function renderTable() {
  const mode = document.getElementById("sortSelect").value;
  const sorted = [...allItems].sort((a, b) => {
    if (mode === "efficiency_desc") return b.efficiency - a.efficiency;
    if (mode === "time_asc") return a.transit_minutes - b.transit_minutes;
    if (mode === "time_desc") return b.transit_minutes - a.transit_minutes;
    if (mode === "area_desc") return b.area_km2 - a.area_km2;
    if (mode === "area_asc") return a.area_km2 - b.area_km2;
    return 0;
  });

  document.getElementById("analyticsTbody").innerHTML = sorted
    .map(
      (r) => `
      <tr>
        <td>${r.prefecture}</td>
        <td><strong>${r.name}</strong></td>
        <td>${r.transit_minutes} 分</td>
        <td>${r.area_km2} km²</td>
        <td><strong>${r.efficiency.toFixed(2)}</strong></td>
        <td class="stars">${"★".repeat(r.difficulty)}</td>
        <td>${r.transit_source === "google_maps_api" ? "実測" : "推定"}</td>
        <td style="font-size:0.78rem;color:var(--text-muted);">${r.transit_summary}</td>
      </tr>
    `
    )
    .join("");
}

window.addEventListener("DOMContentLoaded", loadAnalytics);
