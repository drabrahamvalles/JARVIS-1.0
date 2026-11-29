# Atajos: avisos de voz, preguntas de JARVIS y ubicación

## 1. Avisos y preguntas en voz

JARVIS se manda un correo con el asunto «Aviso de JARVIS» cuando toca salir o cuando
quiere preguntar algo. Esta automatización lo lee en voz alta y, si es pregunta,
escucha la respuesta.

Requisito: la cuenta de Gmail conectada a JARVIS debe estar en la app **Mail** del
iPhone (Configuración → Apps → Mail → Cuentas).

1. Atajos → **Automatización** → **+** → **Correo**.
2. **Remitente:** la cuenta de Gmail de JARVIS. **Asunto contiene:** `Aviso de JARVIS`.
3. **Ejecutar inmediatamente**, sin **Notificar al ejecutar**.
4. Acciones:
   1. **Obtener detalles de correo** → *Cuerpo*.
   2. **Leer texto** → el cuerpo, **Voz 2**, Español (México), «Esperar hasta que
      termine» encendido.
   3. **Obtener ubicación actual** (precisión Óptima) → **Obtener contenido de URL**
      `POST /ubicacion` con `{"lat": …, "lon": …, "motivo": "aviso"}`. Así JARVIS sabe
      si ya salió antes de decirle «ya va tarde».
   4. **Si** el cuerpo **contiene** `?`:
      1. **Dictar texto**.
      2. **Obtener ubicación actual** (precisión Óptima).
      3. **Obtener contenido de URL** → `POST /ask` igual que el Atajo JARVIS, con el
         texto dictado, lat y lon.
      4. **Obtener valor del diccionario** `respuesta` → **Leer texto** con Voz 2.
5. Prueba: con el iPhone bloqueado, mandarse un correo con ese asunto desde la misma
   cuenta. Debe leerlo en voz alta.

## 2. Ubicación automática (para aprender lugares)

Una automatización por horario; cada una corre el mismo atajo «JARVIS Ubicación».

Atajo «JARVIS Ubicación»:
1. **Obtener ubicación actual** (precisión **Óptima**).
2. **Obtener contenido de URL** → `POST https://<URL_CLOUD_RUN>/ubicacion`, encabezado
   `Authorization: Bearer <JARVIS_TOKEN>`, cuerpo JSON `{"lat": Latitud, "lon": Longitud}`.

Automatizaciones (Atajos → Automatización → **+** → **Hora del día**), todas con
**Ejecutar inmediatamente**: 8:00, 11:00, 14:00, 17:00, 20:00 y 22:30.

Para que la ubicación sea exacta: Configuración → Privacidad y seguridad → Localización →
Atajos → **Ubicación exacta** encendida.

## 3. Al conectarse al carro

Atajos → Automatización → **+** → **CarPlay** → **Se conecta** → **Ejecutar
inmediatamente**. Acción: **Obtener contenido de URL** → `POST /ubicacion` con el token
y el cuerpo `{"motivo": "carro"}`. Con eso JARVIS ya no le dice «ya va tarde».

## 4. Modos de Concentración (para que JARVIS no interrumpa)

Cuando hay un modo Concentración activo, JARVIS no da recados en voz alta. Si uno es
urgente (el plan es en menos de 2 horas), solo manda la notificación «JARVIS urgente».

Hacer dos automatizaciones por cada modo que uses (Trabajo, No molestar, Personal…):

1. Atajos → **Automatización** → **+** → **Concentración** → elige el modo → **Al
   activarse** → **Ejecutar inmediatamente**.
2. Acción: **Obtener contenido de URL** → `POST https://<URL_CLOUD_RUN>/disponibilidad`,
   encabezado `Authorization: Bearer <JARVIS_TOKEN>`, cuerpo JSON
   `{"concentracion": true}`.
3. Repite con **Al desactivarse** y el cuerpo `{"concentracion": false}`.

## 5. Al ponerse los AirPods (buen momento para los recados)

Atajos → **Automatización** → **+** → **Bluetooth** → tus AirPods → **Se conecta** →
**Ejecutar inmediatamente**. Acción: **Obtener contenido de URL** → `POST
/disponibilidad` con el token y el cuerpo `{"audifonos": true}`. Si hay recados
pendientes, JARVIS los dice en ese momento (solo los oye él).

## 6. Notificación «JARVIS urgente»

No hay que hacer otro Atajo: es un correo normal que la automatización del punto 1 no lee
(su asunto no dice «Aviso de JARVIS»). Solo revisa que la app **Mail** tenga las
notificaciones activadas para la cuenta de Gmail de JARVIS (Configuración → Notificaciones
→ Mail).
