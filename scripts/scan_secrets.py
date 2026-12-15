# looks for secrets before they can reach github
# it learns the real secret values from the git ignored env files and from the aws settings of this machine
# and then looks for those exact values and for the shape of well known keys
# it never prints a value and only a label and a place so its own output is safe to share
# usage: scan_secrets.py --staged | --tree | --history | --all | --install-hook
#   staged is what the next commit would add and the git hook runs it
#   tree is every file git tracks or could track and history is every commit on every branch and tag
import os
import re
import subprocess
import sys
from configparser import ConfigParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# env files that hold real values and they are all git ignored
ENV_FILES = [ROOT / "backend" / ".env", ROOT / "infra" / ".env", *sorted((ROOT / "infra" / "mcp").glob("*.env"))]
# keys whose values are addresses or switches and not secrets
SKIP_KEY = re.compile(r"(URL|HOST|PORT|USER|NAME|REGION|MODE|ENABLED|MODEL|SECONDS|MINUTES|HOURS|FILE|DB$)", re.I)
# the shapes of well known secrets
PATTERNS = {
    "aws access key id": re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"),
    "aws secret in text": re.compile(r"aws_secret_access_key\s*[=:]\s*\S{20,}", re.I),
    "private key block": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "langfuse key": re.compile(r"\b(pk|sk)-lf-[0-9a-f-]{20,}\b"),
    "github token": re.compile(r"\b(ghp|gho|ghs|github_pat)_[A-Za-z0-9_]{30,}\b"),
    "slack token": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    "bearer token in code": re.compile(r"Bearer\s+[A-Za-z0-9._-]{30,}"),
}
# files that must never be committed whatever they hold
FORBIDDEN_NAME = re.compile(r"(^|/)(\.env|[^/]+\.env|[^/]+\.pem|[^/]+\.key|credentials|id_rsa[^/]*|\.mcp_servers\.pids|chat_switched_off\.flag)$")
ALLOWED_NAME = re.compile(r"\.env\.example$")
# a test file may hold a fake key on purpose
SELF = "scripts/scan_secrets.py"


def run(*args: str) -> str:
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace").stdout


# the real secret values with a label that is safe to print
def learn_secrets() -> dict[str, str]:
    found: dict[str, str] = {}
    for path in ENV_FILES:
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            key, sep, value = line.partition("=")
            value = value.strip().strip("'\"")
            if sep and len(value) >= 8 and not value.startswith("http") and not SKIP_KEY.search(key):
                found[f"{path.relative_to(ROOT).as_posix()} {key.strip()}"] = value
    for key in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        if len(os.environ.get(key, "")) >= 8:
            found[f"environment {key}"] = os.environ[key]
    credentials = Path.home() / ".aws" / "credentials"
    if credentials.exists():
        parser = ConfigParser()
        parser.read(credentials, encoding="utf-8")
        for section in parser.sections():
            for key in ("aws_access_key_id", "aws_secret_access_key", "aws_session_token"):
                if len(parser.get(section, key, fallback="")) >= 8:
                    found[f"~/.aws/credentials [{section}] {key}"] = parser.get(section, key)
    # a middle line of each private key file is enough to find a copy of it
    for pem in [*(ROOT / "backend" / "keys").glob("*.pem"), *(ROOT / "infra" / "mcp").glob("*.pem")]:
        if "PRIVATE" in pem.read_text(errors="replace"):
            lines = [l.strip() for l in pem.read_text(errors="replace").splitlines() if l and not l.startswith("-----")]
            if lines:
                found[f"{pem.relative_to(ROOT).as_posix()} body"] = lines[len(lines) // 2]
    return found


# the labels of every secret and pattern that this text contains
def hits_in(text: str, secrets: dict[str, str]) -> list[str]:
    labels = [label for label, value in secrets.items() if value in text]
    labels += [name for name, pattern in PATTERNS.items() if pattern.search(text)]
    return labels


def scan_names(paths: list[str]) -> list[str]:
    return [f"{p}: a file that must never be committed" for p in paths if FORBIDDEN_NAME.search(p) and not ALLOWED_NAME.search(p)]


# what the next commit would add
def scan_staged(secrets: dict[str, str]) -> list[str]:
    problems = scan_names(run("git", "diff", "--cached", "--name-only", "--diff-filter=ACMR").split())
    path = ""
    for line in run("git", "diff", "--cached", "-U0", "--no-color").splitlines():
        if line.startswith("+++ b/"):
            path = line[6:]
        elif line.startswith("+") and not line.startswith("+++") and path != SELF:
            problems += [f"{path}: contains {label}" for label in hits_in(line, secrets)]
    return sorted(set(problems))


# every file git tracks and every file it could pick up because it is not ignored
def scan_tree(secrets: dict[str, str]) -> list[str]:
    paths = [p for p in run("git", "ls-files", "-co", "--exclude-standard").splitlines() if p]
    problems = scan_names(paths)
    for rel in paths:
        file = ROOT / rel
        if rel == SELF or not file.is_file() or file.stat().st_size > 5_000_000:
            continue
        try:
            text = file.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        problems += [f"{rel}: contains {label}" for label in hits_in(text, secrets)]
    return sorted(set(problems))


# every commit on every branch and tag and the commit and file of each hit
def scan_history(secrets: dict[str, str]) -> list[str]:
    problems: set[str] = set()
    process = subprocess.Popen(["git", "log", "--all", "-p", "--no-color", "--format=@@%h"], cwd=ROOT, stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    commit = path = ""
    for line in process.stdout:
        if line.startswith("@@"):
            commit = line[2:].strip()
        elif line.startswith("+++ b/"):
            path = line[6:].strip()
            if FORBIDDEN_NAME.search(path) and not ALLOWED_NAME.search(path):
                problems.add(f"commit {commit} {path}: a file that must never be committed")
        elif line.startswith(("+", "-")) and not line.startswith(("+++", "---")) and path != SELF:
            for label in hits_in(line, secrets):
                problems.add(f"commit {commit} {path}: contains {label}")
    process.wait()
    return sorted(problems)


# makes git run the staged scan before every commit
def install_hook() -> None:
    hook = ROOT / ".git" / "hooks" / "pre-commit"
    python = "$ROOT/.venv/Scripts/python.exe"
    hook.write_text(f'#!/bin/sh\nROOT="$(git rev-parse --show-toplevel)"\nexec "{python}" "$ROOT/scripts/scan_secrets.py" --staged\n', encoding="utf-8", newline="\n")
    print(f"installed {hook.relative_to(ROOT).as_posix()}")


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "--all"
    if mode == "--install-hook":
        install_hook()
        return 0
    secrets = learn_secrets()
    print(f"looking for {len(secrets)} real secret values and {len(PATTERNS)} key shapes")
    problems: list[str] = []
    if mode in ("--staged", "--all"):
        problems += [f"[staged] {p}" for p in scan_staged(secrets)]
    if mode in ("--tree", "--all"):
        problems += [f"[tree] {p}" for p in scan_tree(secrets)]
    if mode in ("--history", "--all"):
        problems += [f"[history] {p}" for p in scan_history(secrets)]
    for problem in problems:
        print("FOUND", problem)
    print("clean" if not problems else f"{len(problems)} problems, do not commit or push")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
