#!/bin/sh

set -eu

if [ "$(uname -s)" != "Darwin" ]; then
  exit 0
fi

# Public Mozkey version. Bump this so the next chezmoi apply upgrades.
# GitHub tag is v${VERSION}. The macOS bundle/PKG version is 100+major,
# e.g. 1.4.0 -> 101.4.0. Upstream Mozc keeps versions such as 3.33.6153
# at the same path and package id, so matching 101.4.0 does not false-positive.
VERSION="1.4.0"
TAG="v${VERSION}"
PKG_NAME="Mozkey_v${VERSION}_macos_universal.pkg"
RELEASE_BASE="https://github.com/koyasi777/mozkey/releases/download/${TAG}"
APP_PLIST="/Library/Input Methods/Mozc.app/Contents/Info.plist"
PKG_ID="org.mozc.pkg.JapaneseInput"

INSTALL_VERSION="$(printf '%s\n' "${VERSION}" | awk -F. '{ printf "%d.%s.%s", $1 + 100, $2, $3 }')"

installed_short=""
installed_build=""
if [ -f "${APP_PLIST}" ]; then
  installed_short="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "${APP_PLIST}" 2>/dev/null || true)"
  installed_build="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleVersion' "${APP_PLIST}" 2>/dev/null || true)"
fi

receipt_version=""
if receipt_info="$(/usr/sbin/pkgutil --pkg-info "${PKG_ID}" 2>/dev/null)"; then
  receipt_version="$(printf '%s\n' "${receipt_info}" | awk '/^version: / { print $2; exit }')"
fi

# Receipt-only checks can miss a skipped bundle update; require the app
# short/build versions and the package receipt to match the pinned release.
if [ "${installed_short}" = "${VERSION}" ] &&
  [ "${installed_build}" = "${INSTALL_VERSION}" ] &&
  [ "${receipt_version}" = "${INSTALL_VERSION}" ]; then
  exit 0
fi

TMP_DIR=""
cleanup() {
  if [ -n "${TMP_DIR}" ]; then
    rm -rf "${TMP_DIR}"
  fi
}
trap cleanup EXIT

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/mozkey.XXXXXX")"

curl -fsSL -o "${TMP_DIR}/${PKG_NAME}" "${RELEASE_BASE}/${PKG_NAME}"
curl -fsSL -o "${TMP_DIR}/SHA256SUMS.txt" "${RELEASE_BASE}/SHA256SUMS.txt"

awk -v name="${PKG_NAME}" '$2 == name || $2 == "*" name { print; found = 1 } END { exit found ? 0 : 1 }' \
  "${TMP_DIR}/SHA256SUMS.txt" >"${TMP_DIR}/SHA256SUMS.pkg.txt"

(
  cd "${TMP_DIR}"
  shasum -a 256 -c SHA256SUMS.pkg.txt
)

sudo installer -pkg "${TMP_DIR}/${PKG_NAME}" -target /

echo "Mozkey ${VERSION} をインストールしました。ログアウトして再ログインし、システム設定 > キーボード > テキスト入力 で「ひらがな（Mozkey）」を有効にしてください。"
