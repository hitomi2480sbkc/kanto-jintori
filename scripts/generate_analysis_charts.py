"""
たまプラーザ駅（土曜朝8:30出発）からの公共交通機関所要時間と
関東1都6県・全346市区町村の面積を分かりやすく可視化するグラフ生成スクリプト。
"""

import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as ticker
import numpy as np
import pandas as pd

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
CHART_DIR = BASE_DIR / "static" / "charts"
CHART_DIR.mkdir(parents=True, exist_ok=True)
MASTER_CSV = DATA_DIR / "municipalities_master.csv"

# 日本語フォント設定（Windows環境向け）
plt.rcParams["font.family"] = ["Yu Gothic", "Meiryo", "MS Gothic", "sans-serif"]
plt.rcParams["axes.unicode_minus"] = False

PREF_COLORS = {
    "神奈川県": "#2563eb",  # Blue
    "東京都": "#dc2626",    # Red
    "埼玉県": "#16a34a",    # Green
    "千葉県": "#ea580c",    # Orange
    "茨城県": "#9333ea",    # Purple
    "栃木県": "#0891b2",    # Cyan
    "群馬県": "#ca8a04",    # Amber
}

PREF_ORDER = ["神奈川県", "東京都", "埼玉県", "千葉県", "茨城県", "栃木県", "群馬県"]


def load_data() -> pd.DataFrame:
    db_path = DATA_DIR / "game.db"
    if db_path.exists():
        import sqlite3
        conn = sqlite3.connect(db_path)
        df = pd.read_sql_query("SELECT * FROM municipalities", conn)
        conn.close()
    else:
        df = pd.read_csv(MASTER_CSV, encoding="utf-8-sig")
    df["area_km2"] = df["area_km2"].astype(float)
    df["transit_minutes"] = df["transit_minutes"].astype(float)
    df["difficulty"] = df["difficulty"].astype(int)
    # 1分あたりの獲得可能面積（コスパ指標）
    df["efficiency"] = df["area_km2"] / df["transit_minutes"].clip(lower=1)
    return df


def make_scatter_chart(df: pd.DataFrame, source_label: str):
    fig, ax = plt.subplots(figsize=(14, 8.5), dpi=150)
    fig.patch.set_facecolor("#0f172a")
    ax.set_facecolor("#1e293b")

    # 難易度設計用の戦略ゾーン背景
    ax.axvspan(0, 60, color="#22c55e", alpha=0.06)
    ax.axvspan(60, 120, color="#eab308", alpha=0.05)
    ax.axvspan(120, 200, color="#f97316", alpha=0.05)
    ax.axvspan(200, max(df["transit_minutes"].max() + 20, 320), color="#ef4444", alpha=0.05)

    # 基準線
    for x_line, lbl in [(60, "1時間圏"), (120, "2時間圏"), (180, "3時間圏"), (240, "4時間圏")]:
        ax.axvline(x_line, color="#64748b", linestyle="--", linewidth=0.9, alpha=0.6)
        ax.text(
            x_line + 2,
            df["area_km2"].max() * 1.15,
            lbl,
            color="#94a3b8",
            fontsize=9,
            va="top",
        )

    for y_line in [10, 50, 100, 300, 1000]:
        ax.axhline(y_line, color="#475569", linestyle=":", linewidth=0.7, alpha=0.5)

    # 都県別にプロット
    for pref in PREF_ORDER:
        sub = df[df["prefecture"] == pref]
        sizes = 28 + np.sqrt(sub["area_km2"]) * 7.5
        ax.scatter(
            sub["transit_minutes"],
            sub["area_km2"],
            s=sizes,
            c=PREF_COLORS[pref],
            alpha=0.82,
            edgecolors="#f8fafc",
            linewidths=0.5,
            label=f"{pref} ({len(sub)})",
            zorder=3,
        )

    # 特徴的な市区町村にラベルを付ける
    highlights = [
        "横浜市青葉区", "川崎市宮前区", "世田谷区", "町田市", "八王子市",
        "奥多摩町", "相模原市緑区", "小田原市", "秩父市", "市原市",
        "館山市", "銚子市", "日光市", "那須塩原市", "みなかみ町",
        "前橋市", "水戸市", "常陸太田市", "つくば市", "千代田区", "蕨市",
    ]
    label_df = df[df["name"].isin(highlights)]
    for _, row in label_df.iterrows():
        ax.annotate(
            f"{row['name']}\n({int(row['transit_minutes'])}分 / {row['area_km2']:.0f}km²)",
            xy=(row["transit_minutes"], row["area_km2"]),
            xytext=(7, 5),
            textcoords="offset points",
            fontsize=7.5,
            color="#f1f5f9",
            bbox=dict(boxstyle="round,pad=0.22", fc="#0f172a", ec="#475569", alpha=0.82),
            arrowprops=dict(arrowstyle="-", color="#94a3b8", lw=0.6),
            zorder=5,
        )

    ax.set_yscale("log")
    ax.yaxis.set_major_formatter(ticker.FuncFormatter(lambda y, _: f"{y:g} km²"))
    ax.set_xlim(0, max(df["transit_minutes"].max() + 25, 280))
    ax.set_ylim(2, df["area_km2"].max() * 1.45)

    ax.set_xlabel("たまプラーザ駅（土曜9:00発）からの公共交通機関 所要時間（分）", color="#e2e8f0", fontsize=11, labelpad=10)
    ax.set_ylabel("市区町村の面積（km²・対数スケール）", color="#e2e8f0", fontsize=11, labelpad=10)
    ax.set_title(
        f"関東1都6県 全{len(df)}市区町村：所要時間 × 面積 分布マップ（クエスト難易度設計用）\n[{source_label}]",
        color="#f8fafc",
        fontsize=14,
        fontweight="bold",
        pad=14,
    )

    ax.tick_params(colors="#cbd5e1", labelsize=9.5)
    for spine in ax.spines.values():
        spine.set_color("#334155")

    leg = ax.legend(
        loc="lower right",
        frameon=True,
        facecolor="#0f172a",
        edgecolor="#475569",
        labelcolor="#f1f5f9",
        fontsize=9.5,
        title="都県別（市区町村数）",
        title_fontsize=9.5,
    )
    leg.get_title().set_color("#cbd5e1")

    plt.tight_layout()
    out_path = CHART_DIR / "time_vs_area_scatter.png"
    plt.savefig(out_path, dpi=150)
    plt.close(fig)
    print(f"Saved: {out_path}")


def make_prefecture_summary_chart(df: pd.DataFrame, source_label: str):
    fig, axes = plt.subplots(1, 3, figsize=(15.5, 5.5), dpi=150)
    fig.patch.set_facecolor("#0f172a")

    summary = (
        df.groupby("prefecture")
        .agg(
            count=("code", "count"),
            total_area=("area_km2", "sum"),
            median_time=("transit_minutes", "median"),
            mean_area=("area_km2", "mean"),
        )
        .reindex(PREF_ORDER)
    )
    colors = [PREF_COLORS[p] for p in PREF_ORDER]

    # 1. 都県別の総面積
    ax = axes[0]
    ax.set_facecolor("#1e293b")
    bars = ax.barh(PREF_ORDER[::-1], summary["total_area"].values[::-1], color=colors[::-1], alpha=0.9)
    ax.set_title("都県別 総面積 (km²)", color="#f8fafc", fontsize=11.5, fontweight="bold")
    ax.set_xlabel("総面積 (km²)", color="#cbd5e1", fontsize=9.5)
    for bar in bars:
        w = bar.get_width()
        ax.text(w + 80, bar.get_y() + bar.get_height() / 2, f"{w:,.0f}", va="center", color="#f1f5f9", fontsize=8.5)
    ax.set_xlim(0, summary["total_area"].max() * 1.18)

    # 2. 所要時間の中央値
    ax = axes[1]
    ax.set_facecolor("#1e293b")
    bars = ax.barh(PREF_ORDER[::-1], summary["median_time"].values[::-1], color=colors[::-1], alpha=0.9)
    ax.set_title("所要時間の中央値 (分)", color="#f8fafc", fontsize=11.5, fontweight="bold")
    ax.set_xlabel("たまプラーザ駅から (分)", color="#cbd5e1", fontsize=9.5)
    for bar in bars:
        w = bar.get_width()
        ax.text(w + 3, bar.get_y() + bar.get_height() / 2, f"{w:.0f}分", va="center", color="#f1f5f9", fontsize=8.5)
    ax.set_xlim(0, summary["median_time"].max() * 1.2)

    # 3. 1自治体あたり平均面積
    ax = axes[2]
    ax.set_facecolor("#1e293b")
    bars = ax.barh(PREF_ORDER[::-1], summary["mean_area"].values[::-1], color=colors[::-1], alpha=0.9)
    ax.set_title("1市区町村あたり平均面積 (km²)", color="#f8fafc", fontsize=11.5, fontweight="bold")
    ax.set_xlabel("平均面積 (km²)", color="#cbd5e1", fontsize=9.5)
    for bar in bars:
        w = bar.get_width()
        ax.text(w + 4, bar.get_y() + bar.get_height() / 2, f"{w:.1f}", va="center", color="#f1f5f9", fontsize=8.5)
    ax.set_xlim(0, summary["mean_area"].max() * 1.22)

    for ax in axes:
        ax.tick_params(colors="#cbd5e1", labelsize=9)
        ax.grid(axis="x", color="#334155", linestyle=":", alpha=0.6)
        for spine in ax.spines.values():
            spine.set_color("#334155")

    fig.suptitle(
        f"都県別の戦力比較（面積 vs たまプラーザ駅からのアクセス） [{source_label}]",
        color="#f8fafc",
        fontsize=13.5,
        fontweight="bold",
        y=0.98,
    )
    plt.tight_layout(rect=[0, 0, 1, 0.93])
    out_path = CHART_DIR / "prefecture_summary.png"
    plt.savefig(out_path, dpi=150)
    plt.close(fig)
    print(f"Saved: {out_path}")


def make_efficiency_ranking_chart(df: pd.DataFrame, source_label: str):
    """面積÷所要時間（1分あたりの獲得面積）TOP20と難易度分布を表示"""
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15, 6.5), dpi=150, gridspec_kw={"width_ratios": [1.5, 1]})
    fig.patch.set_facecolor("#0f172a")

    # 左: コスパTOP20（面積 / 所要時間）
    top20 = df.sort_values("efficiency", ascending=False).head(20).iloc[::-1]
    ax1.set_facecolor("#1e293b")
    bar_colors = [PREF_COLORS[p] for p in top20["prefecture"]]
    labels = [f"{r['name']} ({r['prefecture'][:2]})" for _, r in top20.iterrows()]
    bars = ax1.barh(labels, top20["efficiency"], color=bar_colors, alpha=0.9)
    ax1.set_title("面積効率（面積 km² ÷ 所要時間 分）TOP 20\n※高コスパ＝高難易度クエスト推奨エリア", color="#f8fafc", fontsize=11.5, fontweight="bold")
    ax1.set_xlabel("1分あたりの獲得面積 (km²/分)", color="#cbd5e1", fontsize=9.5)
    for bar, (_, r) in zip(bars, top20.iterrows()):
        w = bar.get_width()
        ax1.text(
            w + 0.08,
            bar.get_y() + bar.get_height() / 2,
            f"{w:.2f} ({r['area_km2']:.0f}km² / {int(r['transit_minutes'])}分)",
            va="center",
            color="#f1f5f9",
            fontsize=7.8,
        )
    ax1.set_xlim(0, top20["efficiency"].max() * 1.48)
    ax1.tick_params(colors="#cbd5e1", labelsize=8.5)
    ax1.grid(axis="x", color="#334155", linestyle=":", alpha=0.6)
    for spine in ax1.spines.values():
        spine.set_color("#334155")

    # 右: 推奨難易度別の自治体数と総面積
    ax2.set_facecolor("#1e293b")
    diff_counts = df.groupby("difficulty")["code"].count().reindex([1, 2, 3, 4, 5], fill_value=0)
    diff_areas = df.groupby("difficulty")["area_km2"].sum().reindex([1, 2, 3, 4, 5], fill_value=0)
    diff_labels = ["★1\n入門", "★2\n標準", "★3\n中級", "★4\n上級", "★5\n超難関"]
    diff_colors = ["#22c55e", "#38bdf8", "#eab308", "#f97316", "#ef4444"]
    x = np.arange(5)
    bars2 = ax2.bar(x, diff_counts.values, color=diff_colors, alpha=0.88, width=0.58)
    ax2.set_xticks(x)
    ax2.set_xticklabels(diff_labels, color="#f1f5f9", fontsize=9.5)
    ax2.set_ylabel("市区町村数", color="#cbd5e1", fontsize=10)
    ax2.set_title("推奨難易度ランク別の市区町村数 & 面積合計", color="#f8fafc", fontsize=11.5, fontweight="bold")
    for bar, cnt, area in zip(bars2, diff_counts.values, diff_areas.values):
        ax2.text(
            bar.get_x() + bar.get_width() / 2,
            cnt + 2,
            f"{cnt}自治体\n({area:,.0f}km²)",
            ha="center",
            va="bottom",
            color="#f1f5f9",
            fontsize=8.2,
        )
    ax2.set_ylim(0, diff_counts.max() * 1.25)
    ax2.tick_params(colors="#cbd5e1", labelsize=9)
    ax2.grid(axis="y", color="#334155", linestyle=":", alpha=0.6)
    for spine in ax2.spines.values():
        spine.set_color("#334155")

    fig.suptitle(
        f"クエスト難易度バランス分析 [{source_label}]",
        color="#f8fafc",
        fontsize=13,
        fontweight="bold",
        y=0.98,
    )
    plt.tight_layout(rect=[0, 0, 1, 0.94])
    out_path = CHART_DIR / "difficulty_matrix.png"
    plt.savefig(out_path, dpi=150)
    plt.close(fig)
    print(f"Saved: {out_path}")


def main():
    df = load_data()
    api_cnt = (df["transit_source"] == "google_maps_api").sum()
    if api_cnt == len(df):
        source_label = "Google Maps API 実測値（土曜9:00 たまプラーザ発）"
    elif api_cnt > 0:
        source_label = f"Google Maps API実測 {api_cnt}件 ＋ 推定値 {len(df) - api_cnt}件"
    else:
        source_label = "初期推定モデル値（APIキー設定後に実測値へ一括更新可能）"

    make_scatter_chart(df, source_label)
    make_prefecture_summary_chart(df, source_label)
    make_efficiency_ranking_chart(df, source_label)


if __name__ == "__main__":
    main()
