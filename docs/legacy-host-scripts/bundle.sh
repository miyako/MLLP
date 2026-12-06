#!/usr/bin/env bash
# bundle.sh — builds the mllp CLI binaries and places them inside the
# 4D component's Resources/bin/ directory, ready for packaging.
#
# Usage:
#   ./host-4d/scripts/bundle.sh
#
# Outputs:
#   host-4d/component/mllp/Resources/bin/macOS/mllp          (universal binary)
#   host-4d/component/mllp/Resources/bin/Windows/mllp.exe    (x64)
#   host-4d/component/mllp/Resources/bin/version.json

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
BIN_DIR="$REPO_ROOT/host-4d/component/mllp/Resources/bin"

echo "==> Building mllp CLI binaries"

# macOS arm64
echo "  macOS arm64..."
CGO_ENABLED=0 GOOS=darwin GOARCH=arm64 \
  go build -C "$REPO_ROOT" -trimpath -ldflags="-s -w" \
  -o "$BIN_DIR/macOS/mllp-arm64" ./cmd/mllp

# macOS amd64
echo "  macOS amd64..."
CGO_ENABLED=0 GOOS=darwin GOARCH=amd64 \
  go build -C "$REPO_ROOT" -trimpath -ldflags="-s -w" \
  -o "$BIN_DIR/macOS/mllp-amd64" ./cmd/mllp

# macOS universal binary
echo "  macOS universal..."
lipo -create -output "$BIN_DIR/macOS/mllp" \
  "$BIN_DIR/macOS/mllp-arm64" \
  "$BIN_DIR/macOS/mllp-amd64"
rm "$BIN_DIR/macOS/mllp-arm64" "$BIN_DIR/macOS/mllp-amd64"
chmod +x "$BIN_DIR/macOS/mllp"

# Windows x64
echo "  Windows x64..."
CGO_ENABLED=0 GOOS=windows GOARCH=amd64 \
  go build -C "$REPO_ROOT" -trimpath -ldflags="-s -w" \
  -o "$BIN_DIR/Windows/mllp.exe" ./cmd/mllp

# SHA-256 checksums
echo "==> Computing checksums"
(cd "$BIN_DIR" && shasum -a 256 macOS/mllp Windows/mllp.exe) > "$BIN_DIR/SHA256SUMS"

# Version manifest
CLI_VERSION=$(cd "$REPO_ROOT" && go run ./cmd/mllp version 2>/dev/null | python3 -c "import sys,json; print(json.load(sys.stdin)['version'])" 2>/dev/null || echo "unknown")

cat > "$BIN_DIR/version.json" <<EOF
{
  "cliVersion": "$CLI_VERSION",
  "protocolVersion": 1,
  "platforms": ["macOS-universal", "Windows-x64"],
  "builtAt": "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
}
EOF

echo ""
echo "==> Done"
echo "    macOS:   $BIN_DIR/macOS/mllp"
echo "    Windows: $BIN_DIR/Windows/mllp.exe"
echo "    SHA256:  $BIN_DIR/SHA256SUMS"
echo "    Version: $BIN_DIR/version.json"
