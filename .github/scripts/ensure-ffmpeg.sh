#!/usr/bin/env bash
set -euo pipefail
if command -v ffmpeg >/dev/null && command -v ffprobe >/dev/null; then
  exit 0
fi

# Some hosted images have only Microsoft's APT source. Use the Ubuntu archive
# with the runner's installed signing key and release codename.
. /etc/os-release
sources="$RUNNER_TEMP/iptv-ubuntu.sources"
cat > "$sources" <<EOF
Types: deb
URIs: https://archive.ubuntu.com/ubuntu
Suites: $VERSION_CODENAME ${VERSION_CODENAME}-updates ${VERSION_CODENAME}-security
Components: main universe
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg
EOF
options=(-o "Dir::Etc::sourcelist=$sources" -o "Dir::Etc::sourceparts=-" -o "Acquire::Retries=3")
sudo apt-get "${options[@]}" update
sudo apt-get "${options[@]}" install --no-install-recommends -y ffmpeg
ffmpeg -version >/dev/null
ffprobe -version >/dev/null
