from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .docx.template import analyze_template
from .docx.validate import save_validation_report, validate_docx
from .educoder.collector import collect_educoder
from .export import export_report, parse_formats
from .jsonio import load_model, save_model, write_json
from .llm import DEFAULT_BASE_URL, DEFAULT_MODEL, OpenAICompatibleClient
from .models import ReportData, TemplateProfile
from .paths import ArtifactPaths
from .progress import ConsoleProgress, emit_progress
from .report_builder import build_report_data
from .section_writer import write_sections
from .workspace import (
    DEFAULT_WORKSPACE,
    ProjectRecord,
    WorkspaceCredentials,
    WorkspaceState,
    create_project_record,
    normalize_project_name,
    select_project,
    update_project_record,
    update_workspace_credentials,
)


@dataclass
class RuntimeCredentials:
    educoder_username: str
    educoder_password: str
    llm_api_key: str
    llm_base_url: str
    llm_model: str


def run_tui(workspace_root: str | Path = DEFAULT_WORKSPACE) -> None:
    root = Path(workspace_root)
    print(f"ReportGen workspace: {root}")
    state = WorkspaceState.load(root)
    credentials = prompt_runtime_credentials(state)
    state.save()

    while True:
        print()
        print("=== ReportGen ===")
        print(f"Workspace: {state.root}")
        print(f"Active project: {state.active_project or '(none)'}")
        print("1. List projects")
        print("2. Create project")
        print("3. Select project")
        print("4. Generate active project")
        print("5. Export active project")
        print("6. Show active project")
        print("7. Configure credentials")
        print("0. Exit")
        choice = input("Choose: ").strip()

        if choice == "0":
            return
        if choice == "1":
            _print_projects(state)
        elif choice == "2":
            state = _create_project_interactive(state, credentials)
        elif choice == "3":
            state = _select_project_interactive(state)
        elif choice == "4":
            record = state.require_project()
            llm_workers = _prompt_int("LLM workers", default=3, minimum=1)
            generate_project(record, credentials, llm_workers=llm_workers)
        elif choice == "5":
            record = state.require_project()
            export_existing_project(record)
        elif choice == "6":
            _print_project(state.require_project())
        elif choice == "7":
            credentials = prompt_runtime_credentials(state)
            state = WorkspaceState.load(root)
        else:
            print("Unknown choice.")


def prompt_runtime_credentials(state: WorkspaceState | None = None) -> RuntimeCredentials:
    if state is None:
        state = WorkspaceState.load(DEFAULT_WORKSPACE)
    print()
    print("Startup configuration (saved to workspace.json)")
    saved = state.credentials
    llm_base_url = _prompt_required("LLM base URL", saved.llm_base_url or DEFAULT_BASE_URL)
    llm_model = _prompt_required("LLM model", saved.llm_model or DEFAULT_MODEL)
    llm_api_key = _prompt_secret(
        "LLM API key",
        existing=os.environ.get("PPIO_API_KEY") or saved.llm_api_key,
        required=True,
        allow_clear=False,
    )

    username = _prompt_required(
        "EduCoder username",
        os.environ.get("EDUCODER_USERNAME") or saved.educoder_username,
    )
    password = _prompt_secret(
        "EduCoder password",
        existing=os.environ.get("EDUCODER_PASSWORD") or saved.educoder_password,
        required=True,
        allow_clear=False,
    )
    update_workspace_credentials(
        state,
        educoder_username=username,
        educoder_password=password,
        llm_api_key=llm_api_key,
        llm_base_url=llm_base_url,
        llm_model=llm_model,
    )
    os.environ["EDUCODER_USERNAME"] = username
    os.environ["EDUCODER_PASSWORD"] = password
    os.environ["PPIO_API_KEY"] = llm_api_key
    return RuntimeCredentials(
        educoder_username=username,
        educoder_password=password,
        llm_api_key=llm_api_key,
        llm_base_url=llm_base_url,
        llm_model=llm_model,
    )


def generate_project(
    record: ProjectRecord,
    credentials: RuntimeCredentials,
    *,
    headed: bool | None = None,
    skip_collect: bool = False,
    formats: list[str] | None = None,
    refresh_fields: bool = False,
    pdf_timeout: int = 180,
    llm_workers: int = 3,
) -> dict[str, Path]:
    paths = _paths(record)
    paths.create()
    requested_formats = formats or record.output_formats or ["docx"]
    progress = ConsoleProgress()
    if not skip_collect:
        use_headed = headed if headed is not None else _yes_no("Show browser during EduCoder collection?", default=False)
        result = collect_educoder(
            course_url=record.url,
            artifact_root=paths.root,
            username=credentials.educoder_username,
            password=credentials.educoder_password,
            headless=not use_headed,
            profile_dir=None,
            progress=progress,
        )
        print(f"Collected homeworks: {result['homework_count']}")

    emit_progress(progress, "build", "Building report_data.json")
    report = build_report_data(paths.root, paths.report_data)
    profile = _load_profile(paths.template_profile)
    llm_client = _llm_client(credentials)
    write_sections(
        report,
        profile.required_chapters if profile else None,
        llm_client=llm_client,
        progress=progress,
        llm_workers=llm_workers,
    )
    save_model(paths.report_data, report)
    emit_progress(progress, "export", f"Exporting formats: {','.join(requested_formats)}")
    outputs = export_report(
        report,
        profile,
        formats=requested_formats,
        output_dir=_output_dir(record),
        template_path=record.template,
        refresh_fields=refresh_fields,
        pdf_timeout=pdf_timeout,
    )
    for fmt, path in outputs.items():
        print(f"{fmt} written: {path}")
    if "docx" in outputs:
        validation = validate_docx(outputs["docx"], paths.report_data, paths.template_profile)
        save_validation_report(paths.validation_report, validation)
        print(f"Validation ok: {validation.ok}")
    return outputs


def export_existing_project(
    record: ProjectRecord,
    *,
    formats: list[str] | None = None,
    refresh_fields: bool = False,
    pdf_timeout: int = 180,
) -> dict[str, Path]:
    paths = _paths(record)
    report = load_model(paths.report_data, ReportData)
    profile = _load_profile(paths.template_profile)
    outputs = export_report(
        report,
        profile,
        formats=formats or record.output_formats or ["docx"],
        output_dir=_output_dir(record),
        template_path=record.template,
        refresh_fields=refresh_fields,
        pdf_timeout=pdf_timeout,
    )
    for fmt, path in outputs.items():
        print(f"{fmt} written: {path}")
    return outputs


def initialize_project_files(
    record: ProjectRecord,
    paths: ArtifactPaths,
    *,
    llm_client: OpenAICompatibleClient | None = None,
    require_llm: bool = False,
    profile: TemplateProfile | None = None,
) -> TemplateProfile:
    paths.create()
    write_json(
        paths.project_config,
        {
            "template": record.template,
            "url": record.url,
            "output_formats": record.output_formats,
            **({"out_dir": record.out_dir} if record.out_dir else {}),
        },
    )
    if profile is None:
        profile = analyze_template(record.template, llm_client=llm_client, require_llm=require_llm)
    save_model(paths.template_profile, profile)
    return profile


def _create_project_interactive(state: WorkspaceState, credentials: RuntimeCredentials) -> WorkspaceState:
    name = _prompt_required("Project name")
    project_name = normalize_project_name(name)
    if project_name in state.projects:
        raise ValueError(f"project already exists: {project_name}")
    template = _prompt_required("Template path (.docx or .pdf)")
    url = _prompt_required("EduCoder URL")
    formats = parse_formats(_prompt("Output formats", "docx"))
    out_dir = _prompt("Output directory (blank = project/output)", "")
    llm_client = _llm_client(credentials) if Path(template).suffix.lower() == ".docx" else None
    profile = analyze_template(template, llm_client=llm_client, require_llm=llm_client is not None)
    state, record, paths = create_project_record(
        state.root,
        name,
        template=template,
        url=url,
        output_formats=formats,
        out_dir=out_dir,
    )
    initialize_project_files(record, paths, profile=profile)
    print(f"Created project: {record.name}")
    print(f"Project root: {record.root}")
    return state


def _select_project_interactive(state: WorkspaceState) -> WorkspaceState:
    _print_projects(state)
    name = _prompt_required("Project name")
    new_state = select_project(state.root, name)
    print(f"Active project: {new_state.active_project}")
    return new_state


def _print_projects(state: WorkspaceState) -> None:
    if not state.projects:
        print("No projects.")
        return
    for name, record in sorted(state.projects.items()):
        active = "*" if name == state.active_project else " "
        print(f"{active} {name} -> {record.root}")


def _print_project(record: ProjectRecord) -> None:
    print(f"Name: {record.name}")
    print(f"Root: {record.root}")
    print(f"Template: {record.template}")
    print(f"URL: {record.url}")
    print(f"Formats: {','.join(record.output_formats)}")
    print(f"Output: {_output_dir(record)}")


def _paths(record: ProjectRecord) -> ArtifactPaths:
    return ArtifactPaths(Path(record.root))


def _output_dir(record: ProjectRecord) -> Path:
    if not record.out_dir:
        return _paths(record).output
    output = Path(record.out_dir)
    if output.is_absolute():
        return output
    return Path(record.root) / output


def _load_profile(path: str | Path) -> TemplateProfile | None:
    target = Path(path)
    if not target.exists():
        return None
    return load_model(target, TemplateProfile)


def _llm_client(credentials: RuntimeCredentials) -> OpenAICompatibleClient:
    return OpenAICompatibleClient(
        api_key=credentials.llm_api_key,
        base_url=credentials.llm_base_url,
        model=credentials.llm_model,
        timeout=120,
    )


def runtime_credentials_from_workspace(credentials: WorkspaceCredentials) -> RuntimeCredentials:
    return RuntimeCredentials(
        educoder_username=credentials.educoder_username,
        educoder_password=credentials.educoder_password,
        llm_api_key=credentials.llm_api_key,
        llm_base_url=credentials.llm_base_url,
        llm_model=credentials.llm_model,
    )


def _prompt(label: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    value = input(f"{label}{suffix}: ").strip()
    return value or default


def _prompt_required(label: str, default: str = "") -> str:
    while True:
        suffix = f" [{default}]" if default else ""
        value = input(f"{label}{suffix}: ").strip() or default
        if value:
            return value
        print(f"{label} is required.")


def _prompt_secret(label: str, existing: str = "", *, required: bool, allow_clear: bool) -> str:
    while True:
        suffix = f" [{existing}]" if existing else ""
        value = input(f"{label}{suffix}: ").strip()
        if allow_clear and value == "-":
            return ""
        if value:
            return value
        if existing:
            return existing
        if not required:
            return ""
        print(f"{label} is required.")


def _yes_no(label: str, default: bool) -> bool:
    prompt = "Y/n" if default else "y/N"
    value = input(f"{label} [{prompt}]: ").strip().lower()
    if not value:
        return default
    return value in {"y", "yes"}


def _prompt_int(label: str, default: int, *, minimum: int | None = None, maximum: int | None = None) -> int:
    while True:
        raw = input(f"{label} [{default}]: ").strip()
        if not raw:
            value = default
        else:
            try:
                value = int(raw)
            except ValueError:
                print(f"{label} must be an integer.")
                continue
        if minimum is not None and value < minimum:
            print(f"{label} must be >= {minimum}.")
            continue
        if maximum is not None and value > maximum:
            print(f"{label} must be <= {maximum}.")
            continue
        return value


__all__ = [
    "RuntimeCredentials",
    "export_existing_project",
    "generate_project",
    "initialize_project_files",
    "prompt_runtime_credentials",
    "run_tui",
    "runtime_credentials_from_workspace",
    "update_project_record",
]
