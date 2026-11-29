# Oído de JARVIS («Hey JARVIS» en la Mac)

Programa en segundo plano que escucha el micrófono de la Mac. Cuando oye «Jarvis», toma
lo que se dijo después («Jarvis, ¿qué tengo mañana?»), espera 1.5 s de silencio, lo manda
a `POST /ask` y lee la respuesta en voz alta. No hace sonido de confirmación. Mientras
habla no escucha.

## Privacidad

- La voz se convierte en texto **dentro de la Mac** (reconocimiento de Apple sin servidor).
  Si el español no se puede reconocer localmente, el programa no escucha.
- Al servidor solo llega el texto que viene después de «Jarvis».
- El registro `~/.jarvis/oido.log` guarda eventos (pregunta enviada, errores), nunca lo que
  se dijo ni la respuesta.
- El token se lee del Llavero (servicio `jarvis`, cuenta `token`).
- Mientras escucha, macOS muestra el punto naranja del micrófono en la barra de menús.

## Instalar

```sh
mac/oido/instalar.sh '<PROYECTO>' '<URL_CLOUD_RUN>'
```

Compila, firma la app localmente, corre la autoprueba, guarda la configuración en
`~/.jarvis/oido.json`, pone el token en el Llavero y deja el programa arrancando solo al
iniciar sesión. macOS pide tres permisos para «JARVIS Oído»: Reconocimiento de voz,
Micrófono y Recordatorios. Cada vez que se reinstala, macOS puede volver a pedirlos.

Antes de instalar:

1. **Dictado en español:** Ajustes del Sistema → Teclado → Dictado → activado, idioma
   Español (México). Así macOS descarga el reconocimiento local.
2. **Voz:** Ajustes del Sistema → Accesibilidad → Contenido leído → Voz del sistema → una
   voz en español (por ejemplo, una voz de Siri en español). Esa es la voz de JARVIS.

## Configuración (`~/.jarvis/oido.json`)

```json
{"url": "https://…run.app", "idioma": "es-MX", "silencio": 1.5, "voz": null}
```

- `silencio`: segundos callado para dar la pregunta por terminada.
- `voz`: nombre para `say -v` (por ejemplo `"Paulina"`); `null` usa la voz del sistema.

Después de cambiarla: `launchctl kickstart -k gui/$(id -u)/com.jarvis.oido`.

## Problemas

- **No pidió permisos:** apágalo (abajo), corre `open ~/.jarvis/JarvisOido.app`, acepta
  los permisos, ciérralo con `pkill -x jarvis-oido` y vuelve a correr el instalador. Nunca
  lo dejes abierto con `open` y con launchd a la vez: contestaría dos veces.
- **No responde:** revisa `tail ~/.jarvis/oido.log`.
- **Apagar:** `launchctl bootout gui/$(id -u)/com.jarvis.oido`.
- **Desinstalar:** apágalo y borra `~/Library/LaunchAgents/com.jarvis.oido.plist` y
  `~/.jarvis/JarvisOido.app`.
