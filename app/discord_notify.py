"""
Discord Webhook 通知モジュール。
- ゲームマスター向けチャンネル: クエストクリア申請（証拠写真プレビュー付き）
- プレイヤー向けチャンネル: ミッション発動・相手チーム戦況公開・ゲーム終了
非同期（バックグラウンドタスク）で送信するため、API応答速度に影響しない。
"""

import asyncio
import base64
import json
import os
from typing import Optional

import requests


def resolve_webhook_url(settings: dict[str, str], setting_key: str, env_key: str) -> str:
    url = (settings.get(setting_key) or "").strip()
    if not url:
        url = os.getenv(env_key, "").strip()
    return url


def resolve_base_url(settings: dict[str, str]) -> str:
    url = (settings.get("app_base_url") or "").strip()
    if not url:
        url = os.getenv("APP_BASE_URL", "").strip()
    return url.rstrip("/")


def _post_webhook_sync(
    webhook_url: str,
    content: str = "",
    embed: Optional[dict] = None,
    photo_data_url: str = "",
) -> tuple[bool, str]:
    if not webhook_url:
        return False, "Webhook URLが未設定です"
    if not webhook_url.startswith("https://"):
        return False, "Webhook URLは https:// で始まる必要があります"

    payload: dict = {"username": "関東陣取り合戦 BOT"}
    if content:
        payload["content"] = content
    if embed:
        payload["embeds"] = [embed]

    files = None
    # Base64 data URL の写真があれば Discord Embed 画像として添付送信
    if photo_data_url and photo_data_url.startswith("data:image/") and "," in photo_data_url:
        try:
            b64_part = photo_data_url.split(",", 1)[1]
            img_bytes = base64.b64decode(b64_part)
            if embed is not None:
                embed["image"] = {"url": "attachment://evidence.jpg"}
            files = {"file": ("evidence.jpg", img_bytes, "image/jpeg")}
        except Exception:
            files = None

    try:
        if files:
            resp = requests.post(
                webhook_url,
                data={"payload_json": json.dumps(payload, ensure_ascii=False)},
                files=files,
                timeout=12,
            )
        else:
            resp = requests.post(webhook_url, json=payload, timeout=12)

        if 200 <= resp.status_code < 300:
            return True, "送信成功"
        return False, f"Discordエラー HTTP {resp.status_code}: {resp.text[:200]}"
    except Exception as e:
        return False, f"送信例外: {e}"


async def send_webhook_async(
    webhook_url: str,
    content: str = "",
    embed: Optional[dict] = None,
    photo_data_url: str = "",
) -> tuple[bool, str]:
    return await asyncio.to_thread(
        _post_webhook_sync, webhook_url, content, embed, photo_data_url
    )


def fire_and_forget_webhook(
    webhook_url: str,
    content: str = "",
    embed: Optional[dict] = None,
    photo_data_url: str = "",
):
    if not webhook_url:
        return

    async def _runner():
        ok, msg = await send_webhook_async(webhook_url, content, embed, photo_data_url)
        if not ok:
            print(f"[discord] webhook failed: {msg}")

    try:
        asyncio.create_task(_runner())
    except RuntimeError:
        pass


def notify_admin_new_claim(
    settings: dict[str, str],
    team: str,
    player_name: str,
    muni: dict,
    comment: str,
    photo_data_url: str,
):
    """ゲームマスター向けチャンネルへ、クエストクリア申請の通知を送信する。"""
    url = resolve_webhook_url(settings, "discord_admin_webhook_url", "DISCORD_ADMIN_WEBHOOK_URL")
    if not url:
        return
    team_name = settings.get("team_a_name", "チームA") if team == "A" else settings.get("team_b_name", "チームB")
    color = 0xEF4444 if team == "A" else 0x3B82F6
    base = resolve_base_url(settings)
    admin_link = f"{base}/admin" if base else ""

    fields = [
        {"name": "チーム / 申請者", "value": f"{team_name}（{player_name}）", "inline": True},
        {"name": "対象エリア", "value": f"{muni['prefecture']} **{muni['name']}**", "inline": True},
        {"name": "面積 / 難易度", "value": f"{muni['area_km2']} km² / {'★' * int(muni['difficulty'])}", "inline": True},
    ]
    if comment:
        fields.append({"name": "報告コメント", "value": comment[:500], "inline": False})
    if admin_link:
        fields.append({"name": "管理人画面", "value": f"[承認キューを開く]({admin_link})", "inline": False})

    embed = {
        "title": f"🚩 クエストクリア申請が届きました！",
        "color": color,
        "fields": fields,
        "footer": {"text": "管理人画面から承認・却下を行ってください"},
    }
    fire_and_forget_webhook(url, embed=embed, photo_data_url=photo_data_url)


def notify_players_mission_activated(
    settings: dict[str, str],
    title: str,
    description: str,
    trigger_time: str = "",
    end_time: str = "",
    reward_text: str = "",
):
    """プレイヤー向けチャンネルへ、ミッション発動通知を送信する。"""
    url = resolve_webhook_url(settings, "discord_player_webhook_url", "DISCORD_PLAYER_WEBHOOK_URL")
    if not url:
        return
    base = resolve_base_url(settings)
    fields = []
    if trigger_time or end_time:
        fields.append({"name": "実施時間", "value": f"{trigger_time} 〜 {end_time}", "inline": True})
    if reward_text:
        fields.append({"name": "達成報酬", "value": reward_text, "inline": True})
    if base:
        fields.append({"name": "マップを開く", "value": f"[関東陣取りマップ]({base}/)", "inline": False})

    embed = {
        "title": f"⚡ ミッション発動：{title}",
        "description": description,
        "color": 0xF59E0B,
        "fields": fields,
        "footer": {"text": "関東1都6県 リアル陣取り合戦"},
    }
    fire_and_forget_webhook(url, content="@everyone", embed=embed)


def notify_players_reveal_opened(
    settings: dict[str, str],
    reason: str,
    team_a_area: float,
    team_a_count: int,
    team_b_area: float,
    team_b_count: int,
):
    """プレイヤー向けチャンネルへ、相手チーム状況の公開通知を送信する。"""
    url = resolve_webhook_url(settings, "discord_player_webhook_url", "DISCORD_PLAYER_WEBHOOK_URL")
    if not url:
        return
    base = resolve_base_url(settings)
    a_name = settings.get("team_a_name", "レッドチーム")
    b_name = settings.get("team_b_name", "ブルーチーム")
    fields = [
        {"name": f"🔴 {a_name}", "value": f"**{team_a_area:,.2f} km²**（{team_a_count} 自治体）", "inline": True},
        {"name": f"🔵 {b_name}", "value": f"**{team_b_area:,.2f} km²**（{team_b_count} 自治体）", "inline": True},
    ]
    if base:
        fields.append({"name": "リアルタイム地図", "value": f"[今すぐ戦況マップを確認する]({base}/)", "inline": False})

    embed = {
        "title": "👁️ 相手チームの戦況が公開されました！",
        "description": f"公開ステータス: **{reason}**\n地図上で相手チームの獲得陣地を確認できます！",
        "color": 0x38BDF8,
        "fields": fields,
        "footer": {"text": "公開時間終了後は再び非公開になります"},
    }
    fire_and_forget_webhook(url, content="@everyone", embed=embed)


def notify_players_game_ended_tallying(
    settings: dict[str, str],
    end_time: str = "21:00",
):
    """制限時間到達時にプレイヤーへ終了のみを通知する（最終スコアは管理人許可まで非公開）。"""
    url = resolve_webhook_url(settings, "discord_player_webhook_url", "DISCORD_PLAYER_WEBHOOK_URL")
    if not url:
        return
    embed = {
        "title": f"🏁 制限時間（{end_time}）到達！ゲーム終了！",
        "description": "その場でゲーム終了です！お疲れさまでした！\n現在、管理人が最終結果を集計しています。結果発表までしばらくお待ちください。",
        "color": 0xF59E0B,
    }
    fire_and_forget_webhook(url, content="@everyone", embed=embed)


async def notify_players_final_results_async(
    settings: dict[str, str],
    team_a_area: float,
    team_a_count: int,
    team_b_area: float,
    team_b_count: int,
) -> tuple[bool, str]:
    """管理人が最終結果発表を許可したタイミングで、最終スコアと勝敗をプレイヤーへ通知する。"""
    url = resolve_webhook_url(settings, "discord_player_webhook_url", "DISCORD_PLAYER_WEBHOOK_URL")
    if not url:
        return False, "プレイヤー向けDiscord Webhook URLが未設定です"
    a_name = settings.get("team_a_name", "レッドチーム")
    b_name = settings.get("team_b_name", "ブルーチーム")
    base = resolve_base_url(settings)

    if team_a_area > team_b_area:
        winner_line = f"🏆 優勝：**{a_name}**（+{round(team_a_area - team_b_area, 2):,.2f} km²差）"
        color = 0xEF4444
    elif team_b_area > team_a_area:
        winner_line = f"🏆 優勝：**{b_name}**（+{round(team_b_area - team_a_area, 2):,.2f} km²差）"
        color = 0x3B82F6
    else:
        winner_line = "🤝 結果：**引き分け！**"
        color = 0x22C55E

    fields = [
        {"name": f"🔴 {a_name}", "value": f"**{team_a_area:,.2f} km²**（{team_a_count} 自治体）", "inline": True},
        {"name": f"🔵 {b_name}", "value": f"**{team_b_area:,.2f} km²**（{team_b_count} 自治体）", "inline": True},
    ]
    if base:
        fields.append({"name": "最終マップ", "value": f"[最終陣地マップを見る]({base}/)", "inline": False})

    embed = {
        "title": "🎉 最終結果発表！",
        "description": winner_line,
        "color": color,
        "fields": fields,
        "footer": {"text": "関東1都6県 リアル陣取り合戦"},
    }
    return await send_webhook_async(url, content="@everyone", embed=embed)
