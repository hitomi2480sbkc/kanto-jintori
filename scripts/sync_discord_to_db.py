"""
.env に記載した DISCORD_ADMIN_WEBHOOK_URL / DISCORD_PLAYER_WEBHOOK_URL / APP_BASE_URL を
Render PostgreSQL (DATABASE_URL) とローカル SQLite の両方へ直接書き込み、
そのまま両チャンネルへテスト通知を送信して疎通確認するスクリプト。
"""

import os
import sqlite3
from pathlib import Path

import psycopg
from dotenv import load_dotenv

from app.discord_notify import _post_webhook_sync

BASE_DIR = Path(__file__).resolve().parent.parent
DB_FILE = BASE_DIR / "data" / "game.db"


def main():
    load_dotenv(BASE_DIR / ".env")

    admin_url = os.getenv("DISCORD_ADMIN_WEBHOOK_URL", "").strip()
    player_url = os.getenv("DISCORD_PLAYER_WEBHOOK_URL", "").strip()
    base_url = os.getenv("APP_BASE_URL", "").strip().rstrip("/")

    updates = {
        "discord_admin_webhook_url": admin_url,
        "discord_player_webhook_url": player_url,
        "app_base_url": base_url,
    }

    # 1. Render PostgreSQL へ反映
    db_url = os.getenv("DATABASE_URL", "").strip()
    if db_url.startswith("postgres://"):
        db_url = "postgresql://" + db_url[len("postgres://") :]
    if db_url.startswith("postgresql://"):
        with psycopg.connect(db_url) as conn:
            with conn.cursor() as cur:
                for k, v in updates.items():
                    if v:
                        cur.execute(
                            "INSERT INTO settings (key, value) VALUES (%s, %s) "
                            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                            (k, v),
                        )
            conn.commit()
        print("Render PostgreSQL へ Discord 設定を書き込みました！")

    # 2. ローカル SQLite へ反映
    if DB_FILE.exists():
        conn = sqlite3.connect(DB_FILE)
        for k, v in updates.items():
            if v:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                    (k, v),
                )
        conn.commit()
        conn.close()
        print("ローカル SQLite へ Discord 設定を書き込みました！")

    # 3. 疎通テスト送信
    if admin_url:
        ok, msg = _post_webhook_sync(
            admin_url,
            embed={
                "title": "✅ 管理人チャンネル Discord連携完了！",
                "description": "クエストクリア申請が届くと、このチャンネルに証拠写真付きで通知されます。",
                "color": 0xEF4444,
            },
        )
        print(f"[管理人ch テスト送信] {'成功' if ok else '失敗'}: {msg}")
    else:
        print("[WARN] DISCORD_ADMIN_WEBHOOK_URL が未入力です")

    if player_url:
        ok, msg = _post_webhook_sync(
            player_url,
            embed={
                "title": "✅ プレイヤーチャンネル Discord連携完了！",
                "description": "ミッション発動・相手チーム戦況公開・最終結果発表時にこのチャンネルへ通知されます。",
                "color": 0x38BDF8,
            },
        )
        print(f"[プレイヤーch テスト送信] {'成功' if ok else '失敗'}: {msg}")
    else:
        print("[WARN] DISCORD_PLAYER_WEBHOOK_URL が未入力です")


if __name__ == "__main__":
    main()
