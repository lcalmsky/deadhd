#!/usr/bin/env bash
set -euo pipefail

usage() {
  echo "usage: share.sh [--target auto|orca|imshare|artifact] [--update] <file.html>" >&2
  exit 2
}

update=
target_arg=
while [ "$#" -gt 0 ]; do
  case "$1" in
    --update)
      update=1
      shift
      ;;
    --target)
      if [ "$#" -lt 2 ]; then
        usage
      fi
      target_arg=$2
      shift 2
      ;;
    --target=*)
      target_arg=${1#--target=}
      shift
      ;;
    --)
      shift
      break
      ;;
    -*)
      echo "unknown option: $1" >&2
      usage
      ;;
    *)
      break
      ;;
  esac
done

if [ "$#" -ne 1 ] || [ -z "$1" ]; then
  usage
fi

file=$1
if [ ! -f "$file" ]; then
  echo "no such file: $file" >&2
  exit 2
fi

script_dir=$(cd "$(dirname "$0")" && pwd)

target=$target_arg
if [ -z "$target" ]; then
  saved=$(python3 "$script_dir/config.py" get share 2>/dev/null || true)
  if [ -n "$saved" ] && [ "$saved" != "unset" ]; then
    target=$saved
  fi
fi
target=${target:-auto}

case "$target" in
  auto|orca|imshare|artifact) ;;
  *)
    echo "invalid target: $target (allowed: auto, orca, imshare, artifact)" >&2
    exit 2
    ;;
esac

# Orca 설치만으로는 Orca 안이다. Orca 터미널에서 도는지도 함께 본다.
in_orca() {
  if [ -z "${ORCA_WORKTREE_ID:-}" ] && [ "${TERM_PROGRAM:-}" != "Orca" ]; then
    return 1
  fi
  command -v orca >/dev/null 2>&1
}

find_im() {
  if [ -n "${DEADHD_IM_BIN:-}" ]; then
    if [ -x "$DEADHD_IM_BIN" ]; then
      printf '%s\n' "$DEADHD_IM_BIN"
      return 0
    fi
    return 1
  fi
  if [ -x "$HOME/.im/bin/im" ]; then
    printf '%s\n' "$HOME/.im/bin/im"
    return 0
  fi
  if command -v im >/dev/null 2>&1 && im share --help >/dev/null 2>&1; then
    command -v im
    return 0
  fi
  return 1
}

share_orca() {
  if ! command -v orca >/dev/null 2>&1; then
    echo "skip: orca-artifact orca not found" >&2
    return 1
  fi

  action=share
  if [ -n "$update" ]; then
    action=update
  fi

  share_raw=$(orca artifacts "$action" "$file" --json 2>&1) && share_rc=0 || share_rc=$?

  share_parsed=$(SHARE_RAW="$share_raw" python3 <<'PY'
import json
import os

raw = os.environ.get("SHARE_RAW", "")


def dig(obj, key):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == key and isinstance(v, str):
                return v
        for v in obj.values():
            found = dig(v, key)
            if found:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = dig(v, key)
            if found:
                return found
    return None


def load(text):
    try:
        return json.loads(text)
    except ValueError:
        return None


data = load(raw)
if data is None:
    for line in raw.splitlines():
        data = load(line.strip())
        if data is not None:
            break

ok = False
url = ""
err = ""
if isinstance(data, dict):
    ok = data.get("ok") is True
    e = data.get("error")
    if isinstance(e, dict):
        err = str(e.get("code") or e.get("message") or "")
    elif isinstance(e, str):
        err = e
    if not err:
        m = data.get("message")
        if isinstance(m, str):
            err = m
    url = dig(data, "shareUrl") or ""
    if not url:
        alt = dig(data, "url")
        if alt and alt.startswith("http"):
            url = alt

stripped = raw.strip()
first = stripped.splitlines()[0] if stripped else ""

fields = ("ok=" + ("1" if ok else "0"), "url=" + url, "err=" + err, "first=" + first)
for field in fields:
    print(field.replace("\n", " ").replace("\r", " "))
PY
)

  share_ok=""
  share_url=""
  share_err=""
  share_first=""
  while IFS= read -r line; do
    case "$line" in
      ok=*) share_ok=${line#ok=} ;;
      url=*) share_url=${line#url=} ;;
      err=*) share_err=${line#err=} ;;
      first=*) share_first=${line#first=} ;;
    esac
  done <<< "$share_parsed"

  reason="$share_err"
  if [ -z "$reason" ]; then
    reason="$share_first"
  fi
  if [ -z "$reason" ]; then
    reason="no share URL"
  fi

  if [ "$share_rc" -ne 0 ] || [ "$share_ok" != "1" ] || [ -z "$share_url" ]; then
    echo "skip: orca-artifact $reason" >&2
    return 1
  fi

  echo "shared: $share_url"
  return 0
}

share_im() {
  if ! im_bin=$(find_im); then
    echo "skip: imshare im not found" >&2
    return 1
  fi

  base=$(basename "$file")
  base=${base%.html}
  base=${base#deadhd-}
  slug=$(printf '%s' "$base" | tr '[:upper:]' '[:lower:]' \
    | sed -e 's/[^a-z0-9-]/-/g' -e 's/--*/-/g' -e 's/^-//' -e 's/-$//')
  if [ -z "$slug" ] || [ "$slug" != "$base" ]; then
    short_hash=$(printf '%s' "$base" | shasum -a 1 2>/dev/null | cut -c1-6)
    if [ -z "$short_hash" ]; then
      short_hash=$(printf '%s' "$base" | sha1sum 2>/dev/null | cut -c1-6)
    fi
    if [ -z "$short_hash" ]; then
      short_hash=$(printf '%s' "$base" | python3 -c 'import hashlib,sys; print(hashlib.sha1(sys.stdin.buffer.read()).hexdigest()[:6])')
    fi
    name="deadhd-${slug:-x}-$short_hash"
  else
    name="deadhd-$slug"
  fi

  share_err_file=$(mktemp)
  trap 'rm -f "$share_err_file"' EXIT

  share_raw=$("$im_bin" share push "$file" --name "$name" 2>"$share_err_file") && share_rc=0 || share_rc=$?
  share_stderr=$(cat "$share_err_file")
  if [ -n "$share_stderr" ]; then
    printf '%s\n' "$share_stderr" >&2
  fi

  share_parsed=$(SHARE_RAW="$share_raw" SHARE_ERR="$share_stderr" python3 <<'PY'
import json
import os

raw = os.environ.get("SHARE_RAW", "")
raw_err = os.environ.get("SHARE_ERR", "")


def load(text):
    try:
        return json.loads(text)
    except ValueError:
        return None


def first_url(obj):
    if isinstance(obj, dict):
        value = obj.get("url")
        if isinstance(value, str) and value.startswith(("http://", "https://")):
            return value
        for value in obj.values():
            found = first_url(value)
            if found:
                return found
    elif isinstance(obj, list):
        for value in obj:
            found = first_url(value)
            if found:
                return found
    return ""


def reason(data):
    if not isinstance(data, dict):
        return ""
    code = data.get("error_code")
    if isinstance(code, str) and code:
        return code
    e = data.get("error")
    if isinstance(e, dict):
        return str(e.get("code") or e.get("message") or "")
    if isinstance(e, str):
        return e
    m = data.get("message")
    return m if isinstance(m, str) else ""


data = load(raw)
if data is None:
    for line in raw.splitlines():
        data = load(line.strip())
        if data is not None:
            break

stripped = raw.strip()
first = stripped.splitlines()[0] if stripped else ""
err_stripped = raw_err.strip()
first_err = err_stripped.splitlines()[0] if err_stripped else ""
url = first_url(data) if data is not None else ""
err = reason(data) if data is not None else ""
for field in ("url=" + url, "err=" + err, "first=" + first, "firsterr=" + first_err):
    print(field.replace("\n", " ").replace("\r", " "))
PY
)

  share_url=""
  share_err=""
  share_first=""
  share_first_err=""
  while IFS= read -r line; do
    case "$line" in
      url=*) share_url=${line#url=} ;;
      err=*) share_err=${line#err=} ;;
      first=*) share_first=${line#first=} ;;
      firsterr=*) share_first_err=${line#firsterr=} ;;
    esac
  done <<< "$share_parsed"

  if [ "$share_rc" -ne 0 ] || [ -z "$share_url" ]; then
    reason="$share_err"
    if [ -z "$reason" ]; then
      reason="$share_first_err"
    fi
    if [ -z "$reason" ]; then
      reason="$share_first"
    fi
    if [ -z "$reason" ]; then
      reason="exited $share_rc"
    fi
    echo "skip: imshare $reason" >&2
    return 1
  fi

  echo "shared: $share_url"
  return 0
}

if [ "$target" = "artifact" ]; then
  echo "fallback: claude-artifact"
  exit 3
fi

if [ "$target" = "auto" ]; then
  if in_orca; then
    target=orca
  elif find_im >/dev/null; then
    target=imshare
  else
    echo "skip: share no share target found" >&2
    echo "fallback: claude-artifact"
    exit 3
  fi
fi

if [ "$target" = "orca" ]; then
  if share_orca; then
    exit 0
  fi
  echo "fallback: claude-artifact"
  exit 3
fi

if share_im; then
  exit 0
fi

echo "fallback: claude-artifact"
exit 3
