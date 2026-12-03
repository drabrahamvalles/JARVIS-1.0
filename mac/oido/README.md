# Oído de JARVIS («Hey JARVIS» en la Mac)

Programa en segundo plano que escucha el micrófono de la Mac. Cuando oye «Jarvis», toma
lo que se dijo después («Jarvis, ¿qué tengo mañana?»), espera 1.5 s de silencio, lo manda
a `POST /ask` y lee la respuesta en voz alta. No hace sonido de confirmación. Mientras
habla no escucha.

## Conversación natural

- **Solo «Jarvis»:** contesta algo corto («¿Sí, señor?», «Dígame, doctor») y durante 6
  segundos lo que diga cuenta como pregunta, sin repetir «Jarvis».
- **Después de cada respuesta** (y de cada «Claro, yo me encargo»): durante 3 segundos lo
  que digas cuenta sin decir «Jarvis», como en una plática («Nada, señor» → «entonces
  agrega…»). Si no empiezas a hablar en ese tiempo, vuelve a esperar «Jarvis».
- **Si JARVIS te preguntó algo** («¿Lo envío?»): te da 8 segundos para contestar, y
  «sí, gracias» cuenta como «sí».
- **Para callarlo:** «gracias», «listo», «sí, gracias», «es todo», «eso es todo», «nada
  más», «adiós», «hasta luego», «déjalo así» (con o sin «Jarvis»). No contesta, no va al
  servidor y vuelve a esperar «Jarvis».
- **«¿Estás ahí?», «¿estás despierto?», «¿me escuchas?»:** contesta al instante, sin ir al
  servidor («Sí, señor, aquí estoy», «Para usted, siempre, doctor»…).

## También

- **Abrir cosas, ya o a una hora:** «Jarvis, abre YouTube» lo abre en cuanto JARVIS
  contesta; «a las 4 tenme abierto UWorld y Anki» a esa hora, con «Doctor, ya le dejé
  listo lo de las 16:00». Las páginas van a Safari salvo que él diga otro navegador
  («ábrelo en Chrome»). Pregunta al servidor cada minuto (`GET /mac/tareas`) y justo
  después de cada respuesta. Si la Mac estaba cerrada, lo hace al abrirla (hasta 2 horas
  después).
- **Recados de WhatsApp:** si él usó la Mac en los últimos 5 minutos, pide los recados
  (`GET /recados`). Antes de hablar escucha 20 segundos con el clasificador de sonidos de
  Apple, **sin transcribir**, solo para saber si se oye voz (conversación) o música. Si
  hay conversación, no habla, lo reporta y vuelve a intentar en 10 minutos (si es
  urgente, el servidor manda la notificación «JARVIS urgente»). Si no, dice los recados,
  pregunta «¿Me escuchó?» y durante 10 segundos espera un «sí», «ya» u «ok».
  Mientras la Mac se encarga, el iPhone no los repite.
- Una tele o un video con diálogo pueden contar como conversación: en la duda, no
  interrumpe.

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
{"url": "https://…run.app", "idioma": "es-MX", "silencio": 1.5, "voz": null, "escucha": 20}
```

- `silencio`: segundos callado para dar la pregunta por terminada.
- `voz`: nombre para `say -v` (por ejemplo `"Paulina"`); `null` usa la voz del sistema.
- `escucha`: segundos que escucha antes de dar un recado (20 si no se pone).

Después de cambiarla: `launchctl kickstart -k gui/$(id -u)/com.jarvis.oido`.

## Problemas

- **No pidió permisos:** apágalo (abajo), corre `open ~/.jarvis/JarvisOido.app`, acepta
  los permisos, ciérralo con `pkill -x jarvis-oido` y vuelve a correr el instalador. Nunca
  lo dejes abierto con `open` y con launchd a la vez: contestaría dos veces.
- **No responde:** revisa `tail ~/.jarvis/oido.log`.
- **Apagar:** `launchctl bootout gui/$(id -u)/com.jarvis.oido`.
- **Desinstalar:** apágalo y borra `~/Library/LaunchAgents/com.jarvis.oido.plist` y
  `~/.jarvis/JarvisOido.app`.
