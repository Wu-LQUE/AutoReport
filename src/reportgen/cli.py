from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from .docx.render import render_report_docx
from .docx.template import analyze_template
from .docx.validate import save_validation_report, validate_docx
from .educoder.collector import collect_educoder
from .educoder.urls import normalize_educoder_course_url
from .export import export_report, parse_formats
from .jsonio import load_model, read_json, save_model, write_json
from .llm import DEFAULT_BASE_URL, DEFAULT_MODEL, OpenAICompatibleClient, provider_preset_lines
from .models import ReportData, TemplateProfile
from .paths import artifacts
from .progress import ConsoleProgress, emit_progress
from .report_builder import build_report_data
from .section_writer import write_sections
from .tui import (
    RuntimeCredentials,
    export_existing_project,
    generate_project,
    initialize_project_files,
    run_tui,
)
from .workspace import (
    DEFAULT_WORKSPACE,
    WorkspaceState,
    create_project_record,
    normalize_project_name,
    select_project,
    update_workspace_credentials,
)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 2
    try:
        args.func(args)
    except Exception as exc:
        print(f"ERROR: {exc}")
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="reportgen", description="EduCoder experiment report generator")
    parser.add_argument("--artifacts", default="artifacts", help="Artifact root directory")
    parser.add_argument("--workspace", default=DEFAULT_WORKSPACE, help="Multi-project workspace directory")
    sub = parser.add_subparsers(dest="command")

    tui = sub.add_parser("tui", help="Start interactive project manager")
    tui.set_defaults(func=cmd_tui)

    llm_presets = sub.add_parser("llm-presets", help="Show OpenAI-compatible LLM provider examples")
    llm_presets.set_defaults(func=cmd_llm_presets)

    projects = sub.add_parser("projects", help="Manage report projects")
    project_sub = projects.add_subparsers(dest="project_command")

    projects_list = project_sub.add_parser("list", help="List projects")
    projects_list.set_defaults(func=cmd_projects_list)

    projects_config = project_sub.add_parser("config", help="Configure workspace credentials")
    projects_config.add_argument("--educoder-username", default=None)
    projects_config.add_argument("--educoder-password", default=None, help="Stored in workspace.json")
    projects_config.add_argument("--llm-api-key", default=None, help="Required; stored in workspace.json")
    projects_config.add_argument("--llm-base-url", default=None)
    projects_config.add_argument("--llm-model", default=None)
    projects_config.set_defaults(func=cmd_projects_config)

    projects_create = project_sub.add_parser("create", help="Create a report project")
    projects_create.add_argument("--name", required=True)
    projects_create.add_argument("--template", required=True)
    projects_create.add_argument("--url", required=True)
    projects_create.add_argument("--formats", default="docx")
    projects_create.add_argument("--out-dir", default="")
    projects_create.add_argument("--llm-api-key", default=None, help="Override saved LLM API key for DOCX template analysis")
    projects_create.add_argument("--llm-api-key-env", default="PPIO_API_KEY")
    projects_create.add_argument("--llm-base-url", default=None, help="Override workspace LLM base URL")
    projects_create.add_argument("--llm-model", default=None, help="Override workspace LLM model")
    projects_create.add_argument("--llm-timeout", type=int, default=120)
    projects_create.set_defaults(func=cmd_projects_create)

    projects_select = project_sub.add_parser("select", help="Select active project")
    projects_select.add_argument("name")
    projects_select.set_defaults(func=cmd_projects_select)

    projects_show = project_sub.add_parser("show", help="Show project details")
    projects_show.add_argument("name", nargs="?")
    projects_show.set_defaults(func=cmd_projects_show)

    projects_run = project_sub.add_parser("run", help="Collect, build, write, and export a project")
    projects_run.add_argument("name", nargs="?")
    projects_run.add_argument("--username", default=None)
    projects_run.add_argument("--password", default=None, help="Prefer --password-env or EDUCODER_PASSWORD")
    projects_run.add_argument("--password-env", default="EDUCODER_PASSWORD")
    projects_run.add_argument("--headed", action="store_true")
    projects_run.add_argument("--skip-collect", action="store_true")
    projects_run.add_argument("--formats", default=None)
    projects_run.add_argument("--llm-api-key", default=None, help="Override saved LLM API key")
    projects_run.add_argument("--llm-api-key-env", default="PPIO_API_KEY")
    projects_run.add_argument("--llm-base-url", default=None, help="Override workspace LLM base URL")
    projects_run.add_argument("--llm-model", default=None, help="Override workspace LLM model")
    projects_run.add_argument("--llm-workers", type=int, default=3, help="Parallel LLM requests for challenge sections")
    projects_run.add_argument("--refresh-fields", action="store_true")
    projects_run.add_argument("--pdf-timeout", type=int, default=180)
    projects_run.set_defaults(func=cmd_projects_run)

    projects_export = project_sub.add_parser("export", help="Export from an existing project report_data.json")
    projects_export.add_argument("name", nargs="?")
    projects_export.add_argument("--formats", default=None)
    projects_export.add_argument("--refresh-fields", action="store_true")
    projects_export.add_argument("--pdf-timeout", type=int, default=180)
    projects_export.set_defaults(func=cmd_projects_export)

    init = sub.add_parser("init", help="Initialize artifacts and project configuration")
    init.add_argument("--template", required=True, help="Teacher template, .docx or .pdf")
    init.add_argument("--url", required=True, help="EduCoder classroom homework URL")
    init.add_argument("--formats", default="docx", help="Comma-separated output formats: docx,tex,pdf")
    init.add_argument("--out-dir", default=None, help="Output directory, default artifacts/output")
    init.add_argument("--llm-api-key", default=None, help="Required for DOCX template semantic analysis")
    init.add_argument("--llm-api-key-env", default="PPIO_API_KEY")
    init.add_argument("--llm-base-url", default=DEFAULT_BASE_URL)
    init.add_argument("--llm-model", default=DEFAULT_MODEL)
    init.add_argument("--llm-timeout", type=int, default=120)
    init.set_defaults(func=cmd_init)

    analyze = sub.add_parser("analyze-template", help="Analyze a DOCX or PDF template")
    analyze.add_argument("--template", required=True)
    analyze.add_argument("--out", default=None)
    analyze.add_argument("--llm-api-key", default=None, help="Required for DOCX template semantic analysis")
    analyze.add_argument("--llm-api-key-env", default="PPIO_API_KEY")
    analyze.add_argument("--llm-base-url", default=DEFAULT_BASE_URL)
    analyze.add_argument("--llm-model", default=DEFAULT_MODEL)
    analyze.add_argument("--llm-timeout", type=int, default=120)
    analyze.set_defaults(func=cmd_analyze_template)

    collect = sub.add_parser("collect", help="Login and collect EduCoder homework list")
    collect.add_argument("--url", default=None)
    collect.add_argument("--username", default=None)
    collect.add_argument("--password", default=None, help="Prefer --password-env or EDUCODER_PASSWORD")
    collect.add_argument("--password-env", default="EDUCODER_PASSWORD")
    collect.add_argument("--headed", action="store_true", help="Show browser for login or captcha handling")
    collect.add_argument("--profile-dir", default=None, help="Browser profile directory for persisted login state")
    collect.set_defaults(func=cmd_collect)

    build_data = sub.add_parser("build-data", help="Build report_data.json from normalized data")
    build_data.add_argument("--out", default=None)
    build_data.set_defaults(func=cmd_build_data)

    write = sub.add_parser("write", help="Generate report section drafts")
    write.add_argument("--data", default=None)
    write.add_argument("--out", default=None)
    write.add_argument("--llm-api-key", default=None, help="Required unless --llm-api-key-env is set")
    write.add_argument("--llm-api-key-env", default="PPIO_API_KEY")
    write.add_argument("--llm-base-url", default=DEFAULT_BASE_URL)
    write.add_argument("--llm-model", default=DEFAULT_MODEL)
    write.add_argument("--llm-timeout", type=int, default=120)
    write.add_argument("--llm-workers", type=int, default=3, help="Parallel LLM requests for challenge sections")
    write.set_defaults(func=cmd_write)

    render = sub.add_parser("render", help="Render report output from report_data.json")
    render.add_argument("--template", default=None)
    render.add_argument("--data", default=None)
    render.add_argument("--out", default=None, help="Legacy single DOCX output path")
    render.add_argument("--formats", default="docx", help="Comma-separated output formats: docx,tex,pdf")
    render.add_argument("--out-dir", default=None, help="Output directory, default artifacts/output")
    render.add_argument("--refresh-fields", action="store_true", help="Refresh Word fields on Windows")
    render.add_argument("--pdf-timeout", type=int, default=180)
    render.set_defaults(func=cmd_render)

    export = sub.add_parser("export", help="Export DOCX/TEX/PDF from an existing report_data.json")
    export.add_argument("--data", default=None)
    export.add_argument("--template", default=None)
    export.add_argument("--formats", default="docx", help="Comma-separated output formats: docx,tex,pdf")
    export.add_argument("--out-dir", default=None, help="Output directory, default artifacts/output")
    export.add_argument("--refresh-fields", action="store_true", help="Refresh Word fields on Windows")
    export.add_argument("--pdf-timeout", type=int, default=180)
    export.set_defaults(func=cmd_export)

    check = sub.add_parser("check", help="Validate DOCX structure and evidence")
    check.add_argument("--docx", required=True)
    check.add_argument("--data", default=None)
    check.add_argument("--template-profile", default=None)
    check.add_argument("--out", default=None)
    check.set_defaults(func=cmd_check)

    run = sub.add_parser("run", help="Run init, collect, build-data, write, export, and DOCX validation")
    run.add_argument("--template", required=True)
    run.add_argument("--url", required=True)
    run.add_argument("--username", default=None)
    run.add_argument("--password-env", default="EDUCODER_PASSWORD")
    run.add_argument("--headed", action="store_true")
    run.add_argument("--profile-dir", default=None)
    run.add_argument("--skip-collect", action="store_true")
    run.add_argument("--llm-api-key", default=None, help="Required unless --llm-api-key-env is set")
    run.add_argument("--llm-api-key-env", default="PPIO_API_KEY")
    run.add_argument("--llm-base-url", default=DEFAULT_BASE_URL)
    run.add_argument("--llm-model", default=DEFAULT_MODEL)
    run.add_argument("--llm-timeout", type=int, default=120)
    run.add_argument("--llm-workers", type=int, default=3, help="Parallel LLM requests for challenge sections")
    run.add_argument("--refresh-fields", action="store_true", help="Refresh Word fields on Windows")
    run.add_argument("--formats", default="docx", help="Comma-separated output formats: docx,tex,pdf")
    run.add_argument("--out-dir", default=None, help="Output directory, default artifacts/output")
    run.add_argument("--out", default=None, help="Legacy single DOCX output path")
    run.add_argument("--pdf-timeout", type=int, default=180)
    run.set_defaults(func=cmd_run)

    return parser


def cmd_tui(args: argparse.Namespace) -> None:
    run_tui(args.workspace)


def cmd_llm_presets(args: argparse.Namespace) -> None:
    print("Supported LLM interface: OpenAI-compatible chat completions")
    print("You may enter either a provider base URL or the full /chat/completions URL.")
    print()
    for line in provider_preset_lines():
        print(line)
        print()


def cmd_projects_list(args: argparse.Namespace) -> None:
    state = WorkspaceState.load(args.workspace)
    if not state.projects:
        print("no projects")
        return
    for name, record in sorted(state.projects.items()):
        active = "*" if name == state.active_project else " "
        print(f"{active} {name}\t{record.root}\t{','.join(record.output_formats)}")


def cmd_projects_config(args: argparse.Namespace) -> None:
    state = WorkspaceState.load(args.workspace)
    has_updates = any(
        value is not None
        for value in (
            args.educoder_username,
            args.educoder_password,
            args.llm_api_key,
            args.llm_base_url,
            args.llm_model,
        )
    )
    if has_updates:
        educoder_username = args.educoder_username if args.educoder_username is not None else state.credentials.educoder_username
        educoder_password = args.educoder_password if args.educoder_password is not None else state.credentials.educoder_password
        llm_api_key = args.llm_api_key if args.llm_api_key is not None else state.credentials.llm_api_key
        llm_base_url = args.llm_base_url if args.llm_base_url is not None else state.credentials.llm_base_url
        llm_model = args.llm_model if args.llm_model is not None else state.credentials.llm_model
        _require_workspace_credentials(
            educoder_username=educoder_username,
            educoder_password=educoder_password,
            llm_api_key=llm_api_key,
            llm_base_url=llm_base_url,
            llm_model=llm_model,
        )
        update_workspace_credentials(
            state,
            educoder_username=educoder_username,
            educoder_password=educoder_password,
            llm_api_key=llm_api_key,
            llm_base_url=llm_base_url,
            llm_model=llm_model,
        )
        print(f"workspace config saved: {state.root / 'workspace.json'}")
    _print_workspace_credentials(state)


def cmd_projects_create(args: argparse.Namespace) -> None:
    formats = parse_formats(args.formats)
    project_name = normalize_project_name(args.name)
    state = WorkspaceState.load(args.workspace)
    if project_name in state.projects:
        raise ValueError(f"project already exists: {project_name}")
    llm_client = _template_llm_client_from_workspace_args(args, state, args.template)
    profile = analyze_template(args.template, llm_client=llm_client, require_llm=llm_client is not None)
    _state, record, paths = create_project_record(
        args.workspace,
        args.name,
        template=args.template,
        url=args.url,
        output_formats=formats,
        out_dir=args.out_dir,
    )
    initialize_project_files(
        record,
        paths,
        profile=profile,
    )
    print(f"created project: {record.name}")
    print(f"project root: {record.root}")


def cmd_projects_select(args: argparse.Namespace) -> None:
    state = select_project(args.workspace, args.name)
    print(f"active project: {state.active_project}")


def cmd_projects_show(args: argparse.Namespace) -> None:
    state = WorkspaceState.load(args.workspace)
    record = state.require_project(args.name)
    print(f"name: {record.name}")
    print(f"root: {record.root}")
    print(f"template: {record.template}")
    print(f"url: {record.url}")
    print(f"formats: {','.join(record.output_formats)}")
    print(f"out_dir: {record.out_dir or Path(record.root) / 'output'}")


def cmd_projects_run(args: argparse.Namespace) -> None:
    state = WorkspaceState.load(args.workspace)
    record = state.require_project(args.name)
    credentials = _runtime_credentials_from_project_args(args, state)
    generate_project(
        record,
        credentials,
        headed=args.headed,
        skip_collect=args.skip_collect,
        formats=parse_formats(args.formats) if args.formats else None,
        refresh_fields=args.refresh_fields,
        pdf_timeout=args.pdf_timeout,
        llm_workers=args.llm_workers,
    )


def cmd_projects_export(args: argparse.Namespace) -> None:
    state = WorkspaceState.load(args.workspace)
    record = state.require_project(args.name)
    export_existing_project(
        record,
        formats=parse_formats(args.formats) if args.formats else None,
        refresh_fields=args.refresh_fields,
        pdf_timeout=args.pdf_timeout,
    )


def cmd_init(args: argparse.Namespace) -> None:
    paths = artifacts(args.artifacts)
    paths.create()
    formats = parse_formats(args.formats)
    course_url = normalize_educoder_course_url(args.url)
    llm_client = _template_llm_client_from_args(args, args.template)
    profile = analyze_template(
        args.template,
        llm_client=llm_client,
        require_llm=llm_client is not None,
    )
    config: dict[str, Any] = {
        "template": args.template,
        "url": course_url,
        "output_formats": formats,
    }
    if args.out_dir:
        config["out_dir"] = args.out_dir
    write_json(paths.project_config, config)
    save_model(paths.template_profile, profile)
    print(f"initialized: {paths.root}")
    print(f"template profile: {paths.template_profile}")


def cmd_analyze_template(args: argparse.Namespace) -> None:
    paths = artifacts(args.artifacts)
    out = Path(args.out) if args.out else paths.template_profile
    llm_client = _template_llm_client_from_args(args, args.template)
    profile = analyze_template(
        args.template,
        llm_client=llm_client,
        require_llm=llm_client is not None,
    )
    save_model(out, profile)
    print(f"template profile written: {out}")
    if profile.warnings:
        print("warnings:")
        for warning in profile.warnings:
            print(f"- {warning}")


def cmd_collect(args: argparse.Namespace) -> None:
    config = _project_config(args.artifacts)
    url = normalize_educoder_course_url(args.url or config.get("url", ""))
    if not url:
        raise ValueError("missing URL; pass --url or run init first")
    password = args.password or os.environ.get(args.password_env, "")
    progress = ConsoleProgress()
    result = collect_educoder(
        course_url=url,
        artifact_root=args.artifacts,
        username=args.username or os.environ.get("EDUCODER_USERNAME"),
        password=password or None,
        headless=not args.headed,
        profile_dir=args.profile_dir,
        progress=progress,
    )
    print(f"collected homeworks: {result['homework_count']}")
    print(f"raw html: {result['raw_html']}")
    print(f"screenshot: {result['screenshot']}")


def cmd_build_data(args: argparse.Namespace) -> None:
    paths = artifacts(args.artifacts)
    out = Path(args.out) if args.out else paths.report_data
    report = build_report_data(args.artifacts, out)
    print(f"report data written: {out}")
    print(f"homeworks: {len(report.homeworks)}, submissions: {len(report.submissions)}")


def cmd_write(args: argparse.Namespace) -> None:
    paths = artifacts(args.artifacts)
    data_path = Path(args.data) if args.data else paths.report_data
    out = Path(args.out) if args.out else data_path
    report = load_model(data_path, ReportData)
    profile = _load_profile(paths.template_profile)
    llm_client = _llm_client_from_args(args)
    progress = ConsoleProgress()
    write_sections(
        report,
        profile.required_chapters if profile else None,
        llm_client=llm_client,
        progress=progress,
        llm_workers=args.llm_workers,
    )
    save_model(out, report)
    print(f"draft sections written: {out}")
    print(f"chapters: {len(report.chapters)}")


def cmd_render(args: argparse.Namespace) -> None:
    paths = artifacts(args.artifacts)
    config = _project_config(args.artifacts)
    data_path = Path(args.data) if args.data else paths.report_data
    report = load_model(data_path, ReportData)
    profile = _load_profile(paths.template_profile)
    template_path = _template_from_args(args, config)
    outputs = _export_with_legacy_out(args, report, profile, template_path, paths)
    _print_outputs(outputs)


def cmd_export(args: argparse.Namespace) -> None:
    paths = artifacts(args.artifacts)
    config = _project_config(args.artifacts)
    data_path = Path(args.data) if args.data else paths.report_data
    report = load_model(data_path, ReportData)
    profile = _load_profile(paths.template_profile)
    template_path = _template_from_args(args, config)
    outputs = export_report(
        report,
        profile,
        formats=parse_formats(args.formats),
        output_dir=_output_dir(args, paths, config),
        template_path=template_path,
        refresh_fields=args.refresh_fields,
        pdf_timeout=args.pdf_timeout,
    )
    _print_outputs(outputs)


def cmd_check(args: argparse.Namespace) -> None:
    paths = artifacts(args.artifacts)
    data_path = Path(args.data) if args.data else paths.report_data
    profile_path = Path(args.template_profile) if args.template_profile else paths.template_profile
    out = Path(args.out) if args.out else paths.validation_report
    report = validate_docx(args.docx, data_path, profile_path)
    save_validation_report(out, report)
    print(f"validation written: {out}")
    print(f"ok: {report.ok}, issues: {len(report.issues)}")


def cmd_run(args: argparse.Namespace) -> None:
    paths = artifacts(args.artifacts)
    args.url = normalize_educoder_course_url(args.url)
    cmd_init(args)
    progress = ConsoleProgress()
    if not args.skip_collect:
        password = os.environ.get(args.password_env, "")
        result = collect_educoder(
            course_url=args.url,
            artifact_root=args.artifacts,
            username=args.username or os.environ.get("EDUCODER_USERNAME"),
            password=password or None,
            headless=not args.headed,
            profile_dir=args.profile_dir,
            progress=progress,
        )
        print(f"collected homeworks: {result['homework_count']}")

    emit_progress(progress, "build", "Building report_data.json")
    report = build_report_data(args.artifacts, paths.report_data)
    profile = _load_profile(paths.template_profile)
    llm_client = _llm_client_from_args(args)
    write_sections(
        report,
        profile.required_chapters if profile else None,
        llm_client=llm_client,
        progress=progress,
        llm_workers=args.llm_workers,
    )
    save_model(paths.report_data, report)

    emit_progress(progress, "export", f"Exporting formats: {args.formats}")
    outputs = _export_with_legacy_out(args, report, profile, Path(args.template), paths)
    _print_outputs(outputs)
    if "docx" in outputs:
        validation = validate_docx(outputs["docx"], paths.report_data, paths.template_profile)
        save_validation_report(paths.validation_report, validation)
        print(f"validation ok: {validation.ok}")
    else:
        print("docx validation skipped: docx was not requested")


def _export_with_legacy_out(
    args: argparse.Namespace,
    report: ReportData,
    profile: TemplateProfile | None,
    template_path: Path | None,
    paths: Any,
) -> dict[str, Path]:
    formats = parse_formats(args.formats)
    legacy_out = getattr(args, "out", None)
    if legacy_out:
        if formats != ["docx"]:
            raise ValueError("--out only supports single DOCX output; use --out-dir for multi-format export")
        out = Path(legacy_out)
        render_report_docx(
            report,
            out,
            template_path=template_path if template_path and template_path.suffix.lower() == ".docx" else None,
            profile=profile,
            refresh_fields=args.refresh_fields,
        )
        return {"docx": out}

    config = _project_config(args.artifacts)
    return export_report(
        report,
        profile,
        formats=formats,
        output_dir=_output_dir(args, paths, config),
        template_path=template_path,
        refresh_fields=args.refresh_fields,
        pdf_timeout=getattr(args, "pdf_timeout", 180),
    )


def _print_outputs(outputs: dict[str, Path]) -> None:
    for fmt, path in outputs.items():
        print(f"{fmt} written: {path}")


def _print_workspace_credentials(state: WorkspaceState) -> None:
    credentials = state.credentials
    print(f"workspace: {state.root}")
    print(f"educoder_username: {credentials.educoder_username or '(empty)'}")
    print(f"educoder_password: {credentials.educoder_password or '(empty)'}")
    print(f"llm_api_key: {credentials.llm_api_key or '(empty)'}")
    print(f"llm_base_url: {credentials.llm_base_url}")
    print(f"llm_model: {credentials.llm_model}")


def _template_from_args(args: argparse.Namespace, config: dict[str, Any]) -> Path | None:
    value = getattr(args, "template", None) or config.get("template")
    return Path(value) if value else None


def _output_dir(args: argparse.Namespace, paths: Any, config: dict[str, Any]) -> Path:
    value = getattr(args, "out_dir", None) or config.get("out_dir")
    return Path(value) if value else paths.output


def _project_config(artifact_root: str | Path) -> dict[str, Any]:
    return read_json(artifacts(artifact_root).project_config, default={}) or {}


def _load_profile(path: str | Path) -> TemplateProfile | None:
    target = Path(path)
    if not target.exists():
        return None
    return load_model(target, TemplateProfile)


def _template_llm_client_from_args(args: argparse.Namespace, template_path: str | Path) -> OpenAICompatibleClient | None:
    if Path(template_path).suffix.lower() != ".docx":
        return None
    return _llm_client_from_args(args)


def _template_llm_client_from_workspace_args(
    args: argparse.Namespace,
    state: WorkspaceState,
    template_path: str | Path,
) -> OpenAICompatibleClient | None:
    if Path(template_path).suffix.lower() != ".docx":
        return None
    saved = state.credentials
    api_key = args.llm_api_key or os.environ.get(args.llm_api_key_env, "") or saved.llm_api_key
    base_url = args.llm_base_url or saved.llm_base_url
    model = args.llm_model or saved.llm_model
    _require_llm_credentials(api_key=api_key, base_url=base_url, model=model)
    return OpenAICompatibleClient(
        api_key=api_key,
        base_url=base_url,
        model=model,
        timeout=args.llm_timeout,
    )


def _llm_client_from_args(args: argparse.Namespace) -> OpenAICompatibleClient:
    api_key = getattr(args, "llm_api_key", None) or os.environ.get(args.llm_api_key_env, "")
    _require_llm_credentials(api_key=api_key, base_url=args.llm_base_url, model=args.llm_model)
    return OpenAICompatibleClient(
        api_key=api_key,
        base_url=args.llm_base_url,
        model=args.llm_model,
        timeout=args.llm_timeout,
    )


def _require_llm_credentials(*, api_key: str, base_url: str, model: str) -> None:
    missing = []
    if not base_url:
        missing.append("LLM base URL")
    if not model:
        missing.append("LLM model")
    if not api_key:
        missing.append("LLM API key")
    if missing:
        raise ValueError("missing required LLM configuration: " + ", ".join(missing))


def _runtime_credentials_from_project_args(args: argparse.Namespace, state: WorkspaceState) -> RuntimeCredentials:
    saved = state.credentials
    username = args.username or os.environ.get("EDUCODER_USERNAME", "") or saved.educoder_username
    password = args.password or os.environ.get(args.password_env, "") or saved.educoder_password
    if not username:
        raise ValueError("projects run requires --username, EDUCODER_USERNAME, or saved workspace credentials")
    if not password:
        raise ValueError(
            f"projects run requires --password, environment variable {args.password_env}, "
            "or saved workspace credentials"
        )

    llm_api_key = args.llm_api_key or os.environ.get(args.llm_api_key_env, "") or saved.llm_api_key
    llm_base_url = args.llm_base_url or saved.llm_base_url
    llm_model = args.llm_model or saved.llm_model
    _require_workspace_credentials(
        educoder_username=username,
        educoder_password=password,
        llm_api_key=llm_api_key,
        llm_base_url=llm_base_url,
        llm_model=llm_model,
    )

    return RuntimeCredentials(
        educoder_username=username,
        educoder_password=password,
        llm_api_key=llm_api_key,
        llm_base_url=llm_base_url,
        llm_model=llm_model,
    )


def _require_workspace_credentials(
    *,
    educoder_username: str,
    educoder_password: str,
    llm_api_key: str,
    llm_base_url: str,
    llm_model: str,
) -> None:
    missing = []
    if not educoder_username:
        missing.append("EduCoder username")
    if not educoder_password:
        missing.append("EduCoder password")
    if not llm_base_url:
        missing.append("LLM base URL")
    if not llm_model:
        missing.append("LLM model")
    if not llm_api_key:
        missing.append("LLM API key")
    if missing:
        raise ValueError("missing required configuration: " + ", ".join(missing))
