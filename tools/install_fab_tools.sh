#!/usr/bin/env bash
# Install or verify pinned fabrication tools (PrusaSlicer and Blender) listed in
# fabrication/tools.lock.json. Defaults to Ubuntu 24.04 exact apt pins.
#
# Usage:
#   bash tools/install_fab_tools.sh [--slicer-only | --blender-only] [--profile PROFILE] [--dry-run | --check]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
LOCK_FILE="${REPO_ROOT}/fabrication/tools.lock.json"

PROFILE=""
MODE="install"
TOOL_LIST=("prusa-slicer" "blender")

while [[ $# -gt 0 ]]; do
  case "$1" in
    --slicer-only)
      TOOL_LIST=("prusa-slicer")
      shift
      ;;
    --blender-only)
      TOOL_LIST=("blender")
      shift
      ;;
    --profile)
      if [[ $# -lt 2 ]]; then
        echo "error: --profile requires an argument" >&2
        exit 2
      fi
      PROFILE="$2"
      shift 2
      ;;
    --dry-run)
      MODE="dry-run"
      shift
      ;;
    --check)
      MODE="check"
      shift
      ;;
    -h|--help)
      sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "error: unknown option: $1" >&2
      exit 2
      ;;
  esac
done

if [[ -z "${PROFILE}" ]]; then
  if [[ -r /etc/os-release ]]; then
    # shellcheck disable=SC1091
    . /etc/os-release
    if [[ "${ID:-}" == "ubuntu" && "${VERSION_ID:-}" == "24.04" ]]; then
      PROFILE="ubuntu-24.04"
    elif [[ "${ID:-}" == "debian" && "${VERSION_CODENAME:-}" == "bookworm" ]]; then
      PROFILE="debian-bookworm"
    else
      PROFILE="ubuntu-24.04"
    fi
  else
    PROFILE="ubuntu-24.04"
  fi
fi

if [[ ! -f "${LOCK_FILE}" ]]; then
  echo "error: missing lockfile ${LOCK_FILE}" >&2
  exit 1
fi

mapfile -t SPECS < <(python3 - "${LOCK_FILE}" "${PROFILE}" "${TOOL_LIST[@]}" <<'PY'
import json
import sys
from pathlib import Path

lock_path, profile = sys.argv[1:3]
tool_keys = sys.argv[3:]
data = json.loads(Path(lock_path).read_text(encoding="utf-8"))
profiles = data.get("profiles", {})
if profile not in profiles:
    print(f"error: unknown profile {profile!r}; available: {', '.join(sorted(profiles))}", file=sys.stderr)
    raise SystemExit(2)
apt_map = profiles[profile]["apt_packages"]
tools_meta = data.get("tools", {})
seen = []
for tool_key in tool_keys:
    pkgs = tools_meta.get(tool_key, {}).get("packages", [tool_key])
    for pkg in pkgs:
        if pkg not in apt_map:
            print(f"error: package {pkg!r} not listed in profile {profile!r}", file=sys.stderr)
            raise SystemExit(2)
        if pkg not in seen:
            seen.append(pkg)
for pkg in seen:
    ver = apt_map[pkg]
    if ver == "distro-default":
        print(pkg)
    else:
        print(f"{pkg}={ver}")
PY
)

if [[ "${MODE}" == "check" ]]; then
  missing=0
  for spec in "${SPECS[@]}"; do
    pkg="${spec%%=*}"
    expected="${spec#*=}"
    installed="$(dpkg-query -W -f='${Version}' "${pkg}" 2>/dev/null || true)"
    if [[ -z "${installed}" ]]; then
      echo "MISSING ${pkg} (expected ${spec})" >&2
      missing=1
    elif [[ "${spec}" == *"="* && "${installed}" != "${expected}" ]]; then
      echo "VERSION_MISMATCH ${pkg}: installed=${installed} expected=${expected}" >&2
      missing=1
    else
      echo "OK ${pkg}=${installed}"
    fi
  done
  exit "${missing}"
fi

APT_PREFIX=()
if [[ "$(id -u)" -ne 0 ]]; then
  APT_PREFIX=(sudo)
fi

if [[ "${MODE}" == "dry-run" ]]; then
  printf 'profile=%s\n' "${PROFILE}"
  printf 'apt-get update && apt-get install -y --no-install-recommends'
  for spec in "${SPECS[@]}"; do
    printf ' %s' "${spec}"
  done
  printf '\n'
  exit 0
fi

"${APT_PREFIX[@]}" apt-get update
"${APT_PREFIX[@]}" apt-get install -y --no-install-recommends "${SPECS[@]}"
