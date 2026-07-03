from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ArtifactPaths:
    root: Path

    @property
    def raw(self) -> Path:
        return self.root / "raw"

    @property
    def normalized(self) -> Path:
        return self.root / "normalized"

    @property
    def screenshots(self) -> Path:
        return self.root / "screenshots"

    @property
    def output(self) -> Path:
        return self.root / "output"

    @property
    def project_config(self) -> Path:
        return self.root / "project.json"

    @property
    def template_profile(self) -> Path:
        return self.normalized / "template_profile.json"

    @property
    def course(self) -> Path:
        return self.normalized / "course.json"

    @property
    def homeworks(self) -> Path:
        return self.normalized / "homeworks.json"

    @property
    def submissions(self) -> Path:
        return self.normalized / "submissions.json"

    @property
    def report_data(self) -> Path:
        return self.normalized / "report_data.json"

    @property
    def validation_report(self) -> Path:
        return self.output / "validation_report.json"

    def create(self) -> None:
        for item in [self.raw, self.normalized, self.screenshots, self.output]:
            item.mkdir(parents=True, exist_ok=True)


def artifacts(root: str | Path = "artifacts") -> ArtifactPaths:
    return ArtifactPaths(Path(root))
