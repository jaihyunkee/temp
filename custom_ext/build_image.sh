#!/bin/bash
#
# Build the closed-network image and package it for carry-in.
#
# Run this on a machine WITH internet access. The build pulls apt packages,
# PyPI wheels, pdf.js and a git dependency, so it cannot run inside the closed
# network - only the resulting tar goes in.
#
#   ./custom_ext/build_image.sh [tag]     default tag: kotaemon-pgvector:1.0
#
set -euo pipefail

cd "$(dirname "$0")/.."

TAG="${1:-kotaemon-pgvector:1.0}"
OUT="$(echo "$TAG" | tr ':/' '-').tar.gz"

if ! command -v docker >/dev/null; then
    echo "error: docker not found. This script needs a working docker daemon." >&2
    exit 1
fi

# .env holds real credentials and is excluded via .dockerignore. Verify that,
# because a stale ignore file would bake the keys into a layer where they stay
# recoverable even after a later COPY overwrites the file.
if [ -f .env ] && ! grep -qx '\.env' .dockerignore; then
    echo "error: .env exists but is not listed in .dockerignore." >&2
    echo "       Building now would embed your credentials in the image." >&2
    exit 1
fi

echo "building $TAG (target: closed)"
docker build --target closed -t "$TAG" .

echo "saving to $OUT"
docker save "$TAG" | gzip > "$OUT"
sha256sum "$OUT" > "$OUT.sha256"

cat <<EOF

done.
  image:    $TAG
  archive:  $OUT  ($(du -h "$OUT" | cut -f1))
  checksum: $OUT.sha256

Carry in $OUT, $OUT.sha256 and your filled-in .env, then:

  sha256sum -c $OUT.sha256
  gunzip -c $OUT | docker load
  docker run -d --name kotaemon -p 7860:7860 \\
      -v "\$PWD/.env:/app/.env:ro" \\
      -v kotaemon-data:/app/ktem_app_data \\
      $TAG

Then check 'docker logs kotaemon' - the preflight warnings must all be gone.
EOF
