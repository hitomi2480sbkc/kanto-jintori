"""
PostgreSQL（Render等クラウド本番用）および SQLite（ローカル開発用）両対応のデータベース層。
環境変数 DATABASE_URL が設定されていれば PostgreSQL、未設定なら SQLite (data/game.db) を自動選択する。
"""

import csv
import datetime
import hashlib
import hmac
import os
import secrets
import sqlite3
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "game.db"
MASTER_CSV = DATA_DIR / "municipalities_master.csv"
JST = ZoneInfo("Asia/Tokyo")


def now_jst_iso() -> str:
    return datetime.datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S")


def get_database_url() -> str:
    url = os.getenv("DATABASE_URL", "").strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    return url


def is_postgres() -> bool:
    return get_database_url().startswith("postgresql://")


class DBConnection:
    """SQLite / PostgreSQL 間のSQL方言差を吸収する軽量ラッパー。"""

    def __init__(self, raw_conn, postgres: bool):
        self._conn = raw_conn
        self.postgres = postgres

    def _adapt_sql(self, sql: str) -> str:
        if not self.postgres:
            return sql
        # '?' プレースホルダを PostgreSQL 用の '%s' に変換
        return sql.replace("?", "%s")

    def execute(self, sql: str, params=()):
        q = self._adapt_sql(sql)
        cur = self._conn.cursor()
        cur.execute(q, params)
        return cur

    def executemany(self, sql: str, seq_of_params):
        q = self._adapt_sql(sql)
        cur = self._conn.cursor()
        cur.executemany(q, seq_of_params)
        return cur

    def fetchall_dicts(self, sql: str, params=()) -> list[dict]:
        cur = self.execute(sql, params)
        rows = cur.fetchall()
        if self.postgres:
            return [dict(r) for r in rows]
        return [dict(r) for r in rows]

    def fetchone_dict(self, sql: str, params=()) -> dict | None:
        cur = self.execute(sql, params)
        row = cur.fetchone()
        if row is None:
            return None
        return dict(row)

    def fetchval(self, sql: str, params=()):
        cur = self.execute(sql, params)
        row = cur.fetchone()
        if row is None:
            return None
        if isinstance(row, dict):
            return next(iter(row.values()))
        return row[0]

    def insert_and_get_id(self, sql: str, params=()) -> int:
        if self.postgres:
            q = self._adapt_sql(sql).rstrip().rstrip(";") + " RETURNING id"
            cur = self._conn.cursor()
            cur.execute(q, params)
            row = cur.fetchone()
            return int(row["id"] if isinstance(row, dict) else row[0])
        else:
            cur = self._conn.cursor()
            cur.execute(sql, params)
            return int(cur.lastrowid)

    def commit(self):
        self._conn.commit()

    def close(self):
        self._conn.close()


def get_conn() -> DBConnection:
    if is_postgres():
        import psycopg
        from psycopg.rows import dict_row

        raw = psycopg.connect(get_database_url(), row_factory=dict_row)
        return DBConnection(raw, postgres=True)
    else:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        raw = sqlite3.connect(DB_PATH, check_same_thread=False)
        raw.row_factory = sqlite3.Row
        return DBConnection(raw, postgres=False)


def init_db():
    conn = get_conn()
    pk_auto = "SERIAL PRIMARY KEY" if conn.postgres else "INTEGER PRIMARY KEY AUTOINCREMENT"

    ddl_statements = [
        """
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS municipalities (
            code TEXT PRIMARY KEY,
            prefecture TEXT NOT NULL,
            name TEXT NOT NULL,
            area_km2 DOUBLE PRECISION NOT NULL,
            lat DOUBLE PRECISION NOT NULL,
            lon DOUBLE PRECISION NOT NULL,
            distance_km DOUBLE PRECISION NOT NULL,
            transit_minutes INTEGER NOT NULL,
            transit_source TEXT NOT NULL DEFAULT 'estimated',
            transit_summary TEXT NOT NULL DEFAULT '',
            destination_query TEXT NOT NULL DEFAULT '',
            difficulty INTEGER NOT NULL DEFAULT 2,
            quest_title TEXT NOT NULL DEFAULT '',
            quest_description TEXT NOT NULL DEFAULT '',
            owner_team TEXT NOT NULL DEFAULT '',
            captured_at TEXT,
            captured_by TEXT
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS claims (
            id {pk_auto},
            municipality_code TEXT NOT NULL REFERENCES municipalities(code),
            team TEXT NOT NULL,
            player_name TEXT NOT NULL,
            comment TEXT NOT NULL DEFAULT '',
            photo_url TEXT NOT NULL DEFAULT '',
            photo_urls TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'pending',
            admin_note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            reviewed_at TEXT
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS missions (
            id {pk_auto},
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            trigger_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            reward_area_km2 DOUBLE PRECISION NOT NULL DEFAULT 0,
            reward_text TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'scheduled',
            winner_team TEXT NOT NULL DEFAULT '',
            activated_at TEXT,
            created_at TEXT NOT NULL,
            video_filename TEXT NOT NULL DEFAULT '',
            video_mime TEXT NOT NULL DEFAULT '',
            video_data_b64 TEXT NOT NULL DEFAULT '',
            video_url TEXT NOT NULL DEFAULT ''
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS reveal_schedules (
            id {pk_auto},
            reveal_time TEXT NOT NULL,
            duration_minutes INTEGER NOT NULL DEFAULT 15,
            label TEXT NOT NULL DEFAULT '',
            enabled INTEGER NOT NULL DEFAULT 1
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS event_logs (
            id {pk_auto},
            event_type TEXT NOT NULL,
            message TEXT NOT NULL,
            actor TEXT NOT NULL DEFAULT 'system',
            created_at TEXT NOT NULL
        )
        """,
    ]

    for stmt in ddl_statements:
        conn.execute(stmt)

    video_cols = [
        ("video_filename", "TEXT NOT NULL DEFAULT ''"),
        ("video_mime", "TEXT NOT NULL DEFAULT ''"),
        ("video_data_b64", "TEXT NOT NULL DEFAULT ''"),
        ("video_url", "TEXT NOT NULL DEFAULT ''"),
    ]
    # 既存の claims / missions テーブルへ追加カラムを自動マイグレーション
    if conn.postgres:
        conn.execute("ALTER TABLE claims ADD COLUMN IF NOT EXISTS photo_urls TEXT NOT NULL DEFAULT '[]'")
        for col, col_def in video_cols:
            conn.execute(f"ALTER TABLE missions ADD COLUMN IF NOT EXISTS {col} {col_def}")
    else:
        claim_cols = {r["name"] for r in conn.fetchall_dicts("PRAGMA table_info(claims)")}
        if "photo_urls" not in claim_cols:
            conn.execute("ALTER TABLE claims ADD COLUMN photo_urls TEXT NOT NULL DEFAULT '[]'")
        existing_cols = {r["name"] for r in conn.fetchall_dicts("PRAGMA table_info(missions)")}
        for col, col_def in video_cols:
            if col not in existing_cols:
                conn.execute(f"ALTER TABLE missions ADD COLUMN {col} {col_def}")

    # 初期設定
    default_settings = {
        "game_title": "関東1都6県 リアル陣取り合戦",
        "game_status": "waiting",
        "start_time": "09:00",
        "end_time": "21:00",
        "final_result_published": "0",
        "start_location": "たまプラーザ駅",
        "team_a_name": "レッドチーム",
        "team_a_color": "#ef4444",
        "team_a_pin": "",
        "team_a_members": "メンバーA1, メンバーA2, メンバーA3",
        "team_a_bonus_area": "0",
        "team_b_name": "ブルーチーム",
        "team_b_color": "#3b82f6",
        "team_b_pin": "",
        "team_b_members": "メンバーB1, メンバーB2, メンバーB3",
        "team_b_bonus_area": "0",
        "allow_steal": "0",
        "manual_reveal_override": "auto",
        "announcement": "",
        "discord_admin_webhook_url": "",
        "discord_player_webhook_url": "",
        "app_base_url": "",
        "admin_pw_version": "1",
    }
    for k, v in default_settings.items():
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT (key) DO NOTHING",
            (k, v),
        )
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT (key) DO NOTHING",
        ("admin_session_secret", secrets.token_hex(32)),
    )

    # 市区町村マスタ投入（未投入の場合）
    muni_count = conn.fetchval("SELECT COUNT(*) FROM municipalities")
    if muni_count == 0 and MASTER_CSV.exists():
        with open(MASTER_CSV, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            rows = [
                (
                    r["code"],
                    r["prefecture"],
                    r["name"],
                    float(r["area_km2"]),
                    float(r["lat"]),
                    float(r["lon"]),
                    float(r["distance_km"]),
                    int(float(r["transit_minutes"])),
                    r["transit_source"],
                    r["transit_summary"],
                    r["destination_query"],
                    int(r["difficulty"]),
                    r["quest_title"],
                    r["quest_description"],
                )
                for r in reader
            ]
        conn.executemany(
            """
            INSERT INTO municipalities (
                code, prefecture, name, area_km2, lat, lon, distance_km,
                transit_minutes, transit_source, transit_summary, destination_query,
                difficulty, quest_title, quest_description
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

    # 初期の相手チーム公開スケジュール
    if conn.fetchval("SELECT COUNT(*) FROM reveal_schedules") == 0:
        default_reveals = [
            ("10:30", 15, "第1回 中間公開（開始2時間）", 1),
            ("12:30", 15, "第2回 お昼の戦況公開", 1),
            ("14:30", 15, "第3回 午後の戦況公開", 1),
            ("16:30", 15, "第4回 終盤前の中間公開", 1),
            ("18:30", 15, "第5回 ラストスパート公開", 1),
        ]
        conn.executemany(
            "INSERT INTO reveal_schedules (reveal_time, duration_minutes, label, enabled) VALUES (?, ?, ?, ?)",
            default_reveals,
        )

    # 初期のサンプルミッション
    if conn.fetchval("SELECT COUNT(*) FROM missions") == 0:
        ts = now_jst_iso()
        default_missions = [
            (
                "【午前ミッション】県境越えボーナス！",
                "11:30までに神奈川県以外の都県で2つ以上の市区町村を獲得したチームにボーナス面積 +50 km² を付与！",
                "10:00",
                "11:30",
                50.0,
                "ボーナス面積 +50 km²",
                "scheduled",
                ts,
            ),
            (
                "【ランチタイムミッション】ご当地グルメ対決",
                "12:00〜13:30の間に、現在滞在している市区町村の名物グルメ写真を管理人に送信しよう！（達成チームに +30 km²）",
                "12:00",
                "13:30",
                30.0,
                "ボーナス面積 +30 km²",
                "scheduled",
                ts,
            ),
            (
                "【終盤ミッション】大逆転ビッグエリアチャンス",
                "17:00〜19:00の間に面積100 km²以上の市区町村を新たに獲得すると、追加ボーナス +80 km²！",
                "17:00",
                "19:00",
                80.0,
                "ボーナス面積 +80 km²",
                "scheduled",
                ts,
            ),
        ]
        conn.executemany(
            """
            INSERT INTO missions (
                title, description, trigger_time, end_time,
                reward_area_km2, reward_text, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            default_missions,
        )

    conn.commit()
    conn.close()


def get_settings(conn: DBConnection) -> dict[str, str]:
    rows = conn.fetchall_dicts("SELECT key, value FROM settings")
    return {r["key"]: r["value"] for r in rows}


def update_setting(conn: DBConnection, key: str, value: str):
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
        (key, str(value)),
    )


def add_log(conn: DBConnection, event_type: str, message: str, actor: str = "system"):
    conn.execute(
        "INSERT INTO event_logs (event_type, message, actor, created_at) VALUES (?, ?, ?, ?)",
        (event_type, message, actor, now_jst_iso()),
    )


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), 120_000)
    return f"{salt}${dk.hex()}"


def verify_password_hash(password: str, stored_hash: str) -> bool:
    try:
        salt, expected_hex = stored_hash.split("$", 1)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), 120_000)
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


def get_or_create_session_secret(conn: DBConnection, settings: dict[str, str]) -> str:
    secret = (settings.get("admin_session_secret") or "").strip()
    if not secret:
        secret = secrets.token_hex(32)
        update_setting(conn, "admin_session_secret", secret)
        conn.commit()
    return secret


def verify_admin_password(conn: DBConnection, candidate: str, env_fallback: str) -> bool:
    settings = get_settings(conn)
    stored_hash = (settings.get("admin_password_hash") or "").strip()
    if stored_hash:
        return verify_password_hash(candidate, stored_hash)
    return hmac.compare_digest(candidate, env_fallback)


def issue_admin_session_token(conn: DBConnection) -> str:
    settings = get_settings(conn)
    secret = get_or_create_session_secret(conn, settings)
    ver = (settings.get("admin_pw_version") or "1").strip()
    sig = hmac.new(secret.encode("ascii"), ver.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{ver}:{sig}"


def verify_admin_session_token(conn: DBConnection, token: Optional[str]) -> bool:
    if not token or ":" not in token:
        return False
    ver_part, sig_part = token.split(":", 1)
    settings = get_settings(conn)
    current_ver = (settings.get("admin_pw_version") or "1").strip()
    secret = (settings.get("admin_session_secret") or "").strip()
    if not secret or not hmac.compare_digest(ver_part, current_ver):
        return False
    expected_sig = hmac.new(secret.encode("ascii"), current_ver.encode("ascii"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig_part, expected_sig)


def parse_hhmm(hhmm: str) -> int:
    try:
        h, m = hhmm.strip().split(":")
        return int(h) * 60 + int(m)
    except Exception:
        return -1


def compute_reveal_state(conn: DBConnection, settings: dict[str, str]) -> dict:
    override = settings.get("manual_reveal_override", "auto")
    game_status = settings.get("game_status", "waiting")
    schedules = conn.fetchall_dicts(
        "SELECT * FROM reveal_schedules WHERE enabled = 1 ORDER BY reveal_time ASC"
    )

    now = datetime.datetime.now(JST)
    now_min = now.hour * 60 + now.minute

    active_window = None
    next_window = None

    for s in schedules:
        start_m = parse_hhmm(s["reveal_time"])
        if start_m < 0:
            continue
        end_m = start_m + int(s["duration_minutes"])
        if start_m <= now_min < end_m:
            active_window = {**s, "remaining_minutes": end_m - now_min}
        elif start_m > now_min and next_window is None:
            next_window = s

    final_published = settings.get("final_result_published", "0") == "1"

    if override == "force_show":
        is_revealed = True
        reason = "管理人による手動公開中"
    elif override == "force_hide":
        is_revealed = False
        reason = "管理人による手動非公開中"
    elif game_status == "finished":
        if final_published:
            is_revealed = True
            reason = "🏆 最終結果公開中"
        else:
            is_revealed = False
            reason = "ゲーム終了・最終結果集計中（管理人の発表待ち）"
    elif active_window is not None:
        is_revealed = True
        reason = f"{active_window['label'] or active_window['reveal_time']}（残り約{active_window['remaining_minutes']}分）"
    else:
        is_revealed = False
        if next_window:
            reason = f"次回公開: {next_window['reveal_time']}（{next_window['label']}）"
        else:
            reason = "本日の公開予定終了"

    return {
        "is_revealed": is_revealed,
        "override": override,
        "reason": reason,
        "active_window": active_window,
        "next_window": next_window,
        "schedules": schedules,
    }
