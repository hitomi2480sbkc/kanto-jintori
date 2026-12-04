"""Pydantic リクエスト・レスポンスモデル定義"""

from typing import Optional
from pydantic import BaseModel


class LoginRequest(BaseModel):
    role: str  # "A" | "B" | "admin"
    pin: str
    player_name: str = ""


class ClaimReviewRequest(BaseModel):
    action: str  # "approve" | "reject"
    admin_note: str = ""


class MunicipalityAdminUpdate(BaseModel):
    owner_team: Optional[str] = None  # "" | "A" | "B"
    difficulty: Optional[int] = None
    quest_title: Optional[str] = None
    quest_description: Optional[str] = None
    transit_minutes: Optional[int] = None
    captured_by: Optional[str] = None


class MissionCreate(BaseModel):
    title: str
    description: str
    trigger_time: str  # HH:MM
    end_time: str  # HH:MM
    reward_area_km2: float = 0.0
    reward_text: str = ""
    status: str = "scheduled"
    video_url: str = ""


class MissionUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    trigger_time: Optional[str] = None
    end_time: Optional[str] = None
    reward_area_km2: Optional[float] = None
    reward_text: Optional[str] = None
    status: Optional[str] = None
    winner_team: Optional[str] = None
    video_url: Optional[str] = None


class RevealScheduleCreate(BaseModel):
    reveal_time: str  # HH:MM
    duration_minutes: int = 15
    label: str = ""
    enabled: int = 1


class SettingsUpdate(BaseModel):
    game_title: Optional[str] = None
    game_status: Optional[str] = None
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    team_a_name: Optional[str] = None
    team_a_color: Optional[str] = None
    team_a_pin: Optional[str] = None
    team_a_members: Optional[str] = None
    team_a_bonus_area: Optional[str] = None
    team_b_name: Optional[str] = None
    team_b_color: Optional[str] = None
    team_b_pin: Optional[str] = None
    team_b_members: Optional[str] = None
    team_b_bonus_area: Optional[str] = None
    allow_steal: Optional[str] = None
    manual_reveal_override: Optional[str] = None
    announcement: Optional[str] = None
    discord_admin_webhook_url: Optional[str] = None
    discord_player_webhook_url: Optional[str] = None
    app_base_url: Optional[str] = None


class DiscordTestRequest(BaseModel):
    target: str  # "admin" | "player"


class AdminPasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str
    confirm_password: Optional[str] = None
