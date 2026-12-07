#!/usr/bin/env bash
# Download the loghub datasets LogPulse uses.
#
#   OpenStack  58 MB   207k lines   labelled  -> primary (multi-service, correlation story)
#   BGL       709 MB   4.7M lines   labelled  -> scale + prediction
#
# Source: https://github.com/logpai/loghub  (Zenodo record 8196385)
set -euo pipefail

DATA_DIR="${1:-data/raw}"
ZENODO="https://zenodo.org/records/8196385/files"

mkdir -p "$DATA_DIR"
cd "$DATA_DIR"

fetch () {
  local name="$1"
  if [ -d "${name%%.*}" ]; then
    echo "==> ${name%%.*} already extracted, skipping"
    return
  fi
  if [ ! -f "$name" ]; then
    echo "==> downloading $name"
    curl -L --fail --progress-bar -o "$name" "$ZENODO/$name?download=1"
  fi
  echo "==> extracting $name"
  case "$name" in
    *.tar.gz) mkdir -p "${name%%.*}" && tar -xzf "$name" -C "${name%%.*}" --strip-components=0 ;;
    *.zip)    unzip -q -o "$name" -d "${name%%.*}" ;;
  esac
}

fetch "OpenStack.tar.gz"

if [ "${WITH_BGL:-1}" = "1" ]; then
  fetch "BGL.tar.gz"
else
  echo "==> skipping BGL (set WITH_BGL=1 to include it)"
fi

echo
echo "done. contents of $DATA_DIR:"
ls -la
echo
echo "Next:"
echo "  python scripts/run_pipeline.py --dataset openstack \\"
echo "      --logs '$DATA_DIR/OpenStack/*.log' \\"
echo "      --labels '$DATA_DIR/OpenStack/anomaly_labels.txt' \\"
echo "      --out data/processed/openstack -v"
