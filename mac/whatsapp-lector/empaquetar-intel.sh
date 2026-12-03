#!/bin/sh
# Corre en la Mac nueva (Apple Silicon). Compila el lector de WhatsApp para una Mac con
# procesador Intel y macOS 12 o más nuevo, y arma una carpeta lista para pasar por AirDrop.
# Así la Mac vieja no necesita las herramientas de Xcode ni gcloud.
#
# Uso: mac/whatsapp-lector/empaquetar-intel.sh '<URL_CLOUD_RUN>' [carpeta_de_salida]
# Por defecto la carpeta queda en el Escritorio: ~/Desktop/JARVIS-WhatsApp
set -eu

url="${1:-}"
out="${2:-$HOME/Desktop/JARVIS-WhatsApp}"
case "$url" in
    https://*) ;;
    *) printf 'Uso: %s <URL_CLOUD_RUN> [carpeta]\n' "$0" >&2; exit 2 ;;
esac

here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$out"

# Intel (x86_64) y macOS 12 Monterey: la MacBook Air 2017.
swiftc -O -target x86_64-apple-macos12 "$here/main.swift" -o "$out/whatsapp-lector"
# Firma local (sin cuenta de desarrollador) para que el Llavero lo reconozca siempre igual.
codesign --force --sign - "$out/whatsapp-lector"
lipo -archs "$out/whatsapp-lector"

cp "$here/instalar-mac-vieja.sh" "$out/instalar.sh"
chmod 755 "$out/instalar.sh" "$out/whatsapp-lector"
printf '%s\n' "$url" > "$out/url.txt"

printf 'Listo: %s\nPásala por AirDrop a la Mac vieja y ahí corre: sh ~/Downloads/%s/instalar.sh\n' \
    "$out" "$(basename "$out")"
