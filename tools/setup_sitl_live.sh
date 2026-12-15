#!/usr/bin/env bash
# One-time, pinned ArduPilot Copter SITL setup outside the repository.
#
#   tools/setup_sitl_live.sh                          # clone, build and verify default (copter-4.6.3) under /tmp
#   tools/setup_sitl_live.sh --profile copter-4.5.7   # clone, build and verify Copter-4.5.7 under /tmp/ardupilot-sitl-45
#   tools/setup_sitl_live.sh --check                  # verify default profile only; nonzero on mismatch
#   tools/setup_sitl_live.sh --check --profile copter-4.5.7  # verify Copter-4.5.7 profile
#   tools/setup_sitl_live.sh --check --allow-other    # verify; warn on mismatch, exit 0
#
# Supported profiles (selectable via --profile <name> or FOLLOW_ME_SITL_PROFILE;
# explicit --profile overrides the environment variable):
#   copter-4.6.3  (default) -> Copter-4.6.3 under /tmp/ardupilot-sitl
#   copter-4.5.7            -> Copter-4.5.7 under /tmp/ardupilot-sitl-45
#
# In the default mode every pin mismatch fails, including --check. Under
# --allow-other (or FOLLOW_ME_SITL_ALLOW_OTHER=1) a source-commit or binary-hash
# mismatch is only a warning and the script exits 0; the pymavlink version stays
# exact either way.
#
# The roots are defaults and are overridable with FOLLOW_ME_SITL_ROOT and
# FOLLOW_ME_SITL_VENV. A rebuild at a custom root produces a binary whose hash can
# differ from the pin (the build embeds the path), so use --allow-other there. The
# repository has no runtime dependency on this script or on any file it writes.
set -euo pipefail

PROFILE="${FOLLOW_ME_SITL_PROFILE:-copter-4.6.3}"
CHECK_ONLY=0
ALLOW_OTHER="${FOLLOW_ME_SITL_ALLOW_OTHER:-0}"
WARNINGS=0

while [ "$#" -gt 0 ]; do
  case "$1" in
    --check)
      CHECK_ONLY=1
      shift
      ;;
    --allow-other)
      ALLOW_OTHER=1
      shift
      ;;
    --profile)
      if [ "$#" -lt 2 ] || [ -z "$2" ] || [[ "$2" == -* ]]; then
        echo "error: --profile requires a non-empty profile name" >&2
        exit 2
      fi
      PROFILE="$2"
      shift 2
      ;;
    --profile=*)
      PROFILE="${1#--profile=}"
      if [ -z "$PROFILE" ]; then
        echo "error: --profile requires a non-empty profile name" >&2
        exit 2
      fi
      shift
      ;;
    *)
      echo "error: unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

case "$PROFILE" in
  copter-4.6.3)
    TAG="Copter-4.6.3"
    COMMIT="92b0cd788ec29406f26c6f9c31d5ceedbd1cc538"
    SHA256="373f7ab8f3b5e843aebbe6a925b7a1c74e76785d20ab293c32df2023d45d778f"
    DEFAULT_ROOT="/tmp/ardupilot-sitl"
    ;;
  copter-4.5.7)
    TAG="Copter-4.5.7"
    COMMIT="2a3dc4b7bf2507120f7378a7b2fde73185e0c325"
    SHA256="22ebd264c5e1f565f4d7d88699be85c060e70248f21baf4c570d01ec46187b4a"
    DEFAULT_ROOT="/tmp/ardupilot-sitl-45"
    ;;
  *)
    echo "error: unknown profile: $PROFILE (expected copter-4.6.3 or copter-4.5.7)" >&2
    exit 2
    ;;
esac

ROOT="${FOLLOW_ME_SITL_ROOT:-$DEFAULT_ROOT}"
VENV="${FOLLOW_ME_SITL_VENV:-/tmp/sitl-venv}"
SRC="$ROOT/ardupilot"
BINARY="$SRC/build/sitl/bin/arducopter"
CCACHE_DIR="$ROOT/ccache"

die() { echo "error: $*" >&2; exit 1; }
warn() { echo "warning: $*" >&2; WARNINGS=$((WARNINGS + 1)); }
need() { command -v "$1" >/dev/null 2>&1 || die "missing required command: $1"; }

hash_binary() {
  [ -f "$BINARY" ] || return 1
  sha256sum "$BINARY" | awk '{print $1}'
}

venv_deps_ok() {
  [ -x "$VENV/bin/python" ] || return 1
  "$VENV/bin/python" - <<'PY' >/dev/null 2>&1
import importlib.metadata as meta

expected = {
    "pymavlink": "2.4.50",
    "pexpect": "4.9.0",
    "empy": "3.3.4",
    "future": "1.0.0",
    "PyYAML": "6.0.4",
    "numpy": "2.5.5",
    "matplotlib": "3.11.2",
    "lxml": "6.2.1",
    "dronecan": "1.0.27",
    "setuptools": "80.9.0",
}
for name, want in expected.items():
    if meta.version(name) != want:
        raise SystemExit(1)
PY
}

verify_common() {
  [ -d "$SRC/.git" ] || die "missing source clone at $SRC (run without --check to repair)"
  local head tag digest
  head="$(git -C "$SRC" rev-parse HEAD 2>/dev/null || true)"
  tag="$(git -C "$SRC" describe --tags --exact-match 2>/dev/null || true)"
  if [ "$head" != "$COMMIT" ] || [ "$tag" != "$TAG" ]; then
    if [ "$ALLOW_OTHER" = "1" ]; then
      warn "source $head/$tag differs from pinned $COMMIT/$TAG"
    else
      die "source $head/$tag != $COMMIT/$TAG (use --allow-other to record a warning)"
    fi
  fi
  [ -x "$VENV/bin/python" ] || die "missing venv python at $VENV/bin/python"
  "$VENV/bin/python" - "$VENV" <<'PY'
import sys
from pathlib import Path
try:
    import pymavlink
except ImportError as exc:
    raise SystemExit(f"pymavlink missing from {Path(sys.argv[1])}: {exc}")
if pymavlink.__version__ != "2.4.50":
    raise SystemExit(f"pymavlink {pymavlink.__version__} != 2.4.50")
PY
  [ -x "$BINARY" ] || die "missing or non-executable binary at $BINARY"
  digest="$(hash_binary)" || die "missing binary at $BINARY"
  if [ "$digest" != "$SHA256" ]; then
    if [ "$ALLOW_OTHER" = "1" ]; then
      warn "binary sha256 $digest differs from pinned $SHA256"
    else
      die "binary sha256 $digest != $SHA256 (use --allow-other to record a warning)"
    fi
  fi
}

if [ "$CHECK_ONLY" = "1" ]; then
  verify_common
  if [ "$WARNINGS" = "0" ]; then
    echo "pinned SITL assets verified under $ROOT ($PROFILE)"
  else
    echo "pinned SITL assets verified with $WARNINGS warning(s) under $ROOT ($PROFILE)"
  fi
  exit 0
fi

for cmd in git sha256sum awk; do need "$cmd"; done
mkdir -p "$ROOT" "$CCACHE_DIR"

if [ -e "$SRC" ] && [ ! -d "$SRC/.git" ]; then
  broken="$SRC.broken.$(date +%s)"
  echo "partial clone found; moving it to $broken" >&2
  mv "$SRC" "$broken"
fi
if [ ! -d "$SRC/.git" ]; then
  git clone --depth 1 --branch "$TAG" https://github.com/ArduPilot/ardupilot.git "$SRC" ||
    die "git clone failed"
fi

if ! git -C "$SRC" cat-file -e "$COMMIT^{commit}" 2>/dev/null; then
  git -C "$SRC" fetch --depth 1 origin "refs/tags/$TAG:refs/tags/$TAG" ||
    die "git fetch of $TAG failed (network or remote error)"
fi
git -C "$SRC" checkout --detach "$COMMIT" || die "git checkout of $COMMIT failed"
git -C "$SRC" submodule update --init --recursive --depth 1 || die "git submodule update failed"

if ! venv_deps_ok; then
  need uv
  uv venv "$VENV" --python 3.12 --allow-existing || die "uv venv failed for $VENV"
  uv pip install --python "$VENV/bin/python" --quiet \
    pymavlink==2.4.50 pexpect==4.9.0 'empy==3.3.4' future==1.0.0 PyYAML==6.0.4 \
    numpy==2.5.5 matplotlib==3.11.2 lxml==6.2.1 dronecan==1.0.27 'setuptools==80.9.0' ||
    die "uv pip install failed"
fi

(
  cd "$SRC"
  PATH="$VENV/bin:$PATH" CCACHE_DIR="$CCACHE_DIR" ./waf configure --board sitl
) || die "waf configure failed"
(
  cd "$SRC"
  PATH="$VENV/bin:$PATH" CCACHE_DIR="$CCACHE_DIR" ./waf copter -j"$(nproc)"
) || die "waf copter build failed"

verify_common
echo "built $TAG ($COMMIT) at $BINARY"
echo "sha256: $(hash_binary)"
if [ "$PROFILE" = "copter-4.6.3" ]; then
  echo "run the gate with: FOLLOW_ME_SITL=1 .venv/bin/python -m pytest -q tests/test_sitl_bridge_live.py"
else
  echo "run the gate with: FOLLOW_ME_SITL=1 FOLLOW_ME_SITL_PROFILE=$PROFILE .venv/bin/python -m pytest -q tests/test_sitl_bridge_live.py"
fi
