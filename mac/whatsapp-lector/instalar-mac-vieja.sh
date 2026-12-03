#!/bin/sh
# Corre en la Mac vieja (la que se queda prendida en casa), dentro de la carpeta que armó
# empaquetar-intel.sh. No compila nada y no necesita gcloud.
#
# Uso: sh instalar.sh
# Pide el token de JARVIS sin mostrarlo y lo guarda solo en el Llavero.
set -eu

here="$(cd "$(dirname "$0")" && pwd)"
src="$here/whatsapp-lector"
bin="$HOME/.jarvis/bin/whatsapp-lector"
url="$(tr -d ' \r\n' < "$here/url.txt")"

[ -f "$src" ] || { printf 'No encuentro whatsapp-lector junto a este instalador.\n' >&2; exit 2; }
case "$url" in
    https://*) ;;
    *) printf 'url.txt no tiene una dirección https válida.\n' >&2; exit 2 ;;
esac
if [ ! -d "$HOME/Library/Group Containers/group.net.whatsapp.WhatsApp.shared" ]; then
    printf 'Aviso: no veo los datos de WhatsApp. Abre WhatsApp e inicia sesión antes de probar.\n'
fi

mkdir -p "$HOME/.jarvis/bin" "$HOME/Library/LaunchAgents"
cp "$src" "$bin"
# Lo que llega por AirDrop viene marcado como «descargado»; se quita la marca para que
# macOS lo deje correr solo cada 30 minutos.
xattr -c "$bin" 2>/dev/null || true
chmod 755 "$bin"

if [ ! -f "$HOME/.jarvis/whatsapp.json" ]; then
    printf '{"url": "%s", "excluir": []}\n' "$url" > "$HOME/.jarvis/whatsapp.json"
fi

# El token: se pega sin que se vea y va directo al Llavero, nunca a un archivo.
trap 'stty echo 2>/dev/null || true' EXIT
trap 'exit 130' INT TERM
printf 'Pega el token de JARVIS y presiona Enter (no se verá nada al pegar): '
stty -echo
IFS= read -r token || true
stty echo
printf '\n'
token="$(printf '%s' "$token" | tr -d ' \r\n')"
[ -n "$token" ] || { printf 'No se pegó ningún token; vuelve a correr el instalador.\n' >&2; exit 2; }
security delete-generic-password -s jarvis -a token >/dev/null 2>&1 || true
security add-generic-password -s jarvis -a token -w "$token" -T "$bin" >/dev/null
unset token
# Borra el token del portapapeles de esta Mac.
printf '' | pbcopy

plist="$HOME/Library/LaunchAgents/com.jarvis.whatsapp.plist"
cat > "$plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>com.jarvis.whatsapp</string>
    <key>ProgramArguments</key><array><string>$bin</string></array>
    <!-- Cada 30 minutos (si la Mac estaba dormida, corre al despertar). -->
    <key>StartInterval</key><integer>1800</integer>
    <key>RunAtLoad</key><true/>
    <key>StandardOutPath</key><string>$HOME/.jarvis/whatsapp.log</string>
    <key>StandardErrorPath</key><string>$HOME/.jarvis/whatsapp.log</string>
</dict>
</plist>
PLIST

launchctl bootout "gui/$(id -u)/com.jarvis.whatsapp" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$plist"

printf '\nInstalado. Falta un permiso:\n'
printf '  Preferencias del Sistema → Seguridad y privacidad → Privacidad → Acceso total al disco\n'
printf '  → candado → + → Cmd+Shift+G → pega: %s\n' "$bin"
printf 'Después prueba (no manda nada): %s --revisar\n' "$bin"
