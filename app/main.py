"""
関東1都6県 リアル陣取り合戦 FastAPI バックエンドサーバー
- Render.com + PostgreSQL（無料プラン）およびローカルSQLite両対応
- 参加者向け画面 (/)
- 管理人ダッシュボード (/admin)
- 所要時間 × 面積 難易度設計グラフ画面 (/analytics)
- Server-Sent Events (/api/events) によるリアルタイム同期
- バックグラウンドスケジューラ（指定時刻でのミッション自動発動・ゲーム終了・公開切替通知）
"""

import asyncio
import base64
import datetime
import io
import json
import os
from contextlib import asynccontextmanager
from typing import Optional
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from PIL import Image, ImageOps

from app.database import (
    BASE_DIR,
    DATA_DIR,
    add_log,
    compute_reveal_state,
    get_conn,
    get_settings,
    init_db,
    is_postgres,
    now_jst_iso,
    parse_hhmm,
    update_setting,
)
from app.models import (
    ClaimReviewRequest,
    LoginRequest,
    MissionCreate,
    MissionUpdate,
    MunicipalityAdminUpdate,
    RevealScheduleCreate,
    SettingsUpdate,
)

load_dotenv(BASE_DIR / ".env")

ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin1234")
TEAM_A_PIN = os.getenv("TEAM_A_PIN", "1111")
TEAM_B_PIN = os.getenv("TEAM_B_PIN", "2222")
JST = ZoneInfo("Asia/Tokyo")


def encode_photo_to_data_url(raw_bytes: bytes) -> str:
    """
    アップロード画像を最大1024pxのJPEGに圧縮し、DB保存用のdata URLに変換する。
    これにより Render Free プランのようにローカルディスクが揮発する環境でも写真が消えない。
    """
    img = Image.open(io.BytesIO(raw_bytes))
    img = ImageOps.exif_transpose(img)
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    img.thumbnail((1024, 1024))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=75, optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


# リアルタイム配信用のSSEサブスクライバ管理
class EventBroadcaster:
    def __init__(self):
        self._queues: set[asyncio.Queue] = set()

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=50)
        self._queues.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue):
        self._queues.discard(q)

    async def broadcast(self, event_type: str, payload: dict):
        msg = json.dumps(
            {"type": event_type, "payload": payload, "ts": now_jst_iso()},
            ensure_ascii=False,
        )
        dead = []
        for q in list(self._queues):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            self._queues.discard(q)


broadcaster = EventBroadcaster()


async def scheduler_loop():
    """10秒ごとに時刻を確認し、指定時刻ミッション自動発動・公開状態切替・終了時刻を通知する。"""
    last_reveal_flag: Optional[bool] = None
    while True:
        try:
            conn = get_conn()
            settings = get_settings(conn)
            now = datetime.datetime.now(JST)
            now_min = now.hour * 60 + now.minute
            changed = False

            # 1. ゲーム稼働中なら、終了時刻で自動終了
            if settings.get("game_status") == "running":
                end_m = parse_hhmm(settings.get("end_time", "20:30"))
                if end_m > 0 and now_min >= end_m:
                    update_setting(conn, "game_status", "finished")
                    add_log(conn, "game", f"制限時間（{settings.get('end_time')}）に達したためゲーム終了！", "scheduler")
                    conn.commit()
                    await broadcaster.broadcast(
                        "game_finished",
                        {"message": f"制限時間（{settings.get('end_time')}）到達！その場でゲーム終了です！"},
                    )
                    changed = True

            # 2. ミッションの自動発動・自動終了（ゲーム稼働中のみ自動発動）
            if settings.get("game_status") == "running":
                missions = conn.fetchall_dicts("SELECT * FROM missions WHERE status IN ('scheduled', 'active')")
                for m in missions:
                    trig_m = parse_hhmm(m["trigger_time"])
                    end_m = parse_hhmm(m["end_time"])
                    if m["status"] == "scheduled" and trig_m >= 0 and now_min >= trig_m:
                        if end_m < 0 or now_min < end_m:
                            conn.execute(
                                "UPDATE missions SET status='active', activated_at=? WHERE id=?",
                                (now_jst_iso(), m["id"]),
                            )
                            add_log(conn, "mission", f"ミッション自動発動: {m['title']}", "scheduler")
                            conn.commit()
                            await broadcaster.broadcast(
                                "mission_activated",
                                {"id": m["id"], "title": m["title"], "description": m["description"]},
                            )
                            changed = True
                    elif m["status"] == "active" and end_m >= 0 and now_min >= end_m:
                        conn.execute("UPDATE missions SET status='completed' WHERE id=?", (m["id"],))
                        add_log(conn, "mission", f"ミッション終了: {m['title']}", "scheduler")
                        conn.commit()
                        changed = True

            # 3. 相手チーム情報公開状態の切り替わりを検知して通知
            reveal = compute_reveal_state(conn, settings)
            if last_reveal_flag is not None and reveal["is_revealed"] != last_reveal_flag:
                msg = (
                    f"相手チームの戦況が公開されました！（{reveal['reason']}）"
                    if reveal["is_revealed"]
                    else "相手チームの戦況公開タイムが終了しました。"
                )
                add_log(conn, "reveal", msg, "scheduler")
                conn.commit()
                await broadcaster.broadcast("reveal_changed", {"is_revealed": reveal["is_revealed"], "message": msg})
                changed = True
            last_reveal_flag = reveal["is_revealed"]

            conn.close()
            if changed:
                await broadcaster.broadcast("state_updated", {"reason": "scheduler"})
        except Exception as e:
            print(f"[scheduler] error: {e}")

        await asyncio.sleep(10)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    task = asyncio.create_task(scheduler_loop())
    yield
    task.cancel()


app = FastAPI(title="関東1都6県 リアル陣取り合戦", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "app" / "templates"))


def verify_admin(x_admin_token: Optional[str] = Header(default=None)):
    if x_admin_token != ADMIN_PASSWORD:
        raise HTTPException(status_code=401, detail="管理人認証が必要です")


# ========================
# ヘルスチェック（Render / UptimeRobot用）
# ========================
@app.get("/health")
async def health_check():
    return {
        "status": "ok",
        "db": "postgresql" if is_postgres() else "sqlite",
        "time_jst": now_jst_iso(),
    }


# ========================
# HTML ページルート
# ========================
@app.get("/", response_class=HTMLResponse)
async def player_page(request: Request):
    return templates.TemplateResponse(request=request, name="index.html")


@app.get("/admin", response_class=HTMLResponse)
async def admin_page(request: Request):
    return templates.TemplateResponse(request=request, name="admin.html")


@app.get("/analytics", response_class=HTMLResponse)
async def analytics_page(request: Request):
    return templates.TemplateResponse(request=request, name="analytics.html")


# ========================
# 認証・GeoJSON・SSE
# ========================
@app.post("/api/login")
async def login(req: LoginRequest):
    if req.role == "admin":
        if req.pin != ADMIN_PASSWORD:
            raise HTTPException(status_code=401, detail="管理人パスワードが違います")
        return {"ok": True, "role": "admin", "token": ADMIN_PASSWORD}
    elif req.role == "A":
        if req.pin != TEAM_A_PIN:
            raise HTTPException(status_code=401, detail="チームAのPINが違います")
        return {"ok": True, "role": "A", "player_name": req.player_name or "チームAメンバー"}
    elif req.role == "B":
        if req.pin != TEAM_B_PIN:
            raise HTTPException(status_code=401, detail="チームBのPINが違います")
        return {"ok": True, "role": "B", "player_name": req.player_name or "チームBメンバー"}
    raise HTTPException(status_code=400, detail="無効なロールです")


@app.get("/api/geojson")
async def get_geojson():
    gj_path = DATA_DIR / "kanto_municipalities.geojson"
    if not gj_path.exists():
        raise HTTPException(status_code=404, detail="GeoJSONが見つかりません")
    return FileResponse(gj_path, media_type="application/geo+json")


@app.get("/api/railways")
async def get_railways():
    rw_path = DATA_DIR / "kanto_railways.geojson"
    if not rw_path.exists():
        raise HTTPException(status_code=404, detail="鉄道路線データが見つかりません")
    return FileResponse(rw_path, media_type="application/geo+json")


@app.get("/api/stations")
async def get_stations():
    st_path = DATA_DIR / "kanto_stations.json"
    if not st_path.exists():
        raise HTTPException(status_code=404, detail="駅データが見つかりません")
    return FileResponse(st_path, media_type="application/json")


@app.get("/api/events")
async def sse_events(request: Request):
    q = broadcaster.subscribe()

    async def event_generator():
        try:
            yield f"data: {json.dumps({'type': 'connected', 'ts': now_jst_iso()})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    data = await asyncio.wait_for(q.get(), timeout=20.0)
                    yield f"data: {data}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            broadcaster.unsubscribe(q)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


# ========================
# ゲーム状態API（参加者・管理人共通）
# ========================
@app.get("/api/state")
async def get_game_state(
    viewer_team: str = Query(default="", description="閲覧者のチーム: A | B | admin | ''"),
    x_admin_token: Optional[str] = Header(default=None),
):
    is_admin = viewer_team == "admin" and x_admin_token == ADMIN_PASSWORD
    conn = get_conn()
    settings = get_settings(conn)
    reveal = compute_reveal_state(conn, settings)

    rows = conn.fetchall_dicts("SELECT * FROM municipalities ORDER BY code ASC")

    team_a_area = 0.0
    team_a_count = 0
    team_b_area = 0.0
    team_b_count = 0

    for r in rows:
        if r["owner_team"] == "A":
            team_a_area += r["area_km2"]
            team_a_count += 1
        elif r["owner_team"] == "B":
            team_b_area += r["area_km2"]
            team_b_count += 1

    team_a_bonus = float(settings.get("team_a_bonus_area", "0") or 0)
    team_b_bonus = float(settings.get("team_b_bonus_area", "0") or 0)

    can_see_opponent = is_admin or reveal["is_revealed"]
    visible_municipalities = []
    for r in rows:
        item = dict(r)
        if not can_see_opponent and viewer_team in ("A", "B"):
            opponent = "B" if viewer_team == "A" else "A"
            if item["owner_team"] == opponent:
                item["owner_team"] = ""
                item["captured_at"] = None
                item["captured_by"] = None
        visible_municipalities.append(item)

    scores = {
        "A": {
            "name": settings.get("team_a_name", "レッドチーム"),
            "color": settings.get("team_a_color", "#ef4444"),
            "members": settings.get("team_a_members", ""),
            "count": team_a_count if (can_see_opponent or viewer_team == "A") else None,
            "territory_area_km2": round(team_a_area, 2) if (can_see_opponent or viewer_team == "A") else None,
            "bonus_area_km2": round(team_a_bonus, 2) if (can_see_opponent or viewer_team == "A") else None,
            "total_area_km2": round(team_a_area + team_a_bonus, 2) if (can_see_opponent or viewer_team == "A") else None,
            "hidden": not (can_see_opponent or viewer_team == "A"),
        },
        "B": {
            "name": settings.get("team_b_name", "ブルーチーム"),
            "color": settings.get("team_b_color", "#3b82f6"),
            "members": settings.get("team_b_members", ""),
            "count": team_b_count if (can_see_opponent or viewer_team == "B") else None,
            "territory_area_km2": round(team_b_area, 2) if (can_see_opponent or viewer_team == "B") else None,
            "bonus_area_km2": round(team_b_bonus, 2) if (can_see_opponent or viewer_team == "B") else None,
            "total_area_km2": round(team_b_area + team_b_bonus, 2) if (can_see_opponent or viewer_team == "B") else None,
            "hidden": not (can_see_opponent or viewer_team == "B"),
        },
    }

    if is_admin:
        missions = conn.fetchall_dicts("SELECT * FROM missions ORDER BY trigger_time ASC, id ASC")
    else:
        missions = conn.fetchall_dicts(
            "SELECT * FROM missions WHERE status IN ('active', 'completed') ORDER BY trigger_time ASC, id ASC"
        )

    my_claims = []
    if viewer_team in ("A", "B"):
        my_claims = conn.fetchall_dicts(
            """
            SELECT c.id, c.municipality_code, c.team, c.player_name, c.comment,
                   c.status, c.admin_note, c.created_at, c.reviewed_at,
                   m.name AS municipality_name, m.prefecture
            FROM claims c JOIN municipalities m ON c.municipality_code = m.code
            WHERE c.team = ?
            ORDER BY c.id DESC LIMIT 20
            """,
            (viewer_team,),
        )

    api_measured = sum(1 for r in rows if r["transit_source"] == "google_maps_api")
    conn.close()

    return {
        "server_time_jst": now_jst_iso(),
        "settings": settings,
        "reveal": reveal,
        "scores": scores,
        "missions": missions,
        "my_claims": my_claims,
        "municipalities": visible_municipalities,
        "stats": {
            "total_municipalities": len(rows),
            "api_measured_count": api_measured,
        },
    }


# ========================
# 参加者向け: クエストクリア申請
# ========================
@app.post("/api/claims")
async def submit_claim(
    municipality_code: str = Form(...),
    team: str = Form(...),
    player_name: str = Form(...),
    comment: str = Form(default=""),
    photo: Optional[UploadFile] = File(default=None),
):
    if team not in ("A", "B"):
        raise HTTPException(status_code=400, detail="チームは A または B を指定してください")

    conn = get_conn()
    settings = get_settings(conn)
    if settings.get("game_status") == "finished":
        conn.close()
        raise HTTPException(status_code=400, detail="ゲームは終了しているため申請できません")

    muni = conn.fetchone_dict("SELECT * FROM municipalities WHERE code = ?", (municipality_code,))
    if not muni:
        conn.close()
        raise HTTPException(status_code=404, detail="指定された市区町村が存在しません")

    if muni["owner_team"] == team:
        conn.close()
        raise HTTPException(status_code=400, detail="既に自チームが獲得済みの市区町村です")

    photo_url = ""
    if photo and photo.filename:
        raw_bytes = await photo.read()
        if raw_bytes:
            try:
                photo_url = encode_photo_to_data_url(raw_bytes)
            except Exception:
                photo_url = ""

    ts = now_jst_iso()
    claim_id = conn.insert_and_get_id(
        """
        INSERT INTO claims (municipality_code, team, player_name, comment, photo_url, status, created_at)
        VALUES (?, ?, ?, ?, ?, 'pending', ?)
        """,
        (municipality_code, team, player_name.strip() or f"チーム{team}", comment.strip(), photo_url, ts),
    )
    add_log(
        conn,
        "claim",
        f"[{team}] {player_name} が {muni['prefecture']}{muni['name']} のクリア申請を送信",
        player_name,
    )
    conn.commit()
    conn.close()

    await broadcaster.broadcast(
        "new_claim",
        {"claim_id": claim_id, "team": team, "municipality_name": muni["name"]},
    )
    return {"ok": True, "claim_id": claim_id, "has_photo": bool(photo_url)}


# ========================
# 管理人向け API
# ========================
@app.get("/api/admin/dashboard")
async def admin_dashboard(x_admin_token: Optional[str] = Header(default=None)):
    verify_admin(x_admin_token)
    conn = get_conn()
    claims = conn.fetchall_dicts(
        """
        SELECT c.*, m.name AS municipality_name, m.prefecture, m.area_km2, m.owner_team AS current_owner
        FROM claims c JOIN municipalities m ON c.municipality_code = m.code
        ORDER BY CASE c.status WHEN 'pending' THEN 0 ELSE 1 END, c.id DESC
        LIMIT 100
        """
    )
    logs = conn.fetchall_dicts("SELECT * FROM event_logs ORDER BY id DESC LIMIT 60")
    schedules = conn.fetchall_dicts("SELECT * FROM reveal_schedules ORDER BY reveal_time ASC")
    conn.close()
    return {"claims": claims, "logs": logs, "schedules": schedules}


@app.post("/api/admin/claims/{claim_id}/review")
async def review_claim(
    claim_id: int,
    req: ClaimReviewRequest,
    x_admin_token: Optional[str] = Header(default=None),
):
    verify_admin(x_admin_token)
    conn = get_conn()
    claim = conn.fetchone_dict("SELECT * FROM claims WHERE id = ?", (claim_id,))
    if not claim:
        conn.close()
        raise HTTPException(status_code=404, detail="申請が見つかりません")

    muni = conn.fetchone_dict("SELECT * FROM municipalities WHERE code = ?", (claim["municipality_code"],))
    settings = get_settings(conn)
    ts = now_jst_iso()

    if req.action == "approve":
        if muni["owner_team"] and muni["owner_team"] != claim["team"] and settings.get("allow_steal", "0") != "1":
            conn.close()
            raise HTTPException(
                status_code=409,
                detail=f"{muni['name']} は既に相手チームが獲得済みです（奪取許可にするか手動で変更してください）",
            )
        conn.execute(
            "UPDATE claims SET status='approved', admin_note=?, reviewed_at=? WHERE id=?",
            (req.admin_note, ts, claim_id),
        )
        conn.execute(
            "UPDATE municipalities SET owner_team=?, captured_at=?, captured_by=? WHERE code=?",
            (claim["team"], ts, claim["player_name"], claim["municipality_code"]),
        )
        add_log(
            conn,
            "approve",
            f"承認: チーム{claim['team']} が {muni['prefecture']}{muni['name']} ({muni['area_km2']} km²) を獲得！",
            "admin",
        )
    elif req.action == "reject":
        conn.execute(
            "UPDATE claims SET status='rejected', admin_note=?, reviewed_at=? WHERE id=?",
            (req.admin_note, ts, claim_id),
        )
        add_log(
            conn,
            "reject",
            f"却下: チーム{claim['team']} の {muni['name']} 申請（理由: {req.admin_note or 'なし'}）",
            "admin",
        )
    else:
        conn.close()
        raise HTTPException(status_code=400, detail="action は approve または reject を指定してください")

    conn.commit()
    conn.close()
    await broadcaster.broadcast("state_updated", {"reason": f"claim_{req.action}"})
    return {"ok": True}


@app.patch("/api/admin/municipalities/{code}")
async def admin_update_municipality(
    code: str,
    req: MunicipalityAdminUpdate,
    x_admin_token: Optional[str] = Header(default=None),
):
    verify_admin(x_admin_token)
    conn = get_conn()
    muni = conn.fetchone_dict("SELECT * FROM municipalities WHERE code = ?", (code,))
    if not muni:
        conn.close()
        raise HTTPException(status_code=404, detail="市区町村が見つかりません")

    updates = []
    params = []
    if req.owner_team is not None:
        if req.owner_team not in ("", "A", "B"):
            conn.close()
            raise HTTPException(status_code=400, detail="owner_team は '', 'A', 'B' のいずれかです")
        updates.append("owner_team = ?")
        params.append(req.owner_team)
        updates.append("captured_at = ?")
        params.append(now_jst_iso() if req.owner_team else None)
        updates.append("captured_by = ?")
        params.append(req.captured_by or ("管理人手動設定" if req.owner_team else None))
    if req.difficulty is not None:
        updates.append("difficulty = ?")
        params.append(max(1, min(5, req.difficulty)))
    if req.quest_title is not None:
        updates.append("quest_title = ?")
        params.append(req.quest_title)
    if req.quest_description is not None:
        updates.append("quest_description = ?")
        params.append(req.quest_description)
    if req.transit_minutes is not None:
        updates.append("transit_minutes = ?")
        params.append(max(1, req.transit_minutes))

    if updates:
        params.append(code)
        conn.execute(f"UPDATE municipalities SET {', '.join(updates)} WHERE code = ?", tuple(params))
        add_log(conn, "manual_edit", f"管理人が {muni['name']} を手動更新（所有: {req.owner_team}）", "admin")
        conn.commit()
    conn.close()

    await broadcaster.broadcast("state_updated", {"reason": "municipality_updated", "code": code})
    return {"ok": True}


@app.post("/api/admin/settings")
async def admin_update_settings(
    req: SettingsUpdate,
    x_admin_token: Optional[str] = Header(default=None),
):
    verify_admin(x_admin_token)
    conn = get_conn()
    data = req.model_dump(exclude_none=True)
    for k, v in data.items():
        update_setting(conn, k, str(v))
    add_log(conn, "settings", f"ゲーム設定を更新: {', '.join(data.keys())}", "admin")
    conn.commit()
    conn.close()

    await broadcaster.broadcast("state_updated", {"reason": "settings_updated"})
    return {"ok": True}


@app.post("/api/admin/missions")
async def create_mission(
    req: MissionCreate,
    x_admin_token: Optional[str] = Header(default=None),
):
    verify_admin(x_admin_token)
    conn = get_conn()
    ts = now_jst_iso()
    activated_at = ts if req.status == "active" else None
    mid = conn.insert_and_get_id(
        """
        INSERT INTO missions (
            title, description, trigger_time, end_time,
            reward_area_km2, reward_text, status, activated_at, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            req.title,
            req.description,
            req.trigger_time,
            req.end_time,
            req.reward_area_km2,
            req.reward_text or (f"ボーナス面積 +{req.reward_area_km2:g} km²" if req.reward_area_km2 else ""),
            req.status,
            activated_at,
            ts,
        ),
    )
    add_log(conn, "mission", f"ミッション作成: {req.title} ({req.trigger_time}〜{req.end_time})", "admin")
    conn.commit()
    conn.close()

    if req.status == "active":
        await broadcaster.broadcast("mission_activated", {"id": mid, "title": req.title, "description": req.description})
    await broadcaster.broadcast("state_updated", {"reason": "mission_created"})
    return {"ok": True, "id": mid}


@app.patch("/api/admin/missions/{mission_id}")
async def update_mission(
    mission_id: int,
    req: MissionUpdate,
    x_admin_token: Optional[str] = Header(default=None),
):
    verify_admin(x_admin_token)
    conn = get_conn()
    m = conn.fetchone_dict("SELECT * FROM missions WHERE id = ?", (mission_id,))
    if not m:
        conn.close()
        raise HTTPException(status_code=404, detail="ミッションが見つかりません")

    data = req.model_dump(exclude_none=True)
    just_activated = data.get("status") == "active" and m["status"] != "active"
    if just_activated:
        data["activated_at"] = now_jst_iso()

    if data.get("winner_team") in ("A", "B") and not m["winner_team"]:
        reward = float(data.get("reward_area_km2", m["reward_area_km2"]) or 0)
        if reward > 0:
            key = "team_a_bonus_area" if data["winner_team"] == "A" else "team_b_bonus_area"
            settings = get_settings(conn)
            cur_bonus = float(settings.get(key, "0") or 0)
            update_setting(conn, key, str(round(cur_bonus + reward, 2)))
            add_log(
                conn,
                "bonus",
                f"ミッション「{m['title']}」達成でチーム{data['winner_team']}に +{reward} km² 付与！",
                "admin",
            )

    if data:
        sets = ", ".join(f"{k} = ?" for k in data.keys())
        conn.execute(f"UPDATE missions SET {sets} WHERE id = ?", tuple([*data.values(), mission_id]))
        add_log(conn, "mission", f"ミッション更新: {m['title']} -> {data.get('status', m['status'])}", "admin")
        conn.commit()
    conn.close()

    if just_activated:
        await broadcaster.broadcast(
            "mission_activated",
            {"id": mission_id, "title": data.get("title", m["title"]), "description": data.get("description", m["description"])},
        )
    await broadcaster.broadcast("state_updated", {"reason": "mission_updated"})
    return {"ok": True}


@app.delete("/api/admin/missions/{mission_id}")
async def delete_mission(mission_id: int, x_admin_token: Optional[str] = Header(default=None)):
    verify_admin(x_admin_token)
    conn = get_conn()
    conn.execute("DELETE FROM missions WHERE id = ?", (mission_id,))
    conn.commit()
    conn.close()
    await broadcaster.broadcast("state_updated", {"reason": "mission_deleted"})
    return {"ok": True}


@app.post("/api/admin/reveal-schedules")
async def add_reveal_schedule(
    req: RevealScheduleCreate,
    x_admin_token: Optional[str] = Header(default=None),
):
    verify_admin(x_admin_token)
    conn = get_conn()
    sid = conn.insert_and_get_id(
        "INSERT INTO reveal_schedules (reveal_time, duration_minutes, label, enabled) VALUES (?, ?, ?, ?)",
        (req.reveal_time, req.duration_minutes, req.label, req.enabled),
    )
    add_log(conn, "reveal", f"公開スケジュール追加: {req.reveal_time} ({req.duration_minutes}分間)", "admin")
    conn.commit()
    conn.close()
    await broadcaster.broadcast("state_updated", {"reason": "schedule_added"})
    return {"ok": True, "id": sid}


@app.delete("/api/admin/reveal-schedules/{schedule_id}")
async def delete_reveal_schedule(schedule_id: int, x_admin_token: Optional[str] = Header(default=None)):
    verify_admin(x_admin_token)
    conn = get_conn()
    conn.execute("DELETE FROM reveal_schedules WHERE id = ?", (schedule_id,))
    conn.commit()
    conn.close()
    await broadcaster.broadcast("state_updated", {"reason": "schedule_deleted"})
    return {"ok": True}


@app.post("/api/admin/reset-game")
async def reset_game(x_admin_token: Optional[str] = Header(default=None)):
    """陣地・申請・ボーナス面積をすべて初期状態にリセット（クエスト定義は維持）"""
    verify_admin(x_admin_token)
    conn = get_conn()
    conn.execute("UPDATE municipalities SET owner_team='', captured_at=NULL, captured_by=NULL")
    conn.execute("DELETE FROM claims")
    conn.execute("UPDATE missions SET status='scheduled', winner_team='', activated_at=NULL")
    update_setting(conn, "team_a_bonus_area", "0")
    update_setting(conn, "team_b_bonus_area", "0")
    update_setting(conn, "game_status", "waiting")
    update_setting(conn, "manual_reveal_override", "auto")
    add_log(conn, "reset", "管理人がゲームデータをリセットしました", "admin")
    conn.commit()
    conn.close()
    await broadcaster.broadcast("state_updated", {"reason": "game_reset"})
    return {"ok": True}


@app.get("/api/analytics/data")
async def analytics_data():
    """難易度設計・所要時間×面積グラフ用の全346市区町村データを返す。"""
    conn = get_conn()
    rows = conn.fetchall_dicts(
        """
        SELECT code, prefecture, name, area_km2, distance_km,
               transit_minutes, transit_source, transit_summary,
               difficulty, quest_title, quest_description
        FROM municipalities
        ORDER BY prefecture, code
        """
    )
    conn.close()
    return {"items": rows}
