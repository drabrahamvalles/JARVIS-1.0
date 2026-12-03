# Privacidad de JARVIS

JARVIS es un asistente personal de uso privado. Lo usa una sola persona, su
autor, el Dr. Abraham Valles. No es un servicio público ni tiene otros usuarios.

## Qué datos usa

- **Gmail (`gmail.readonly` y `gmail.send`).** Busca y lee correos cuando el
  usuario se lo pide por voz, para resumirlos. Envía un correo nuevo solo
  cuando el usuario lo dicta y después confirma con un «sí» explícito. No
  borra, no archiva y no modifica correos. Tres veces al día revisa los correos
  nuevos marcados como importantes para agendar citas y fechas límite; para eso
  el texto de esos correos se manda a la API de OpenAI, sin guardarse. Los
  correos que parecen clínicos no se mandan: solo se avisa quién los envió.
- **Google Calendar.** Consulta, crea y borra eventos en los calendarios que el
  usuario compartió con la cuenta de servicio del proyecto. Borra cuando él lo pide,
  sin confirmación (Google Calendar los guarda 30 días en su Papelera).
- **WHOOP (solo lectura).** Lee la recuperación, el sueño, los ciclos y el
  esfuerzo para el briefing de la mañana y para preguntas como «¿cómo dormí?».
  No escribe nada en WHOOP. El token de acceso se guarda en Firestore porque
  WHOOP lo renueva en cada uso.
- **Ubicación aproximada** del iPhone, para la zona horaria, el clima y los avisos
  de salida. Se guarda solo la última, y con ella y el lugar del evento se le pide
  a Google Maps el tiempo de camino.
- **WhatsApp.** Un programa en una Mac del usuario lee el archivo local de WhatsApp
  (sin conectarse a WhatsApp). Solo salen de la Mac los mensajes que mencionan fecha u
  hora, con algo de contexto, y nunca los chats que él excluya. Al modelo le llega el
  nombre del autor solo si su número está guardado en los Contactos del usuario (y si es
  un familiar conocido, como «su mamá»); un número no guardado llega como «alguien», sin
  nombre ni número. Si un chat parece clínico, no le llega al modelo.
- **Recados.** Las invitaciones de WhatsApp que el usuario no ha contestado se guardan
  hasta que él dice que las escuchó o hasta que pasa la fecha. Para decidir cuándo
  decírselas, JARVIS usa su calendario, su ubicación y si tiene activado un modo
  Concentración. Las urgentes, si está ocupado, le llegan como correo a su propia cuenta (su iCloud o su Gmail)
  («JARVIS urgente»), sin voz.
- **Familia.** Cómo tiene guardados en sus contactos a su mamá, papá, hermanas y novia,
  solo para decir «su mamá» en los recados.
- **Historial de ubicación.** Para aprender los lugares frecuentes, JARVIS guarda
  la ubicación del iPhone unas cuantas veces al día durante 60 días y después la
  borra sola. Solo se usa para los patrones y los avisos de salida.
- **Expediente.** Lo que el usuario le pide recordar (rutinas, personas, lugares
  frecuentes) se guarda en Firestore y se le pasa al modelo en cada pregunta para
  personalizar las respuestas. Él puede consultarlo y borrar cualquier dato.
- **Micrófono de la Mac («Hey JARVIS»).** Un programa en la Mac escucha el micrófono y
  convierte la voz en texto dentro de la propia Mac, sin mandar el audio a ningún lado.
  Solo cuando oye «Jarvis» manda al servidor el texto de lo que se dijo después. No guarda
  audio ni transcripciones. Antes de dar un recado escucha 20 segundos solo para saber si
  se oye voz o música (sin convertir nada a texto); al servidor solo le dice «ocupado» o
  no.
- **Tareas en la Mac.** Lo que el usuario pide abrir a cierta hora (direcciones web y
  nombres de apps) se guarda hasta que se abre o hasta 2 horas después de la hora.
- **Avisos de voz.** Los avisos de salida son correos de JARVIS a la propia
  cuenta del usuario («Aviso de JARVIS»), que un Atajo del iPhone lee en voz
  alta. No salen a nadie más.
- **Tiempo extra al llegar.** Para calcular cuándo salir, el título y el lugar del
  evento (y lo que él pidió recordar) se mandan una vez a la API de OpenAI para estimar
  cuánto tarda en estacionarse, caminar y hacer filas. No se guarda nada más que los
  minutos estimados.

## Dónde se procesan

- El servidor corre en Google Cloud Run, dentro del proyecto del autor.
- Para redactar las respuestas, el texto de la pregunta y los datos necesarios
  se envían a la API de OpenAI.
- La memoria de la conversación (cada pregunta con su respuesta) se guarda en
  Firestore y se borra sola a los 7 días. Si una respuesta resumió un correo,
  ese resumen se borra con ella.
- El texto completo de los correos no se guarda en ninguna base de datos: solo
  se lee en el momento de la consulta. Un borrador por enviar se guarda 10
  minutos mientras el usuario lo confirma y después se borra.

## Qué no hace

- No vende, comparte ni publica datos.
- No usa los datos de Google para entrenar modelos ni para publicidad.
- Cumple la Política de Datos del Usuario de los Servicios de las APIs de
  Google, incluidos los requisitos de uso limitado.

## Revocar el acceso

En myaccount.google.com → Seguridad → «Apps de terceros con acceso a tu
cuenta» → JARVIS → «Quitar acceso». Después de eso, JARVIS ya no puede leer
ni enviar correos. Para WHOOP: app de WHOOP → Configuración → apps conectadas
→ JARVIS → desconectar.

Contacto: abrahamvalles620@gmail.com
