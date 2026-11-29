#!/bin/sh
# Instala el oído de JARVIS («Hey JARVIS») en esta Mac.
# Uso: mac/oido/instalar.sh '<PROYECTO>' '<URL_CLOUD_RUN>'
# Requiere: Xcode Command Line Tools (swiftc) y gcloud con sesión.
set -eu

project="${1:-}"
url="${2:-}"
if [ -z "$project" ] || [ -z "$url" ]; then
    printf 'Uso: %s <PROYECTO> <URL_CLOUD_RUN>\n' "$0" >&2
    exit 2
fi
case "$url" in
    https://*) ;;
    *) printf 'La URL debe empezar con https://\n' >&2; exit 2 ;;
esac
case "$url" in
    *'"'* | *'\'* | *' '*) printf 'La URL no es válida.\n' >&2; exit 2 ;;
esac

here="$(cd "$(dirname "$0")" && pwd)"
# Va dentro de una app (sin ícono) para que macOS muestre los permisos con su nombre.
app="$HOME/.jarvis/JarvisOido.app"
bin="$app/Contents/MacOS/jarvis-oido"
label="com.jarvis.oido"
plist="$HOME/Library/LaunchAgents/$label.plist"

launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true

mkdir -p "$app/Contents/MacOS" "$HOME/Library/LaunchAgents"
cp "$here/Info.plist" "$app/Contents/Info.plist"
swiftc -O "$here/main.swift" -o "$bin"
codesign --force --sign - "$app"
"$bin" --autoprueba

if [ ! -f "$HOME/.jarvis/oido.json" ]; then
    printf '{"url": "%s", "idioma": "es-MX"}\n' "$url" > "$HOME/.jarvis/oido.json"
fi

# El token va al Llavero, nunca a un archivo. Se vuelve a crear para que este programa
# (y el lector de WhatsApp, si está en esta Mac) lo puedan leer sin preguntar.
token="$(gcloud secrets versions access latest --secret=JARVIS_TOKEN --project="$project")"
set -- -T "$bin"
if [ -x "$HOME/.jarvis/bin/whatsapp-lector" ]; then
    set -- "$@" -T "$HOME/.jarvis/bin/whatsapp-lector"
fi
security delete-generic-password -s jarvis -a token >/dev/null 2>&1 || true
security add-generic-password -s jarvis -a token -w "$token" "$@" >/dev/null
unset token

cat > "$plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>$label</string>
    <key>ProgramArguments</key><array><string>$bin</string></array>
    <key>RunAtLoad</key><true/>
    <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
    <key>ThrottleInterval</key><integer>60</integer>
    <key>ProcessType</key><string>Interactive</string>
    <key>LimitLoadToSessionType</key><string>Aqua</string>
    <key>StandardOutPath</key><string>$HOME/.jarvis/oido.log</string>
    <key>StandardErrorPath</key><string>$HOME/.jarvis/oido.log</string>
</dict>
</plist>
PLIST

launchctl bootstrap "gui/$(id -u)" "$plist"

printf 'Listo. macOS va a pedir permiso de Reconocimiento de voz, Micrófono y Recordatorios\n'
printf 'para «JARVIS Oído»: acepta los tres. Después di: «Jarvis, ¿qué hora es?»\n'
printf 'Registro: %s\n' "$HOME/.jarvis/oido.log"
