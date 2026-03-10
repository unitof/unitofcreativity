#!/usr/bin/env python3
from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


BACKUP_ROOT = Path(
    os.environ.get(
        "UOC_BACKUP_ROOT",
        "/Users/jacob/NOSYNC/backup_full_auto_2026-03-08_00-00-01 (codex)",
    )
)
REPO_ROOT = Path(__file__).resolve().parents[1]
SITE_ROOT = REPO_ROOT / "site"
EVIDENCE_ROOT = REPO_ROOT / "evidence"
ARCHIVE_TAR = BACKUP_ROOT / "backup-5.26.2009_18-36-18_unitofcr.tar.gz"
ARCHIVE_HOMEDIR_MEMBER = "backup-5.26.2009_18-36-18_unitofcr/homedir.tar"
ARCHIVE_FTP_LOG_MEMBER = "backup-5.26.2009_18-36-18_unitofcr/logs/ftp.unitofcreativity.com-ftp_log"
ARCHIVE_ACCESS_LOG_MEMBER = "backup-5.26.2009_18-36-18_unitofcr/logs/unitofcreativity.com"
CURRENT_PUBLIC_HTML = BACKUP_ROOT / "public_html"

ROOT_ALLOWED_DIRS = {"css", "images", "includes"}
ROOT_EVIDENCE_ONLY = {
    "sandbox-index.php": BACKUP_ROOT / "public_html/sandbox/index.php",
    "seecrit-index.php": BACKUP_ROOT / "public_html/seecrit/index.php",
    "account-root-index.php": BACKUP_ROOT / "index.php",
}
CURRENT_LOG_EXCERPTS = [
    BACKUP_ROOT / "logs/unitofcreativity.com-Dec-2022.gz",
    BACKUP_ROOT / "logs/unitofcreativity.com-Jan-2023.gz",
]


@dataclass(frozen=True)
class FileRecord:
    relpath: str
    source_path: Path
    sha256: str
    size: int
    mtime_epoch: int
    mtime_iso: str
    logical_project: str
    include_in_site: bool
    evidence_class: str
    source: str


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def dt_from_epoch(epoch: int) -> datetime:
    return datetime.fromtimestamp(epoch).astimezone()


def iso_from_epoch(epoch: int) -> str:
    return dt_from_epoch(epoch).isoformat(timespec="seconds")


def run(cmd: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> None:
    subprocess.run(cmd, cwd=cwd, env=env, check=True)


def commit_env(date_iso: str, name: str, email: str) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "GIT_AUTHOR_DATE": date_iso,
            "GIT_COMMITTER_DATE": date_iso,
            "GIT_AUTHOR_NAME": name,
            "GIT_AUTHOR_EMAIL": email,
            "GIT_COMMITTER_NAME": name,
            "GIT_COMMITTER_EMAIL": email,
        }
    )
    return env


def message(summary: str, date_iso: str, confidence: str, evidence_lines: list[str]) -> str:
    lines = [
        f"Reconstructed commit: {summary}",
        "",
        "Evidence for reconstruction date:",
        f"- Date: {date_iso}",
        f"- Confidence: {confidence}",
    ]
    lines.extend(f"- {line}" for line in evidence_lines)
    return "\n".join(lines)


def current_site_paths() -> list[Path]:
    results: list[Path] = []
    for child in sorted(CURRENT_PUBLIC_HTML.iterdir(), key=lambda item: item.name):
        if child.name in ROOT_ALLOWED_DIRS and child.is_dir():
            for file_path in sorted(child.rglob("*")):
                if file_path.is_file():
                    results.append(file_path)
            continue
        if child.is_dir():
            continue
        if child.name in {".DS_Store", ".ftpquota", ".apdisk", "error_log"}:
            continue
        results.append(child)
    return results


def archive_scope(relpath: str) -> bool:
    path = Path(relpath)
    if len(path.parts) == 1:
        return True
    return path.parts[0] in ROOT_ALLOWED_DIRS


def read_archive_snapshot() -> dict[str, bytes]:
    with tarfile.open(ARCHIVE_TAR, "r:gz") as outer:
        homedir_member = outer.extractfile(ARCHIVE_HOMEDIR_MEMBER)
        if homedir_member is None:
            raise RuntimeError("Could not read homedir.tar from archive")
        inner_bytes = homedir_member.read()
    snapshot: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(inner_bytes), mode="r:") as inner:
        for member in inner.getmembers():
            if not member.isfile():
                continue
            name = member.name
            if not name.startswith("./public_html/"):
                continue
            relpath = name.removeprefix("./public_html/")
            if not archive_scope(relpath):
                continue
            extracted = inner.extractfile(member)
            if extracted is None:
                continue
            snapshot[relpath] = extracted.read()
    return snapshot


def extract_outer_member(member_name: str) -> bytes:
    with tarfile.open(ARCHIVE_TAR, "r:gz") as outer:
        extracted = outer.extractfile(member_name)
        if extracted is None:
            raise RuntimeError(f"Missing archive member: {member_name}")
        return extracted.read()


def logical_project(relpath: str) -> str:
    first = Path(relpath).parts[0]
    if first in ROOT_ALLOWED_DIRS:
        return "root"
    return "root"


def write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def copy_file(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)


def build_current_records() -> dict[str, FileRecord]:
    records: dict[str, FileRecord] = {}
    for path in current_site_paths():
        relpath = path.relative_to(CURRENT_PUBLIC_HTML).as_posix()
        stat = path.stat()
        epoch = int(stat.st_mtime)
        records[relpath] = FileRecord(
            relpath=relpath,
            source_path=path,
            sha256=sha256_file(path),
            size=stat.st_size,
            mtime_epoch=epoch,
            mtime_iso=iso_from_epoch(epoch),
            logical_project=logical_project(relpath),
            include_in_site=True,
            evidence_class="estimated-mtime",
            source="current-backup",
        )
    return records


def build_archive_records(snapshot: dict[str, bytes]) -> dict[str, FileRecord]:
    records: dict[str, FileRecord] = {}
    archive_epoch = int(datetime(2009, 5, 26, 18, 5, 19).timestamp())
    for relpath, data in snapshot.items():
        path = EVIDENCE_ROOT / "archive-2009-public_html" / relpath
        records[relpath] = FileRecord(
            relpath=relpath,
            source_path=path,
            sha256=sha256_bytes(data),
            size=len(data),
            mtime_epoch=archive_epoch,
            mtime_iso="2009-05-26T18:05:19-05:00",
            logical_project=logical_project(relpath),
            include_in_site=True,
            evidence_class="known-archive",
            source="archive-2009",
        )
    return records


def make_commit_plan(
    archive_records: dict[str, FileRecord], current_records: dict[str, FileRecord]
) -> list[dict[str, object]]:
    unchanged = {
        relpath
        for relpath in archive_records.keys() & current_records.keys()
        if archive_records[relpath].sha256 == current_records[relpath].sha256
    }
    removals = sorted(relpath for relpath in archive_records.keys() - current_records.keys())
    additions_by_day: dict[str, list[str]] = defaultdict(list)

    for relpath, record in current_records.items():
        if relpath in unchanged:
            continue
        day = record.mtime_iso[:10]
        additions_by_day[day].append(relpath)

    plan: list[dict[str, object]] = [
        {
            "id": "launch-2009-05-26",
            "date": "2009-05-26T18:05:19-05:00",
            "confidence": "known",
            "summary": "launch site snapshot",
            "evidence_lines": [
                "2009 cPanel backup contains the archived public_html tree.",
                "2009 FTP log records the google verification file and blogo upload on launch day.",
                "2009 access log shows the site serving that static index.htm homepage on May 26, 2009.",
            ],
            "add": sorted(archive_records.keys()),
            "remove": [],
        }
    ]

    notes = {
        "2010-04-06": (
            "estimated-mtime",
            "add winter animation script",
            [
                "Current root file snowstorm.js carries a preserved mtime of 2010-04-06 19:04:22.",
                "No stronger deploy log survives for this change.",
            ],
        ),
        "2010-05-12": (
            "estimated-mtime",
            "add root favicon",
            [
                "Current root favicon.ico carries a preserved mtime of 2010-05-12 16:48:38.",
                "No stronger deploy log survives for this change.",
            ],
        ),
        "2010-06-13": (
            "estimated-mtime",
            "add Towel Day landing page",
            [
                "Current towelday2010 file carries a preserved mtime of 2010-06-13 21:21:02.",
                "No stronger deploy log survives for this change.",
            ],
        ),
        "2010-10-05": (
            "estimated-mtime",
            "add apple-touch icon",
            [
                "Current apple-touch-icon.png carries a preserved mtime of 2010-10-05 21:43:49.",
                "No stronger deploy log survives for this change.",
            ],
        ),
        "2011-01-02": (
            "estimated-mtime",
            "add beta signup and mobile sharing assets",
            [
                "Current betasignup.php, images/touch.png, and images/thumby.png share preserved mtimes on 2011-01-02.",
                "The nearby sandbox prototype dates support this as early homepage redesign work.",
            ],
        ),
        "2011-01-11": (
            "estimated-mtime",
            "add root homepage asset bundle",
            [
                "Current css/, images/logo/, images/favicon.ico, and includes/gacode.php carry preserved mtimes on 2011-01-11.",
                "Sandbox and seecrit prototypes preserved in evidence show the same design family shortly before root deployment.",
            ],
        ),
        "2012-01-17": (
            "estimated-mtime",
            "add SOPA blackout assets",
            [
                "css/badsopa.css and images/logo/sopalogo.png carry preserved mtimes on 2012-01-17.",
                "The account-root blackout index.php is preserved in evidence as a sibling checkpoint from the same event.",
            ],
        ),
        "2012-05-26": (
            "estimated-mtime",
            "deploy PHP homepage and archive blackout page",
            [
                "Current public_html/index.php and public_html/sopa.php carry preserved mtimes on 2012-05-26.",
                "This is also the estimated replacement point for the archive-only index.htm and images/blogo.png files.",
            ],
        ),
        "2013-08-20": (
            "estimated-mtime",
            "add robots rules",
            [
                "Current robots.txt carries a preserved mtime of 2013-08-20 11:40:43.",
                "No stronger deploy log survives for this change.",
            ],
        ),
        "2023-01-07": (
            "estimated-mtime",
            "add redirect and host normalization rules",
            [
                "Current .htaccess carries a preserved mtime of 2023-01-07 16:01:54.",
                "December 2022 and January 2023 access logs show redirect behavior consistent with the current rewrite rules.",
            ],
        ),
    }

    for day in sorted(additions_by_day):
        confidence, summary, evidence_lines = notes[day]
        day_records = [current_records[path] for path in additions_by_day[day]]
        commit_epoch = min(record.mtime_epoch for record in day_records)
        commit = {
            "id": f"{day}-{summary.replace(' ', '-')}",
            "date": iso_from_epoch(commit_epoch),
            "confidence": confidence,
            "summary": summary,
            "evidence_lines": evidence_lines,
            "add": sorted(additions_by_day[day]),
            "remove": [],
        }
        if day == "2012-05-26":
            commit["remove"] = removals
        plan.append(commit)

    return plan


def materialize_evidence(snapshot: dict[str, bytes], commit_plan: list[dict[str, object]]) -> None:
    if EVIDENCE_ROOT.exists():
        shutil.rmtree(EVIDENCE_ROOT)
    EVIDENCE_ROOT.mkdir(parents=True, exist_ok=True)

    archive_copy = EVIDENCE_ROOT / "archive" / ARCHIVE_TAR.name
    copy_file(ARCHIVE_TAR, archive_copy)

    extracted_root = EVIDENCE_ROOT / "archive-2009-public_html"
    for relpath, data in snapshot.items():
        write_bytes(extracted_root / relpath, data)

    write_bytes(EVIDENCE_ROOT / "logs" / "2009-launch-ftp.log", extract_outer_member(ARCHIVE_FTP_LOG_MEMBER))
    write_bytes(
        EVIDENCE_ROOT / "logs" / "2009-launch-access.log",
        extract_outer_member(ARCHIVE_ACCESS_LOG_MEMBER),
    )

    excerpts: list[str] = []
    for gz_path in CURRENT_LOG_EXCERPTS:
        excerpts.append(f"== {gz_path.name} ==")
        with gzip.open(gz_path, "rt", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if any(token in line for token in ('"GET / HTTP/1.1"', '/css/home.css', '/images/logo/homelogo.png', '/robots.txt')):
                    excerpts.append(line.rstrip())
        excerpts.append("")
    write_text(EVIDENCE_ROOT / "logs" / "root-2022-2023-access-excerpts.txt", "\n".join(excerpts).strip() + "\n")

    for name, src in ROOT_EVIDENCE_ONLY.items():
        dest = EVIDENCE_ROOT / "prototypes" / name
        copy_file(src, dest)

    sources_md = [
        "# Root Site Reconstruction Evidence",
        "",
        "- Scope: root homepage/docroot files only. Other projects under public_html are intentionally deferred.",
        "- Nested repos: none found in this backup.",
        "- Launch snapshot source: 2009 cPanel backup plus archived FTP/access logs.",
        "- Prototype checkpoints: sandbox/index.php, seecrit/index.php, and the account-root SOPA blackout index.php.",
        "",
        "## Commit anchors",
    ]
    for commit in commit_plan:
        sources_md.append(f"- `{commit['date']}`: {commit['summary']} ({commit['confidence']})")
    write_text(EVIDENCE_ROOT / "sources.md", "\n".join(sources_md) + "\n")

    timeline_md = [
        "# Root Homepage Timeline",
        "",
        "This reconstruction is intentionally limited to the root unitofcreativity.com homepage and its shared assets.",
        "",
    ]
    for commit in commit_plan:
        timeline_md.append(f"## {commit['date']} - {commit['summary']}")
        timeline_md.append("")
        for line in commit["evidence_lines"]:
            timeline_md.append(f"- {line}")
        timeline_md.append("")
    write_text(EVIDENCE_ROOT / "timeline.md", "\n".join(timeline_md))


def write_files_csv(
    archive_records: dict[str, FileRecord], current_records: dict[str, FileRecord]
) -> None:
    evidence_files: list[tuple[str, Path]] = [
        ("evidence/archive/" + ARCHIVE_TAR.name, EVIDENCE_ROOT / "archive" / ARCHIVE_TAR.name),
        ("evidence/logs/2009-launch-ftp.log", EVIDENCE_ROOT / "logs" / "2009-launch-ftp.log"),
        ("evidence/logs/2009-launch-access.log", EVIDENCE_ROOT / "logs" / "2009-launch-access.log"),
        (
            "evidence/logs/root-2022-2023-access-excerpts.txt",
            EVIDENCE_ROOT / "logs" / "root-2022-2023-access-excerpts.txt",
        ),
        ("evidence/prototypes/sandbox-index.php", EVIDENCE_ROOT / "prototypes" / "sandbox-index.php"),
        ("evidence/prototypes/seecrit-index.php", EVIDENCE_ROOT / "prototypes" / "seecrit-index.php"),
        (
            "evidence/prototypes/account-root-index.php",
            EVIDENCE_ROOT / "prototypes" / "account-root-index.php",
        ),
    ]
    out_path = EVIDENCE_ROOT / "files.csv"
    with out_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "path",
                "sha256",
                "size",
                "mtime",
                "source",
                "logical_project",
                "include_in_site",
                "evidence_class",
            ]
        )
        for record in sorted(archive_records.values(), key=lambda item: item.relpath):
            writer.writerow(
                [
                    record.relpath,
                    record.sha256,
                    record.size,
                    record.mtime_iso,
                    record.source,
                    record.logical_project,
                    str(record.include_in_site).lower(),
                    record.evidence_class,
                ]
            )
        for record in sorted(current_records.values(), key=lambda item: item.relpath):
            writer.writerow(
                [
                    record.relpath,
                    record.sha256,
                    record.size,
                    record.mtime_iso,
                    record.source,
                    record.logical_project,
                    str(record.include_in_site).lower(),
                    record.evidence_class,
                ]
            )
        for relpath, file_path in evidence_files:
            if not file_path.exists():
                continue
            stat = file_path.stat()
            writer.writerow(
                [
                    relpath,
                    sha256_file(file_path),
                    stat.st_size,
                    iso_from_epoch(int(stat.st_mtime)),
                    "evidence-bundle",
                    "evidence",
                    "false",
                    "known-reference",
                ]
            )


def write_commit_plan(commit_plan: list[dict[str, object]]) -> None:
    payload = {
        "scope": "root-site-only",
        "site_root": "site/",
        "notes": "JSON payload stored in a .yml file so it remains valid YAML 1.2.",
        "commits": commit_plan,
    }
    write_text(EVIDENCE_ROOT / "commit-plan.yml", json.dumps(payload, indent=2, sort_keys=False) + "\n")


def read_source_bytes(
    relpath: str,
    snapshot: dict[str, bytes],
    current_records: dict[str, FileRecord],
    *,
    prefer_archive: bool = False,
) -> bytes:
    if prefer_archive and relpath in snapshot:
        return snapshot[relpath]
    if relpath in current_records:
        return current_records[relpath].source_path.read_bytes()
    return snapshot[relpath]


def clean_site_dir() -> None:
    if SITE_ROOT.exists():
        shutil.rmtree(SITE_ROOT)
    SITE_ROOT.mkdir(parents=True, exist_ok=True)


def write_site_file(relpath: str, data: bytes) -> None:
    target = SITE_ROOT / relpath
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)


def build_readme() -> None:
    text = """# unitofcreativity.com Reconstruction

This repo reconstructs the root `unitofcreativity.com` homepage history from a backup snapshot.

- `site/` contains the deployable root-site tree.
- `evidence/` contains the archive snapshot, prototype checkpoints, log excerpts, manifests, and replay plan.
- Scope is intentionally limited to the root homepage and shared assets. Other projects under `public_html` are deferred.
"""
    write_text(REPO_ROOT / "README.md", text)


def replay_history(
    commit_plan: list[dict[str, object]],
    snapshot: dict[str, bytes],
    current_records: dict[str, FileRecord],
) -> None:
    author_name = subprocess.check_output(["git", "config", "--get", "user.name"], text=True).strip()
    author_email = subprocess.check_output(["git", "config", "--get", "user.email"], text=True).strip()

    status = subprocess.run(
        ["git", "rev-parse", "--verify", "HEAD"],
        cwd=REPO_ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if status.returncode == 0:
        raise RuntimeError("Refusing to replay into a non-empty repository.")
    clean_site_dir()

    for commit in commit_plan:
        prefer_archive = str(commit["id"]) == "launch-2009-05-26"
        for relpath in commit["add"]:
            write_site_file(
                relpath,
                read_source_bytes(relpath, snapshot, current_records, prefer_archive=prefer_archive),
            )
        for relpath in commit["remove"]:
            target = SITE_ROOT / relpath
            if target.exists():
                target.unlink()
        run(["git", "add", "-A", "site"], cwd=REPO_ROOT)
        env = commit_env(str(commit["date"]), author_name, author_email)
        run(
            [
                "git",
                "commit",
                "-m",
                message(
                    str(commit["summary"]),
                    str(commit["date"]),
                    str(commit["confidence"]),
                    list(commit["evidence_lines"]),
                ),
            ],
            cwd=REPO_ROOT,
            env=env,
        )

    build_readme()
    run(["git", "add", "README.md", "evidence", "scripts", ".gitignore"], cwd=REPO_ROOT)
    final_date = datetime.now().astimezone().isoformat(timespec="seconds")
    env = commit_env(final_date, author_name, author_email)
    run(
        [
            "git",
            "cic",
            "-m",
            message(
                "add reconstruction evidence and replay tooling",
                final_date,
                "known-current-reconstruction",
                [
                    "This non-historical commit bundles the replay script, manifests, and copied evidence used to generate the earlier reconstructed history.",
                    "Historical site commits above are attributed to the preserved backup content and dated evidence.",
                ],
            ),
        ],
        cwd=REPO_ROOT,
        env=env,
    )


def verify_head(current_records: dict[str, FileRecord]) -> None:
    expected = sorted(current_records.keys())
    actual = sorted(
        path.relative_to(SITE_ROOT).as_posix()
        for path in SITE_ROOT.rglob("*")
        if path.is_file()
    )
    if expected != actual:
        missing = sorted(set(expected) - set(actual))
        extra = sorted(set(actual) - set(expected))
        raise RuntimeError(f"HEAD site tree mismatch. missing={missing[:10]} extra={extra[:10]}")

    for relpath, record in current_records.items():
        rebuilt = SITE_ROOT / relpath
        if sha256_file(rebuilt) != record.sha256:
            raise RuntimeError(f"Hash mismatch for {relpath}")


def main() -> None:
    if not ARCHIVE_TAR.exists():
        raise RuntimeError(f"Missing archive tarball: {ARCHIVE_TAR}")
    if not CURRENT_PUBLIC_HTML.exists():
        raise RuntimeError(f"Missing public_html tree: {CURRENT_PUBLIC_HTML}")

    snapshot = read_archive_snapshot()
    current_records = build_current_records()
    archive_records = build_archive_records(snapshot)
    commit_plan = make_commit_plan(archive_records, current_records)
    materialize_evidence(snapshot, commit_plan)
    write_files_csv(archive_records, current_records)
    write_commit_plan(commit_plan)
    replay_history(commit_plan, snapshot, current_records)
    verify_head(current_records)


if __name__ == "__main__":
    main()
