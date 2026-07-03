from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .jsonio import read_json, write_json
from .educoder.urls import normalize_educoder_course_url
from .llm import DEFAULT_BASE_URL, DEFAULT_MODEL
from .models import utc_now_iso
from .paths import ArtifactPaths, artifacts


DEFAULT_WORKSPACE = "report_projects"
WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    "COM1",
    "COM2",
    "COM3",
    "COM4",
    "COM5",
    "COM6",
    "COM7",
    "COM8",
    "COM9",
    "LPT1",
    "LPT2",
    "LPT3",
    "LPT4",
    "LPT5",
    "LPT6",
    "LPT7",
    "LPT8",
    "LPT9",
}


@dataclass
class ProjectRecord:
    name: str
    root: str
    template: str = ""
    url: str = ""
    output_formats: list[str] = field(default_factory=lambda: ["docx"])
    out_dir: str = ""
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ProjectRecord":
        return cls(
            name=str(data.get("name", "")),
            root=str(data.get("root", "")),
            template=str(data.get("template", "")),
            url=normalize_educoder_course_url(str(data.get("url", ""))),
            output_formats=list(data.get("output_formats") or ["docx"]),
            out_dir=str(data.get("out_dir", "")),
            created_at=str(data.get("created_at", utc_now_iso())),
            updated_at=str(data.get("updated_at", utc_now_iso())),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "root": self.root,
            "template": self.template,
            "url": self.url,
            "output_formats": self.output_formats,
            "out_dir": self.out_dir,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass
class WorkspaceCredentials:
    educoder_username: str = ""
    educoder_password: str = ""
    llm_api_key: str = ""
    llm_base_url: str = DEFAULT_BASE_URL
    llm_model: str = DEFAULT_MODEL

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WorkspaceCredentials":
        if not isinstance(data, dict):
            data = {}
        educoder = data.get("educoder") if isinstance(data.get("educoder"), dict) else {}
        llm = data.get("llm") if isinstance(data.get("llm"), dict) else {}
        return cls(
            educoder_username=str(educoder.get("username") or data.get("educoder_username") or ""),
            educoder_password=str(educoder.get("password") or data.get("educoder_password") or ""),
            llm_api_key=str(llm.get("api_key") or data.get("llm_api_key") or ""),
            llm_base_url=str(llm.get("base_url") or data.get("llm_base_url") or DEFAULT_BASE_URL),
            llm_model=str(llm.get("model") or data.get("llm_model") or DEFAULT_MODEL),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "educoder": {
                "username": self.educoder_username,
                "password": self.educoder_password,
            },
            "llm": {
                "api_key": self.llm_api_key,
                "base_url": self.llm_base_url,
                "model": self.llm_model,
            },
        }


@dataclass
class WorkspaceState:
    root: Path
    active_project: str = ""
    projects: dict[str, ProjectRecord] = field(default_factory=dict)
    credentials: WorkspaceCredentials = field(default_factory=WorkspaceCredentials)

    @classmethod
    def load(cls, root: str | Path = DEFAULT_WORKSPACE) -> "WorkspaceState":
        workspace_root = Path(root)
        data = read_json(_state_path(workspace_root), default={}) or {}
        projects = {
            name: ProjectRecord.from_dict(item)
            for name, item in (data.get("projects") or {}).items()
            if isinstance(item, dict)
        }
        return cls(
            root=workspace_root,
            active_project=str(data.get("active_project", "")),
            projects=projects,
            credentials=WorkspaceCredentials.from_dict(data.get("credentials") or {}),
        )

    def save(self) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        return write_json(
            _state_path(self.root),
            {
                "active_project": self.active_project,
                "credentials": self.credentials.to_dict(),
                "projects": {name: project.to_dict() for name, project in sorted(self.projects.items())},
            },
        )

    def project_paths(self, name: str | None = None) -> ArtifactPaths:
        record = self.require_project(name)
        return artifacts(record.root)

    def require_project(self, name: str | None = None) -> ProjectRecord:
        project_name = name or self.active_project
        if not project_name:
            raise ValueError("no active project; create or select a project first")
        record = self.projects.get(project_name)
        if record is None:
            raise ValueError(f"project not found: {project_name}")
        return record


def create_project_record(
    workspace_root: str | Path,
    name: str,
    template: str,
    url: str,
    output_formats: list[str],
    out_dir: str = "",
) -> tuple[WorkspaceState, ProjectRecord, ArtifactPaths]:
    state = WorkspaceState.load(workspace_root)
    project_name = normalize_project_name(name)
    normalized_url = normalize_educoder_course_url(url)
    if project_name in state.projects:
        raise ValueError(f"project already exists: {project_name}")

    root = state.root / project_name
    paths = artifacts(root)
    paths.create()
    record = ProjectRecord(
        name=project_name,
        root=str(root),
        template=template,
        url=normalized_url,
        output_formats=output_formats,
        out_dir=out_dir,
    )
    state.projects[project_name] = record
    state.active_project = project_name
    state.save()
    return state, record, paths


def update_project_record(
    state: WorkspaceState,
    name: str,
    *,
    template: str | None = None,
    url: str | None = None,
    output_formats: list[str] | None = None,
    out_dir: str | None = None,
) -> ProjectRecord:
    record = state.require_project(name)
    if template is not None:
        record.template = template
    if url is not None:
        record.url = normalize_educoder_course_url(url)
    if output_formats is not None:
        record.output_formats = output_formats
    if out_dir is not None:
        record.out_dir = out_dir
    record.updated_at = utc_now_iso()
    state.projects[record.name] = record
    state.save()
    return record


def update_workspace_credentials(
    state: WorkspaceState,
    *,
    educoder_username: str | None = None,
    educoder_password: str | None = None,
    llm_api_key: str | None = None,
    llm_base_url: str | None = None,
    llm_model: str | None = None,
) -> WorkspaceCredentials:
    credentials = state.credentials
    if educoder_username is not None:
        credentials.educoder_username = educoder_username
    if educoder_password is not None:
        credentials.educoder_password = educoder_password
    if llm_api_key is not None:
        credentials.llm_api_key = llm_api_key
    if llm_base_url is not None:
        credentials.llm_base_url = llm_base_url
    if llm_model is not None:
        credentials.llm_model = llm_model
    state.credentials = credentials
    state.save()
    return credentials


def select_project(workspace_root: str | Path, name: str) -> WorkspaceState:
    state = WorkspaceState.load(workspace_root)
    state.require_project(name)
    state.active_project = name
    state.save()
    return state


def normalize_project_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", name.strip())
    cleaned = re.sub(r"\s+", "-", cleaned)
    cleaned = re.sub(r"-{2,}", "-", cleaned)
    cleaned = cleaned.strip(" .-")
    if not cleaned:
        raise ValueError("project name cannot be empty")
    if cleaned.upper().split(".", 1)[0] in WINDOWS_RESERVED_NAMES:
        cleaned = f"{cleaned}-project"
    cleaned = cleaned[:80].rstrip(" .-")
    if not cleaned:
        raise ValueError("project name cannot be empty")
    return cleaned


def _state_path(root: Path) -> Path:
    return root / "workspace.json"
