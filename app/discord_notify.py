"""
Discord Webhook 通知モジュール。
- ゲームマスター向けチャンネル: クエストクリア申請（証拠写真プレビュー付き）
- プレイヤー向けチャンネル: ミッション発動（任意動画ファイル添付対応）・相手チーム戦況公開・ゲーム終了・最終結果発表
非同期（バックグラウンドタスク）で送信するため、API応答速度に影響しない。
"""

import asyncio
import base64
import json
import os
import re
from typing import Optional

import requests

HEX_COLOR_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")


def normalize_hex_color(value: str, fallback: str = "#ef4444") -> str:
    m = HEX_COLOR_RE.match((value or "").strip())
    if not m:
        return fallback
    return f"#{m.group(1).lower()}"


def hex_color_to_int(value: str, default: int) -> int:
    m = HEX_COLOR_RE.match((value or "").strip())
    if not m:
        return default
    return int(m.group(1), 16)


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
    photo_data_urls: Optional[list[str]] = None,
    attachment: Optional[tuple[str, bytes, str]] = None,
    fallback_note: str = "",
) -> tuple[bool, str]:
    if not webhook_url:
        return False, "Webhook URLが未設定です"
    if not webhook_url.startswith("https://"):
        return False, "Webhook URLは https:// で始まる必要があります"

    embed_copy = json.loads(json.dumps(embed)) if embed else None
    payload: dict = {"username": "関東陣取り合戦 BOT"}
    if content:
        payload["content"] = content
    if embed_copy:
        payload["embeds"] = [embed_copy]

    photo_list = [p for p in (photo_data_urls or []) if p]
    if not photo_list and photo_data_url:
        photo_list = [photo_data_url]

    files = None
    if attachment is not None:
        fname, fbytes, fmime = attachment
        files = {"file": (fname or "mission_video.mp4", fbytes, fmime or "video/mp4")}
    elif photo_list:
        multi_files = []
        for idx, p_url in enumerate(photo_list[:5]):
            if p_url.startswith("data:image/") and "," in p_url:
                try:
                    b64_part = p_url.split(",", 1)[1]
                    img_bytes = base64.b64decode(b64_part)
                    fname = f"evidence_{idx + 1}.jpg"
                    multi_files.append((f"files[{idx}]", (fname, img_bytes, "image/jpeg")))
                except Exception:
                    continue
        if multi_files:
            if embed_copy is not None:
                embed_copy["image"] = {"url": f"attachment://{multi_files[0][1][0]}"}
            files = multi_files

    try:
        if files:
            resp = requests.post(
                webhook_url,
                data={"payload_json": json.dumps(payload, ensure_ascii=False)},
                files=files,
                timeout=45,
            )
            # 動画サイズがDiscordのサーバー上限(10MB等)を超えた場合はテキスト＋リンクのみでフォールバック送信
            if resp.status_code == 413 and attachment is not None:
                if embed_copy is not None and fallback_note:
                    embed_copy.setdefault("fields", []).append(
                        {"name": "🎬 添付動画", "value": fallback_note, "inline": False}
                    )
                    payload["embeds"] = [embed_copy]
                resp2 = requests.post(webhook_url, json=payload, timeout=15)
                if 200 <= resp2.status_code < 300:
                    return True, "動画サイズ上限超過のためリンク形式で送信しました"
                return False, f"Discordエラー HTTP {resp2.status_code}: {resp2.text[:200]}"
        else:
            resp = requests.post(webhook_url, json=payload, timeout=15)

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
    photo_data_urls: Optional[list[str]] = None,
    attachment: Optional[tuple[str, bytes, str]] = None,
    fallback_note: str = "",
) -> tuple[bool, str]:
    return await asyncio.to_thread(
        _post_webhook_sync,
        webhook_url,
        content,
        embed,
        photo_data_url,
        photo_data_urls,
        attachment,
        fallback_note,
    )


def fire_and_forget_webhook(
    webhook_url: str,
    content: str = "",
    embed: Optional[dict] = None,
    photo_data_url: str = "",
    photo_data_urls: Optional[list[str]] = None,
    attachment: Optional[tuple[str, bytes, str]] = None,
    fallback_note: str = "",
    follow_up_content: str = "",
):
    if not webhook_url:
        return

    async def _runner():
        ok, msg = await send_webhook_async(
            webhook_url, content, embed, photo_data_url, photo_data_urls, attachment, fallback_note
        )
        if not ok:
            print(f"[discord] webhook failed: {msg}")
        if follow_up_content:
            ok2, msg2 = await send_webhook_async(webhook_url, content=follow_up_content)
            if not ok2:
                print(f"[discord] follow-up webhook failed: {msg2}")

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
    photo_data_url: str = "",
    photo_data_urls: Optional[list[str]] = None,
):
    """ゲームマスター向けチャンネルへ、クエストクリア申請の通知を送信する。"""
    url = resolve_webhook_url(settings, "discord_admin_webhook_url", "DISCORD_ADMIN_WEBHOOK_URL")
    if not url:
        return
    team_name = settings.get("team_a_name", "チームA") if team == "A" else settings.get("team_b_name", "チームB")
    color = (
        hex_color_to_int(settings.get("team_a_color", "#ef4444"), 0xEF4444)
        if team == "A"
        else hex_color_to_int(settings.get("team_b_color", "#3b82f6"), 0x3B82F6)
    )
    base = resolve_base_url(settings)
    admin_link = f"{base}/admin" if base else ""

    photo_list = [p for p in (photo_data_urls or []) if p]
    if not photo_list and photo_data_url:
        photo_list = [photo_data_url]

    fields = [
        {"name": "チーム / 申請者", "value": f"{team_name}（{player_name}）", "inline": True},
        {"name": "対象エリア", "value": f"{muni['prefecture']} **{muni['name']}**", "inline": True},
        {"name": "面積 / 難易度", "value": f"{muni['area_km2']} km² / {'★' * int(muni['difficulty'])}", "inline": True},
    ]
    if len(photo_list) >= 2:
        fields.append({"name": "証拠写真", "value": f"{len(photo_list)}枚添付（1枚目は下に表示）", "inline": True})
    if comment:
        fields.append({"name": "報告コメント", "value": comment[:500], "inline": False})
    if admin_link:
        fields.append({"name": "管理人画面", "value": f"[承認キューを開く]({admin_link})", "inline": False})

    embed = {
        "title": "🚩 クエストクリア申請が届きました！",
        "color": color,
        "fields": fields,
        "footer": {"text": "管理人画面から承認・却下を行ってください"},
    }
    fire_and_forget_webhook(url, embed=embed, photo_data_urls=photo_list)


def notify_players_mission_activated(
    settings: dict[str, str],
    title: str,
    description: str,
    trigger_time: str = "",
    end_time: str = "",
    reward_text: str = "",
    mission_id: Optional[int] = None,
    video_filename: str = "",
    video_mime: str = "",
    video_data_b64: str = "",
    video_url: str = "",
):
    """プレイヤー向けチャンネルへ、ミッション発動通知（任意動画ファイル・YouTube等の動画URL自動展開対応）を送信する。"""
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

    attachment = None
    fallback_note = ""
    if video_data_b64:
        try:
            vbytes = base64.b64decode(video_data_b64)
            fname = video_filename or "mission_video.mp4"
            fmime = video_mime or "video/mp4"
            attachment = (fname, vbytes, fmime)
            if base and mission_id is not None:
                fallback_note = f"[サイト上で動画を再生する]({base}/api/missions/{mission_id}/video)"
            else:
                fallback_note = f"サイト内のミッションタブから動画（{fname}）を再生してください"
        except Exception:
            attachment = None

    clean_video_url = (video_url or "").strip()
    follow_up_content = ""
    if clean_video_url.startswith(("http://", "https://")):
        # Discordではembeds付きのメッセージだとURLのYouTubeプレーヤー展開が抑止されるため、2通目にURL単体を送信する
        follow_up_content = f"🎬 ミッション動画\n{clean_video_url}"

    embed = {
        "title": f"⚡ ミッション発動：{title}",
        "description": description,
        "color": 0xF59E0B,
        "fields": fields,
        "footer": {"text": "関東1都6県 リアル陣取り合戦"},
    }
    fire_and_forget_webhook(
        url,
        content="@everyone",
        embed=embed,
        attachment=attachment,
        fallback_note=fallback_note,
        follow_up_content=follow_up_content,
    )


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
        {"name": f"■ {a_name}", "value": f"**{team_a_area:,.2f} km²**（{team_a_count} 自治体）", "inline": True},
        {"name": f"■ {b_name}", "value": f"**{team_b_area:,.2f} km²**（{team_b_count} 自治体）", "inline": True},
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
        color = hex_color_to_int(settings.get("team_a_color", "#ef4444"), 0xEF4444)
    elif team_b_area > team_a_area:
        winner_line = f"🏆 優勝：**{b_name}**（+{round(team_b_area - team_a_area, 2):,.2f} km²差）"
        color = hex_color_to_int(settings.get("team_b_color", "#3b82f6"), 0x3B82F6)
    else:
        winner_line = "🤝 結果：**引き分け！**"
        color = 0x22C55E

    fields = [
        {"name": f"■ {a_name}", "value": f"**{team_a_area:,.2f} km²**（{team_a_count} 自治体）", "inline": True},
        {"name": f"■ {b_name}", "value": f"**{team_b_area:,.2f} km²**（{team_b_count} 自治体）", "inline": True},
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
