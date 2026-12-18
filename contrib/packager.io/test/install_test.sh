#!/bin/bash
#
# Install test for the packager.io .deb packages
#
# Installs a package in a clean Incus system container (with systemd, like a real server)
# and checks that InvenTree comes up and the install is set up as expected.
#
# Usage:
#   install_test.sh setup-host
#       Install and initialise Incus on the host (e.g. a GitHub Actions runner). Needs root.
#   install_test.sh run <target> <package.deb> <fresh|upgrade>
#       target:  ubuntu:24.04, ubuntu:26.04, debian:13 (same notation as the pkgr action)
#       fresh:   install the package on a clean system
#       upgrade: install a published release first, then upgrade to the package
#       Needs root (or membership in the incus-admin group).
#
# Environment:
#   UPGRADE_FROM     version of the published release to upgrade from, e.g. 1.7.6 (default: newest in channel)
#   UPGRADE_CHANNEL  packager.io channel to install that release from (default: stable)
#   LOG_DIR          directory logs from the container are collected into (default: ./installer-logs)
#   KEEP_CONTAINER   set to true to keep the container for debugging

set -euo pipefail

CT=""
FAILED=0

function log() {
  echo "# IT| $*"
}

function fail() {
  echo "# IT| ERROR: $*" >&2
  exit 1
}

function in_ct() {
  incus exec "${CT}" -- "$@"
}

function apt_install() {
  # SETUP_NO_CALLS stops the postinstall script from calling out to a web service for the public IP
  incus exec "${CT}" --env DEBIAN_FRONTEND=noninteractive --env SETUP_NO_CALLS=true -- \
    apt-get install -y -q -o Dpkg::Options::=--force-confold "$@"
}

function setup_host() {
  log "Installing Incus"
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq incus
  incus admin init --auto

  # Docker (pre-installed on GitHub runners) sets the FORWARD policy to DROP,
  # which cuts the Incus containers off from the network. The runner is ephemeral.
  iptables -P FORWARD ACCEPT
  log "Incus ready"
}

function wait_for_container() {
  log "Waiting for systemd in ${CT}"
  local state=""
  for _ in $(seq 1 90); do
    state=$(incus exec "${CT}" -- systemctl is-system-running 2>/dev/null || true)
    if [[ "${state}" == "running" || "${state}" == "degraded" ]]; then
      break
    fi
    sleep 2
  done
  [[ "${state}" == "running" || "${state}" == "degraded" ]] || fail "systemd did not start (state: ${state})"

  log "Waiting for network in ${CT}"
  for _ in $(seq 1 60); do
    if incus exec "${CT}" -- getent hosts go.packager.io >/dev/null 2>&1; then
      return 0
    fi
    sleep 2
  done
  fail "container has no network"
}

function install_published() {
  local dist=$1
  local channel=${UPGRADE_CHANNEL:-stable}

  log "Adding packager.io repository - channel ${channel}"
  in_ct curl -fsSL --proto =https "https://go.packager.io/srv/deb/inventree/InvenTree/gpg-key.gpg" \
    -o /usr/share/keyrings/InvenTree.gpg
  in_ct curl -fsSL --proto =https "https://go.packager.io/srv/inventree/InvenTree/${channel}/installer/${dist}.list" \
    -o /etc/apt/sources.list.d/inventree.list
  in_ct apt-get update -qq

  local versions version
  versions=$(in_ct apt-cache madison inventree | awk '{print $3}')
  if [[ -n "${UPGRADE_FROM:-}" ]]; then
    # Exact match on the upstream version: 1.7.6 matches 1.7.6-<iteration>, not 1.7.60-<iteration>
    versions=$(awk -v want="${UPGRADE_FROM}" 'index($0, want "-") == 1' <<<"${versions}")
  fi
  version=$(sort -V <<<"${versions}" | tail -n 1)
  [[ -n "${version}" ]] || fail "no published version found for '${UPGRADE_FROM:-latest}' in channel ${channel}"

  log "Installing published release ${version}"
  apt_install "inventree=${version}" || fail "install of published release ${version} failed"
}

function check() {
  local desc=$1
  shift
  if "$@"; then
    log "ok   - ${desc}"
  else
    log "FAIL - ${desc}"
    FAILED=1
  fi
}

# Checks run in the container
function package_installed() {
  # shellcheck disable=SC2016 # dpkg-query format string, not a shell expansion
  [[ "$(in_ct dpkg-query -W -f='${Status}' inventree)" == "install ok installed" ]]
}

function package_version_is() {
  # shellcheck disable=SC2016 # dpkg-query format string, not a shell expansion
  [[ "$(in_ct dpkg-query -W -f='${Version}' inventree)" == "$1" ]]
}

function service_active() {
  in_ct systemctl is-active --quiet "$1"
}

function api_up() {
  local url=$1
  for _ in $(seq 1 60); do
    local body
    body=$(in_ct curl -fsS --max-time 10 "${url}/api/" 2>/dev/null || true)
    if grep -q '"server": *"InvenTree"' <<<"${body}"; then
      return 0
    fi
    sleep 5
  done
  return 1
}

function admin_login() {
  local url=$1
  in_ct bash -c "curl -fsS --max-time 10 -o /dev/null -u \"admin:\$(cat /etc/inventree/admin_password.txt)\" '${url}/api/user/me/'"
}

function app_can() {
  # app_can <r|w> <path> - can the app user read / write the path?
  in_ct runuser -u inventree -- test "-$1" "$2"
}

function app_cannot() {
  ! app_can "$@"
}

function not_world_accessible() {
  [[ -z "$(in_ct find "$1" -maxdepth 0 -perm /o=rwx)" ]]
}

function run_checks() {
  local expected_version=$1

  check "package is installed and configured" package_installed
  check "installed version is ${expected_version}" package_version_is "${expected_version}"
  check "nginx is running" service_active nginx

  local site_url
  site_url=$(in_ct inventree config:get INVENTREE_SITE_URL 2>/dev/null || true)
  if [[ -z "${site_url}" ]]; then
    log "FAIL - site URL is set"
    FAILED=1
    site_url="http://localhost"
  else
    log "ok   - site URL is set: ${site_url}"
  fi
  check "API responds through nginx" api_up "${site_url}"
  check "admin can log in with the generated password" admin_login "${site_url}"

  # Config dir: owned by root, readable by the app; only the plugin file is writable by the app
  local conf=/etc/inventree
  check "app can not write ${conf}" app_cannot w "${conf}"
  local file
  for file in config.yaml secret_key.txt oidc.pem; do
    if in_ct test -e "${conf}/${file}"; then
      check "app can read ${file}" app_can r "${conf}/${file}"
      check "app can not write ${file}" app_cannot w "${conf}/${file}"
    fi
  done
  check "${conf}/config.yaml exists" in_ct test -f "${conf}/config.yaml"
  check "${conf}/secret_key.txt exists" in_ct test -f "${conf}/secret_key.txt"
  check "app can write plugins.txt (plugin installs at runtime)" app_can w "${conf}/plugins.txt"
  check "app can not read admin_password.txt" app_cannot r "${conf}/admin_password.txt"
  check "admin_password.txt is not world accessible" not_world_accessible "${conf}/admin_password.txt"
}

function collect_logs() {
  [[ -n "${CT}" ]] || return 0
  incus info "${CT}" >/dev/null 2>&1 || return 0

  local dir="${LOG_DIR:-installer-logs}/${CT}"
  log "Collecting logs into ${dir}"
  mkdir -p "${dir}"
  incus exec "${CT}" -- tar -C / -czf /tmp/logs.tar.gz --ignore-failed-read \
    opt/inventree/log var/log/nginx var/log/apt >/dev/null 2>&1 || true
  incus file pull "${CT}/tmp/logs.tar.gz" "${dir}/logs.tar.gz" >/dev/null 2>&1 || true
  incus exec "${CT}" -- journalctl --no-pager -n 5000 >"${dir}/journal.txt" 2>&1 || true
  incus exec "${CT}" -- sh -c 'systemctl --no-pager status "inventree*" nginx; ls -la /etc/inventree /opt/inventree' \
    >"${dir}/status.txt" 2>&1 || true
}

function cleanup() {
  local rc=$?
  collect_logs
  if [[ -n "${CT}" && "${KEEP_CONTAINER:-false}" != "true" ]]; then
    incus delete --force "${CT}" >/dev/null 2>&1 || true
  elif [[ -n "${CT}" ]]; then
    log "Keeping container ${CT} - open a shell with: incus exec ${CT} -- bash"
  fi
  exit "${rc}"
}

function run_test() {
  local target=$1
  local package=$2
  local scenario=$3

  [[ -f "${package}" ]] || fail "package not found: ${package}"
  case "${scenario}" in
    fresh | upgrade) ;;
    *) fail "unknown scenario '${scenario}' - use fresh or upgrade" ;;
  esac

  # ubuntu:24.04 / ubuntu-24.04 / ubuntu/24.04 -> ubuntu/24.04
  local dist=${target/[:-]//}
  [[ "${dist}" =~ ^(ubuntu|debian)/[0-9.]+$ ]] || fail "unsupported target: ${target}"

  local expected_version
  expected_version=$(dpkg-deb -f "${package}" Version)

  local name="inventree-${dist}-${scenario}"
  CT=${name//[^a-z0-9]/-}
  trap cleanup EXIT

  log "Testing ${scenario} install of ${expected_version} on ${dist} in container ${CT}"
  incus delete --force "${CT}" >/dev/null 2>&1 || true
  incus launch "images:${dist}" "${CT}" --quiet
  wait_for_container

  in_ct apt-get update -qq
  apt_install curl ca-certificates

  if [[ "${scenario}" == "upgrade" ]]; then
    install_published "${dist}"
  fi

  log "Installing package under test"
  incus file push "${package}" "${CT}/tmp/inventree.deb"
  apt_install --allow-downgrades /tmp/inventree.deb || fail "install of package under test failed - see the postinstall output above"

  log "Running checks"
  run_checks "${expected_version}"

  if [[ "${FAILED}" -ne 0 ]]; then
    fail "some checks failed"
  fi
  log "All checks passed"
}

case "${1:-}" in
  setup-host)
    setup_host
    ;;
  run)
    [[ $# -eq 4 ]] || fail "usage: $0 run <target> <package.deb> <fresh|upgrade>"
    run_test "$2" "$3" "$4"
    ;;
  *)
    sed -n '2,/^$/p' "$0" | sed 's/^# \{0,1\}//'
    exit 1
    ;;
esac
