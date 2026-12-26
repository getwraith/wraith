from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str
    password: str


class SetupInviteIn(BaseModel):
    email: Optional[str] = None
    role: str = "operator"


class SetupIn(BaseModel):
    workspace_name: str = "Wraith"
    username: str
    display_name: str = ""
    email: Optional[str] = None
    password: str
    setup_token: Optional[str] = None
    invites: List[SetupInviteIn] = Field(default_factory=list)


class InviteCreateIn(BaseModel):
    email: Optional[str] = None
    role: str = "viewer"
    expires_days: int = 7
    workspace_id: Optional[int] = None


class InviteAcceptIn(BaseModel):
    username: str
    display_name: str = ""
    password: str


class SourceIn(BaseModel):
    name: str
    base_url: str
    recipe: str
    engine: str = "http"
    egress_mode: str = "tor"
    proxy_selector: str = ""
    interval_minutes: int = 0
    enabled: bool = True
    note: str = ""


class SourcePatch(BaseModel):
    name: Optional[str] = None
    base_url: Optional[str] = None
    recipe: Optional[str] = None
    engine: Optional[str] = None
    egress_mode: Optional[str] = None
    proxy_selector: Optional[str] = None
    interval_minutes: Optional[int] = None
    enabled: Optional[bool] = None
    note: str = ""


class WorkflowValidateIn(BaseModel):
    workflow: str


class WorkflowPreviewIn(BaseModel):
    workflow: str
    source_ids: List[int] = Field(min_length=1)
    inputs: Dict[str, Any] = Field(default_factory=dict)
    sample_limit: int = Field(default=100, ge=1, le=500)


class JobIn(BaseModel):
    name: str
    description: str = ""
    source_ids: List[int] = Field(min_length=1)
    workflow: str
    channel_ids: List[int] = Field(default_factory=list)
    dispatch_mode: str = "inherit"
    proxy_session: str = "rotate"
    interval_minutes: int = 0
    enabled: bool = True
    note: str = ""


class JobPatch(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    source_ids: Optional[List[int]] = None
    workflow: Optional[str] = None
    channel_ids: Optional[List[int]] = None
    dispatch_mode: Optional[str] = None
    proxy_session: Optional[str] = None
    interval_minutes: Optional[int] = None
    enabled: Optional[bool] = None
    note: str = ""


class ChannelIn(BaseModel):
    name: str
    type: str = "webhook"
    url: str
    mode: str = "digest"
    enabled: bool = True
    headers: Optional[Dict[str, str]] = None
    template: Optional[str] = None
    digest_window_start: Optional[int] = None
    digest_window_end: Optional[int] = None
    batch_window_minutes: int = 0
    rate_limit_per_minute: int = 0
    secret_expires_days: Optional[int] = None


class ChannelPatch(BaseModel):
    name: Optional[str] = None
    type: Optional[str] = None
    url: Optional[str] = None
    mode: Optional[str] = None
    enabled: Optional[bool] = None
    headers: Optional[Dict[str, str]] = None
    template: Optional[str] = None
    digest_window_start: Optional[int] = None
    digest_window_end: Optional[int] = None
    batch_window_minutes: Optional[int] = None
    rate_limit_per_minute: Optional[int] = None
    secret_expires_days: Optional[int] = None


class SecretRotateIn(BaseModel):
    overlap_hours: int = 24
    expires_days: Optional[int] = None
    force: bool = False


class WorkspaceIn(BaseModel):
    name: str
    slug: Optional[str] = None


class WorkspacePatch(BaseModel):
    name: Optional[str] = None
    slug: Optional[str] = None


class WorkspaceMemberIn(BaseModel):
    user_id: Optional[int] = None
    username: Optional[str] = None
    role: str = "viewer"
    permissions: Optional[List[str]] = None


class WorkspaceMemberPatch(BaseModel):
    role: Optional[str] = None
    permissions: Optional[List[str]] = None


class UserIn(BaseModel):
    username: str
    password: str
    display_name: str = ""
    email: Optional[str] = None
    role: str = "viewer"
    permissions: Optional[List[str]] = None


class UserPatch(BaseModel):
    display_name: Optional[str] = None
    email: Optional[str] = None
    role: Optional[str] = None
    enabled: Optional[bool] = None
    password: Optional[str] = None
    permissions: Optional[List[str]] = None


class HandoverIn(BaseModel):
    to_user_id: Optional[int] = None


class TokenIn(BaseModel):
    label: str = ""
    role_override: Optional[str] = None
    workspace_id: Optional[int] = None
    all_workspaces: bool = False


class ProxyIn(BaseModel):
    name: str
    protocol: str = "http"
    host: str
    port: int
    username: Optional[str] = None
    password: Optional[str] = None
    enabled: bool = True
    provider: str = ""
    tags: List[str] = Field(default_factory=list)
    country: str = ""
    asn: str = ""


class ProxyPatch(BaseModel):
    name: Optional[str] = None
    protocol: Optional[str] = None
    host: Optional[str] = None
    port: Optional[int] = None
    username: Optional[str] = None
    password: Optional[str] = None
    enabled: Optional[bool] = None
    provider: Optional[str] = None
    tags: Optional[List[str]] = None
    country: Optional[str] = None
    asn: Optional[str] = None


class ProbeRecipeIn(BaseModel):
    url: str
    recipe: str
    engine: str = "http"
    egress_mode: str = "tor"


class InspectDomIn(BaseModel):
    url: str
    selector: str
    render: bool = False
    egress_mode: str = "tor"
    wait_ms: int = 1500
