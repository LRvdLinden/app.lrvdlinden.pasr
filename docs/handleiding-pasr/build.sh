#!/usr/bin/env bash
# Bouwt de Handleiding Pasr (PDF) opnieuw. Nodig: Node met Playwright (Chromium), Python 3 met pypdf.
#   bash docs/handleiding-pasr/build.sh
set -euo pipefail
cd "$(dirname "$0")"
node render.cjs
mkdir -p ../../website/handleiding
cp Handleiding-Pasr.pdf ../../website/handleiding/Handleiding-Pasr.pdf
echo "Klaar: docs/handleiding-pasr/Handleiding-Pasr.pdf en website/handleiding/"
