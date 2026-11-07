#!/usr/bin/env bash
set -euo pipefail

mode_arg=
while [ "$#" -gt 0 ]; do
  case "$1" in
    --mode)
      if [ "$#" -lt 2 ]; then
        echo "usage: open.sh [--mode auto|orca|browser|desktop] <file.html>" >&2
        exit 2
      fi
      mode_arg=$2
      shift 2
      ;;
    --mode=*)
      mode_arg=${1#--mode=}
      shift
      ;;
    --)
      shift
      break
      ;;
    -*)
      echo "unknown option: $1" >&2
      echo "usage: open.sh [--mode auto|orca|browser|desktop] <file.html>" >&2
      exit 2
      ;;
    *)
      break
      ;;
  esac
done

if [ "$#" -lt 1 ] || [ -z "$1" ]; then
  echo "usage: open.sh [--mode auto|orca|browser|desktop] <file.html>" >&2
  exit 2
fi

script_dir=$(cd "$(dirname "$0")" && pwd)

mode=
if [ -n "$mode_arg" ]; then
  mode=$mode_arg
else
  saved=$(python3 "$script_dir/config.py" get open 2>/dev/null || true)
  if [ -n "$saved" ] && [ "$saved" != "unset" ]; then
    mode=$saved
  fi
fi
mode=${mode:-auto}

case "$mode" in
  auto|orca|browser|desktop) ;;
  *)
    echo "invalid mode: $mode (allowed: auto, orca, browser, desktop)" >&2
    exit 2
    ;;
esac

file=$1
if [ ! -f "$file" ]; then
  echo "no such file: $file" >&2
  exit 2
fi

abs=$(cd "$(dirname "$file")" && pwd)/$(basename "$file")
url=$(python3 -c 'import sys, urllib.parse; print("file://" + urllib.parse.quote(sys.argv[1]))' "$abs")
dry=${PROGRESS_OPEN_DRY:-}

# 페이지 사이 file:// 이동을 막는 브라우저가 있어, 로컬 서버로 http 주소를 준다.
if [ -z "$dry" ]; then
  if python3 "$script_dir/serve.py" --ensure >/dev/null 2>&1; then
    served=$(python3 "$script_dir/serve.py" --url "$abs" 2>/dev/null) || served=
    if [ -n "$served" ]; then
      url=$served
    else
      echo "skip: serve 서빙 규칙 밖 경로 $abs" >&2
    fi
  else
    echo "skip: serve 서버를 띄우지 못했다" >&2
  fi
fi

# Orca 설치만으로는 Orca 안이다. Orca 터미널에서 도는지도 함께 본다.
in_orca() {
  if [ -z "${ORCA_WORKTREE_ID:-}" ] && [ "${TERM_PROGRAM:-}" != "Orca" ]; then
    return 1
  fi
  command -v orca >/dev/null 2>&1
}

# 칸을 지정하지 않으면 Orca 는 cwd 로 칸을 고르는데, 한 폴더에 작업 공간이 여럿이면
# `::workspace:…` 꼬리가 없는 기본 칸에 탭이 열린다. 이 세션의 칸을 직접 넘긴다.
open_orca_tab() {
  set -- tab create --url "$url" --json
  if [ -n "${ORCA_WORKTREE_ID:-}" ]; then
    set -- "$@" --worktree "id:$ORCA_WORKTREE_ID"
  fi
  if [ -n "$dry" ]; then
    echo "dry: orca $*"
    echo "opened: orca-tab $abs"
    return 0
  fi
  if created=$(orca "$@" 2>/dev/null); then
    page=$(printf '%s' "$created" | python3 -c 'import json, sys
try:
    print(json.load(sys.stdin)["result"]["browserPageId"])
except Exception:
    pass' 2>/dev/null)
    if [ -n "$page" ]; then
      orca tab switch --page "$page" --focus --json >/dev/null 2>&1 \
        || echo "skip: orca-tab tab switch 실패" >&2
    fi
    echo "opened: orca-tab $abs"
    echo "url: $url"
    return 0
  fi
  echo "skip: orca-tab orca tab create 실패" >&2
  return 1
}

open_browser() {
  if [ -n "${DEADHD_OPEN_BIN:-}" ]; then
    open_bin=$DEADHD_OPEN_BIN
  elif [ "$(uname)" = "Darwin" ]; then
    open_bin=/usr/bin/open
  elif command -v xdg-open >/dev/null 2>&1; then
    open_bin=xdg-open
  else
    open_bin=
  fi

  if [ -z "$open_bin" ]; then
    if [ -n "$dry" ]; then
      echo "dry: python3 -m webbrowser $url"
      echo "opened: browser $abs"
      return 0
    fi
    if python3 -m webbrowser "$url" >/dev/null 2>&1; then
      echo "opened: browser $abs"
      return 0
    else
      rc=$?
    fi
    echo "skip: browser webbrowser exited $rc" >&2
    echo "fallback: claude-artifact $abs"
    exit 3
  fi

  if [ -n "$dry" ]; then
    echo "dry: $open_bin $url"
    echo "opened: browser $abs"
    return 0
  fi
  if "$open_bin" "$url"; then
    echo "opened: browser $abs"
    return 0
  else
    rc=$?
  fi
  echo "skip: browser open exited $rc" >&2
  echo "fallback: claude-artifact $abs"
  exit 3
}

if [ "$mode" = "desktop" ]; then
  echo "opened: desktop $abs"
  if [ -z "$dry" ]; then
    echo "url: $url"
  fi
  exit 0
fi

if [ "$mode" = "orca" ]; then
  if command -v orca >/dev/null 2>&1; then
    open_orca_tab && exit 0
  else
    echo "skip: orca-tab orca 명령 없음" >&2
  fi
  open_browser
  exit 0
fi

if [ "$mode" = "browser" ]; then
  open_browser
  exit 0
fi

# auto: Orca 터미널 안에서만 Orca 탭을 쓴다.
if in_orca; then
  open_orca_tab && exit 0
fi

open_browser
exit 0
