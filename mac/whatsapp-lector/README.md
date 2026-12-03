# Lector de WhatsApp (fase 5.3)

Programa pequeño en Swift que corre en una Mac siempre prendida. Lee el archivo local
de WhatsApp para Mac (`ChatStorage.sqlite`) sin conectarse a WhatsApp: no hay riesgo
de bloqueo y no cuesta nada.

## Qué hace

1. Cada 30 minutos (launchd; si la Mac estaba dormida, corre al despertar) copia el
   archivo a una carpeta temporal y lee los mensajes nuevos.
2. Salta los chats de `excluir` en `~/.jarvis/whatsapp.json` (por ejemplo, chats de
   pacientes).
3. Se queda solo con los mensajes que mencionan una fecha u hora («mañana», «el
   jueves», «a las 7», «19:00») y les agrega hasta 3 mensajes anteriores y 2
   posteriores del mismo chat como contexto. Lo demás no sale de la Mac.
4. De cada mensaje agrega el autor **solo si su número está guardado en Contactos**
   (compara los últimos 10 dígitos con la copia local de Contactos de la Mac) y, en
   grupos, el nombre del grupo. Un número no guardado va sin nombre ni número. El nombre
   de un chat individual no sale de la Mac.
5. Lo manda a `POST /whatsapp/mensajes`. El servidor salta lo clínico, traduce a los
   familiares conocidos («su mamá»), agenda lo que él aceptó y guarda las invitaciones
   sin contestar como recados.

Si WhatsApp identifica a un autor de grupo con un código «@lid» en lugar de su teléfono,
no se puede comparar con Contactos y ese autor va como «alguien».

## Instalar

1. WhatsApp para Mac con sesión iniciada (vinculado al iPhone).
2. `xcode-select --install` si no hay `swiftc`.
3. `mac/whatsapp-lector/instalar.sh '<PROYECTO>' '<URL_CLOUD_RUN>'`
4. Configuración del Sistema → Privacidad y seguridad → **Acceso total al disco** →
   **+** → `~/.jarvis/bin/whatsapp-lector` (Cmd+Shift+G y pega la ruta).
5. Prueba: `~/.jarvis/bin/whatsapp-lector --revisar`. Solo muestra las tablas, los
   conteos, cuántos autores de grupo tienen teléfono y cuántos contactos con teléfono
   hay; no manda nada ni muestra nombres.

## Instalar en una Mac vieja (Intel, sin Xcode ni gcloud)

Para una Mac que no puede instalar las herramientas de Xcode (por ejemplo, una MacBook Air
2017 con macOS 12):

1. **En la Mac nueva:** `mac/whatsapp-lector/empaquetar-intel.sh '<URL_CLOUD_RUN>'`.
   Compila para Intel y macOS 12 y deja la carpeta `~/Desktop/JARVIS-WhatsApp` con el
   programa, el instalador y la URL (sin token).
2. Copia el token al portapapeles en la Mac nueva (no se muestra):
   `gcloud secrets versions access latest --secret=JARVIS_TOKEN --project=<PROYECTO> | tr -d '\n' | pbcopy`.
   Con la misma cuenta de Apple, el portapapeles pasa a la Mac vieja.
3. Pasa la carpeta por **AirDrop** a la Mac vieja (queda en Descargas).
4. **En la Mac vieja**, Terminal: `sh ~/Downloads/JARVIS-WhatsApp/instalar.sh` y pega el
   token cuando lo pida (no se ve). El instalador lo guarda en el Llavero y borra el
   portapapeles. En la Mac nueva bórralo también: `printf '' | pbcopy`.
5. Preferencias del Sistema → Seguridad y privacidad → Privacidad → **Acceso total al
   disco** → candado → **+** → Cmd+Shift+G → `~/.jarvis/bin/whatsapp-lector`.
6. Prueba: `~/.jarvis/bin/whatsapp-lector --revisar` (no manda nada).

## Datos

- El token de JARVIS vive en el Llavero (servicio `jarvis`, cuenta `token`).
- `~/.jarvis/whatsapp-estado.json` guarda el último mensaje revisado.
- La primera corrida revisa solo las últimas 24 horas.
- Registro en `~/.jarvis/whatsapp.log` (solo conteos, sin contenido).
