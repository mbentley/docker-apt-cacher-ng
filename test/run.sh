#!/usr/bin/env bash
# Regression tests for the patched apt-cacher-ng in this image.
#
#   test/run.sh                 build the image from this repo and test it
#   test/run.sh --image TAG     test an existing image instead
#   test/run.sh --stock         build and test unpatched Debian trixie apt-cacher-ng
#                               (the tests are expected to fail; shows they catch the bugs)
#   test/run.sh --online        also hammer real Debian mirrors through the cache
#   test/run.sh --keep          leave the containers running afterwards for poking around
#
# Everything runs in containers on a private network: a fake mirror (test/mirror.py),
# the apt-cacher-ng image under test and a client (test/client.py). Except for
# --online, no internet access is needed once the images are built.

set -euo pipefail

TEST_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(dirname "${TEST_DIR}")"
PYTHON_IMAGE="python:3.13-slim"
IMAGE=""
STOCK=false
ONLINE=false
KEEP=false

while [ $# -gt 0 ]
do
  case "${1}" in
    --image) IMAGE="${2:?--image needs a tag}"; shift 2;;
    --stock) STOCK=true; shift;;
    --online) ONLINE=true; shift;;
    --keep) KEEP=true; shift;;
    -h|--help) sed -n '2,14p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0;;
    *) echo "ERROR: unknown argument '${1}' (see --help)"; exit 2;;
  esac
done

if [ -z "${IMAGE}" ]
then
  if [ "${STOCK}" = "true" ]
  then
    IMAGE="apt-cacher-ng:test-stock"
    echo "INFO: building unpatched Debian apt-cacher-ng as ${IMAGE}"
    docker build -q -t "${IMAGE}" - >/dev/null <<'EOF'
FROM debian:trixie
RUN apt-get update &&\
  DEBIAN_FRONTEND=noninteractive apt-get install --no-install-recommends -y apt-cacher-ng &&\
  rm -rf /var/lib/apt/lists/*
CMD ["/usr/sbin/apt-cacher-ng", "-c", "/etc/apt-cacher-ng", "ForeGround=1"]
EOF
  else
    IMAGE="apt-cacher-ng:test"
    echo "INFO: building ${REPO_DIR} as ${IMAGE}"
    docker build -q -t "${IMAGE}" "${REPO_DIR}" >/dev/null
  fi
fi

RUN_ID="acngtest-$$"
NET="${RUN_ID}"
MIRROR="${RUN_ID}-mirror"
ACNG="${RUN_ID}-acng"

cleanup() {
  if [ "${KEEP}" = "true" ]
  then
    echo "INFO: --keep: leaving ${MIRROR} and ${ACNG} running on network ${NET}; remove them with:"
    echo "  docker rm -f ${MIRROR} ${ACNG}; docker network rm ${NET}"
  else
    docker rm -f "${MIRROR}" "${ACNG}" >/dev/null 2>&1 || true
    docker network rm "${NET}" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

docker network create "${NET}" >/dev/null
docker run -d --name "${MIRROR}" --network "${NET}" --network-alias mirror \
  -v "${TEST_DIR}:/test:ro" "${PYTHON_IMAGE}" python3 -u /test/mirror.py >/dev/null
docker run -d --name "${ACNG}" --network "${NET}" --network-alias acng "${IMAGE}" >/dev/null

client() {
  docker run --rm --network "${NET}" -v "${TEST_DIR}:/test:ro" "${PYTHON_IMAGE}" python3 -u /test/client.py "${@}"
}

echo "INFO: testing $(docker run --rm --entrypoint dpkg-query "${IMAGE}" -W -f '${Package} ${Version}' apt-cacher-ng) from ${IMAGE}"
client wait acng

FAILED=()
suite() {
  local title="${1}"; shift
  echo
  echo "== ${title}"
  if ! client "${@}"
  then
    FAILED+=("${title}")
  fi
}

suite "parallel clients requesting the same files (Debian #1022043)" concurrency acng 10 20
suite "partial file resumed from a mirror that honours If-Range" resume acng good
suite "partial file resumed from a mirror that ignores If-Range (Debian #1003865)" resume acng broken
suite "freshness probe, mirror honours If-Range" probe acng good
suite "freshness probe, mirror ignores If-Range" probe acng broken
if [ "${ONLINE}" = "true" ]
then
  suite "parallel clients against real Debian mirrors" online acng 10 20
fi

echo
echo "== cache and log state"
if docker exec "${ACNG}" test -d /var/cache/apt-cacher-ng/var
then
  echo "  FAIL: stray /var/cache/apt-cacher-ng/var/... directory exists (Debian #1050850)"
  FAILED+=("stray cache directory")
else
  echo "  PASS: no stray /var/cache/apt-cacher-ng/var/... directory"
fi
COLLISIONS="$(docker exec "${ACNG}" grep -cE 'Failure to move file|Error creating file item' /var/log/apt-cacher-ng/apt-cacher.err 2>/dev/null || true)"
if [ "${COLLISIONS:-0}" -gt 0 ]
then
  echo "  FAIL: ${COLLISIONS} 'Failure to move file' / 'Error creating file item' errors in apt-cacher.err"
  FAILED+=("cache item collisions in error log")
else
  echo "  PASS: no cache item collision errors in apt-cacher.err"
fi

echo
if [ ${#FAILED[@]} -eq 0 ]
then
  echo "RESULT: all tests passed"
else
  echo "RESULT: ${#FAILED[@]} failed:"
  printf '  - %s\n' "${FAILED[@]}"
  exit 1
fi
