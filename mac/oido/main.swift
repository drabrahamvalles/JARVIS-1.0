// Oído de JARVIS: «Hey JARVIS» en la Mac.
//
// Escucha el micrófono todo el tiempo y convierte la voz en texto DENTRO de la Mac
// (reconocimiento de Apple sin servidor). Cuando oye «Jarvis», toma lo que se dijo después,
// espera a que el usuario se calle, lo manda a POST /ask y lee la respuesta en voz alta con
// la voz del sistema. No hace ningún sonido de confirmación (decisión del usuario, 28/11/2026).
// Mientras habla no escucha, para no oírse a sí mismo.
//
// Si la respuesta trae un recordatorio, lo guarda en la app Recordatorios (lista «Tareas»),
// igual que el Atajo del iPhone; iCloud lo pasa al iPhone.
//
// Órdenes («agenda…», «borra…»): dice «Claro, yo me encargo» al instante mientras el
// servidor trabaja; si salió bien no vuelve a hablar, y si falló dice qué pasó.
//
// Cada minuto (y justo después de contestar algo) pregunta al servidor:
// - GET /mac/tareas: si ya toca abrir algo («abre YouTube», «a las 4 tenme abierto…»),
//   abre las páginas en Safari (u otro navegador que él nombre) y las apps.
// - GET /recados (solo si él usó la Mac en los últimos 5 minutos): si hay recados de
//   WhatsApp, primero escucha 20 segundos con el clasificador de sonidos de Apple (sin
//   transcribir nada) para saber si está platicando con alguien. Si hay conversación, no
//   habla y lo reporta («ocupado»; si es urgente, el servidor manda la notificación en
//   silencio). Si no, dice los recados, pregunta «¿Me escuchó?» y escucha 10 segundos su
//   «sí».
//
// Privacidad: el audio nunca sale de la Mac. Si el idioma no se puede reconocer dentro de
// la Mac, el programa no escucha. Al servidor solo llega el texto después de «Jarvis».
// El registro (~/.jarvis/oido.log) no guarda lo que se dijo ni lo que se respondió.
//
// El token de JARVIS se lee del Llavero (servicio «jarvis», cuenta «token»).
//
// Uso:
//   jarvis-oido               escucha (así lo arranca launchd)
//   jarvis-oido --autoprueba  comprueba la detección de «Jarvis» con frases de ejemplo

import AVFoundation
import EventKit
import Foundation
import CoreGraphics
import Security
import SoundAnalysis
import Speech

let home = FileManager.default.homeDirectoryForCurrentUser
let configURL = home.appendingPathComponent(".jarvis/oido.json")
// Formas en que el reconocimiento en español puede escribir «Jarvis».
let wakeWords: Set<String> = [
    "jarvis", "yarvis", "jarbis", "yarbis", "harvis", "charvis", "jarvi", "jarviz", "yarviz",
    "jervis", "yervis", "jarbys", "jarvys", "yarbys", "javis", "jarwis", "garvis", "harbis",
    "charbis",
]
let maxCommandLength = 2000
// Si dice solo «Jarvis» y se calla, contesta «¿Sí, señor?» y escucha lo que siga (sin que
// repita «Jarvis») durante unos segundos.
let waitAfterBareWake: TimeInterval = 3
// La pregunta se da por terminada cuando el MICRÓFONO lleva ese silencio (el texto del
// reconocimiento llega con retraso y cortaba a media frase). Tope por si hay ruido.
let maxCommandSeconds: TimeInterval = 25
// Después de contestar escucha unos segundos sin que diga «Jarvis»: 3 normalmente, 8 si
// JARVIS le hizo una pregunta («¿Lo envío?») y 6 después de «¿Sí, señor?» o «Aquí estoy».
// Si no empieza a hablar en ese tiempo, vuelve a esperar «Jarvis».
let followUpWithin: TimeInterval = 3
let followUpAfterQuestion: TimeInterval = 8
let followUpAfterBareWake: TimeInterval = 6
// El texto de Apple llega con retraso: margen para reconocer que empezó a hablar a tiempo.
let followUpLag: TimeInterval = 1.5
// Despedidas («gracias», «es todo», «adiós, Jarvis»): se calla y deja de escuchar, sin ir
// al servidor. Toda la frase debe ser de estas palabras y llevar al menos una del núcleo.
let dismissCore: Set<String> = [
    "gracias", "listo", "todo", "adios", "bye", "bai", "nada", "luego", "dejalo", "seria",
    "chao", "chau",
]
let dismissWords: Set<String> = dismissCore.union(wakeWords).union([
    "si", "no", "es", "eso", "mas", "muchas", "mil", "hasta", "asi", "ok", "okay", "okey",
    "ya", "por", "ahora", "esta", "bien", "senor", "doctor", "oye", "hey",
])
// Si JARVIS le preguntó algo, «sí, gracias» u «ok, gracias» es un sí, no una despedida.
let affirmWords: Set<String> = ["si", "sip", "claro", "va", "ok", "okay", "okey", "dale", "sale"]
let bareReplies = ["¿Sí, señor?", "Dígame, doctor.", "¿Sí, Dr. Valles?", "Aquí estoy.", "A sus órdenes."]
// Órdenes («agenda…», «borra…», «abre…»): se contesta al instante, se hace en silencio y
// solo se vuelve a hablar si algo falló.
let ackReplies = [
    "Claro, yo me encargo.", "Enseguida, señor.", "Claro, doctor.", "Yo me encargo.",
    "Con gusto, Dr. Valles.", "Ahora mismo.",
]
let actionPrefixes = [
    "agend", "apunt", "anot", "borr", "elimin", "cancel", "quit", "abr", "recuerd", "pon",
    "crea", "guard", "olvid", "cierr", "mand", "envi", "program", "cambi", "muev", "fij",
    "agreg", "anad",
]
// Palabras que pueden ir antes de la orden («mañana recuérdame…», «oye, por favor agenda…»).
let actionLookahead = 4
// «¿Estás ahí?», «¿estás despierto?»: se contesta al instante, sin ir al servidor.
let presenceReplies = [
    "Sí, señor, aquí estoy.",
    "Para usted, siempre, doctor.",
    "Despierto y a sus órdenes, Dr. Valles.",
    "Aquí sigo, señor. Dígame.",
    "Nunca me voy muy lejos, doctor.",
    "Siempre, Dr. Valles.",
    "Presente, señor. Con los oídos bien abiertos.",
    "Aquí, doctor. ¿Qué se le ofrece?",
]
let presenceCore: Set<String> = [
    "estas", "despierto", "despierta", "escuchas", "oyes", "sigues", "andas", "ahi",
]
let presenceWords: Set<String> = presenceCore.union([
    "esta", "aqui", "alli", "me", "hola", "oye", "hey", "jarvis", "ya", "tu", "si", "por",
    "todavia", "aun", "sigue",
])
// Cada cuánto se reinicia el reconocimiento si no se ha dicho «Jarvis» (las tareas largas
// de Apple se cortan solas y el texto acumulado crece).
let restartEvery: TimeInterval = 50
// Cada cuánto pregunta al servidor por tareas y recados.
let pollEvery: TimeInterval = 60
// Se considera que él está en la Mac si la usó en los últimos 5 minutos.
let activeWithin: TimeInterval = 300
// Después de oír una conversación, no vuelve a intentar los recados en 10 minutos.
let busyBackoff: TimeInterval = 600
// Tiempo para contestar «sí» después de un recado.
let confirmWithin: TimeInterval = 10
// Navegadores que se pueden pedir por nombre (Safari si no dice ninguno).
let browsers: Set<String> = [
    "Safari", "Google Chrome", "Firefox", "Arc", "Microsoft Edge", "Brave Browser",
]
let yesWords: Set<String> = [
    "si", "sip", "ya", "ok", "okay", "okey", "listo", "enterado", "gracias", "va", "claro",
    "perfecto", "escuche", "entendido",
]

struct Config: Codable {
    let url: String
    var idioma: String?
    var voz: String?
    var silencio: Double?
    // Segundos que escucha antes de dar un recado.
    var escucha: Double?
}

func log(_ message: String) {
    let stamp = ISO8601DateFormatter().string(from: Date())
    print("\(stamp) \(message)")
    fflush(stdout)
}

// Código 1: launchd lo vuelve a intentar en un minuto. Código 0: se queda apagado.
func quit(_ message: String, code: Int32 = 1) -> Never {
    log(message)
    exit(code)
}

func fold(_ word: String) -> String {
    word.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: nil)
        .trimmingCharacters(in: CharacterSet.letters.inverted)
}

/// Lo que se dijo después de la última «Jarvis» («» si no ha dicho nada más),
/// o nil si todavía no se ha dicho «Jarvis».
func command(after transcript: String) -> String? {
    let words = transcript.split(whereSeparator: \.isWhitespace).map(String.init)
    guard let index = words.lastIndex(where: { wakeWords.contains(fold($0)) }) else {
        return nil
    }
    var rest = Substring(words[(index + 1)...].joined(separator: " "))
    let leading = CharacterSet.punctuationCharacters.union(.whitespaces)
    while let first = rest.unicodeScalars.first, leading.contains(first) {
        rest = rest.dropFirst()
    }
    return String(rest)
}

/// ¿Es una orden («agenda…», «bórrala», «abre YouTube») y no una pregunta?
func looksLikeAction(_ text: String) -> Bool {
    let words = text.split(whereSeparator: \.isWhitespace).prefix(actionLookahead)
    return words.contains { raw in
        let word = fold(String(raw))
        return actionPrefixes.contains(where: { word.hasPrefix($0) })
    }
}

/// ¿La respuesta de JARVIS termina con una pregunta para él?
func asksBack(_ answer: String) -> Bool {
    answer.trimmingCharacters(in: .whitespacesAndNewlines.union(.punctuationCharacters.subtracting(
        CharacterSet(charactersIn: "?")))).hasSuffix("?")
}

/// ¿Solo quiere saber si JARVIS está ahí? («¿Estás ahí?», «¿me escuchas?»)
func isPresenceCheck(_ text: String) -> Bool {
    let words = text.split(whereSeparator: \.isWhitespace).map { fold(String($0)) }
        .filter { !$0.isEmpty }
    guard !words.isEmpty, words.count <= 6 else { return false }
    return words.allSatisfy { presenceWords.contains($0) }
        && words.contains(where: { presenceCore.contains($0) })
}

/// ¿Se despide? («gracias», «listo», «eso es todo», «adiós, Jarvis»). Si JARVIS le hizo
/// una pregunta, «sí, gracias» cuenta como respuesta y no como despedida.
func isDismissal(_ text: String, answeringQuestion: Bool = false) -> Bool {
    let words = text.split(whereSeparator: \.isWhitespace).map { fold(String($0)) }
        .filter { !$0.isEmpty }
    guard !words.isEmpty, words.count <= 6 else { return false }
    if answeringQuestion && words.contains(where: { affirmWords.contains($0) }) { return false }
    return words.allSatisfy { dismissWords.contains($0) }
        && words.contains(where: { dismissCore.contains($0) })
}

/// Las últimas palabras antes de la última «Jarvis» («gracias, Jarvis» → «gracias,»).
func textBeforeWake(_ transcript: String) -> String? {
    let words = transcript.split(whereSeparator: \.isWhitespace).map(String.init)
    guard let index = words.lastIndex(where: { wakeWords.contains(fold($0)) }), index > 0
    else { return nil }
    return words[max(0, index - 4)..<index].joined(separator: " ")
}

/// ¿Contestó que sí escuchó el recado? «Sí», «ya lo escuché», «ok, gracias».
func confirms(_ transcript: String) -> Bool {
    let words = transcript.split(whereSeparator: \.isWhitespace).map { fold(String($0)) }
    if words.contains("no") || words.contains(where: { $0.hasPrefix("repit") }) { return false }
    return words.contains(where: { yesWords.contains($0) })
}

/// ¿Usó el teclado, el ratón o el trackpad en los últimos minutos?
func userActive() -> Bool {
    guard let anyInput = CGEventType(rawValue: ~0) else { return false }
    return CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: anyInput)
        < activeWithin
}

/// Cuenta, segundo a segundo, si lo que se oye es voz o música. No transcribe nada.
final class SoundCounter: NSObject, SNResultsObserving {
    private let lock = NSLock()
    private var total = 0
    private var speech = 0
    private var music = 0

    func request(_ request: SNRequest, didProduce result: SNResult) {
        guard let result = result as? SNClassificationResult else { return }
        let voice = result.classification(forIdentifier: "speech")?.confidence ?? 0
        let song = result.classification(forIdentifier: "music")?.confidence ?? 0
        lock.lock()
        total += 1
        if voice > 0.5 { speech += 1 }
        if song > 0.5 { music += 1 }
        lock.unlock()
    }

    func request(_ request: SNRequest, didFailWithError error: Error) {
        log("analisis_fallo")
    }

    /// Hay conversación si se oye voz buena parte del tiempo y no es sobre todo música.
    /// La tele o un video con diálogo pueden contar como conversación: así se equivoca
    /// hacia no interrumpir.
    var conversation: Bool {
        lock.lock()
        defer { lock.unlock() }
        guard total >= 5 else { return false }
        return Double(speech) / Double(total) >= 0.3 && Double(music) / Double(total) < 0.3
    }

    /// Solo conteos, para ajustar los umbrales con el registro; nunca contenido.
    var summary: String {
        lock.lock()
        defer { lock.unlock() }
        return "ventanas=\(total) voz=\(speech) musica=\(music)"
    }
}

/// Volumen (RMS) de un pedazo de audio del micrófono.
func level(_ buffer: AVAudioPCMBuffer) -> Float {
    guard let samples = buffer.floatChannelData?[0] else { return 0 }
    let count = Int(buffer.frameLength)
    guard count > 0 else { return 0 }
    var sum: Float = 0
    for index in 0..<count { sum += samples[index] * samples[index] }
    return (sum / Float(count)).squareRoot()
}

/// Quita marcas de formato que la voz leería en voz alta.
func spoken(_ text: String) -> String {
    text.replacingOccurrences(of: "[*#`_]", with: "", options: .regularExpression)
}

func selfTest() -> Never {
    let cases: [(String, String?)] = [
        ("Jarvis, ¿qué tengo mañana?", "qué tengo mañana?"),
        ("oye jarvis qué tengo mañana", "qué tengo mañana"),
        ("Hey Jarvis. Recuérdame llamar a mi papá", "Recuérdame llamar a mi papá"),
        ("JARVIS", ""),
        ("Yarvis, cómo dormí", "cómo dormí"),
        ("Javis elimina la misa de mañana", "elimina la misa de mañana"),
        ("hola Jarvis no, Jarvis cuál es mi agenda", "cuál es mi agenda"),
        ("estaba platicando con mi papá", nil),
        ("los jarvisitos", nil),
    ]
    var failures = 0
    for (input, expected) in cases {
        let got = command(after: input)
        if got != expected {
            failures += 1
            print("FALLA: «\(input)» → \(String(describing: got)); esperaba \(String(describing: expected))")
        }
    }
    if spoken("**Listo**, # doctor") != "Listo,  doctor" {
        failures += 1
        print("FALLA: limpieza de formato")
    }
    let answers: [(String, Bool)] = [
        ("Sí", true), ("sí, gracias", true), ("ya lo escuché", true), ("Ok", true),
        ("no", false), ("repítelo por favor", false), ("estaba pensando", false),
    ]
    for (input, expected) in answers where confirms(input) != expected {
        failures += 1
        print("FALLA: confirmación «\(input)»")
    }
    let presence: [(String, Bool)] = [
        ("¿Estás ahí?", true), ("estás despierto", true), ("¿me escuchas?", true),
        ("¿estás libre mañana?", false), ("qué hora es", false),
    ]
    for (input, expected) in presence where isPresenceCheck(input) != expected {
        failures += 1
        print("FALLA: presencia «\(input)»")
    }
    let questions: [(String, Bool)] = [
        ("Encontré la misa del domingo a las 12. ¿La borro?", true),
        ("¿Lo envío, doctor?» ", true), ("Listo, la borré.", false),
    ]
    for (input, expected) in questions where asksBack(input) != expected {
        failures += 1
        print("FALLA: pregunta «\(input)»")
    }
    let orders: [(String, Bool)] = [
        ("agenda prueba mañana a las 10", true), ("Borra la prueba de mañana", true),
        ("abre YouTube", true), ("qué tengo mañana", false), ("¿cómo dormí?", false),
        ("mañana recuérdame comprar la comida de mis perros", true),
    ]
    for (input, expected) in orders where looksLikeAction(input) != expected {
        failures += 1
        print("FALLA: orden «\(input)»")
    }
    // (frase, ¿JARVIS le había preguntado algo?, ¿es despedida?)
    let goodbyes: [(String, Bool, Bool)] = [
        ("gracias", false, true), ("Listo.", false, true), ("sí, gracias", false, true),
        ("eso es todo", false, true), ("es todo, Jarvis", false, true),
        ("adiós Jarvis", false, true), ("Nada más, gracias", false, true),
        ("hasta luego", false, true), ("muchas gracias, señor", false, true),
        ("déjalo así", false, true), ("eso sería todo", false, true),
        ("sí, gracias", true, false), ("ok gracias", true, false), ("no, gracias", true, true),
        ("borra todo", false, false), ("gracias, ahora agenda la misa", false, false),
        ("qué tengo mañana", false, false), ("sí", false, false), ("no", false, false),
    ]
    for (input, asked, expected) in goodbyes
    where isDismissal(input, answeringQuestion: asked) != expected {
        failures += 1
        print("FALLA: despedida «\(input)»")
    }
    if textBeforeWake("bueno gracias Jarvis") != "bueno gracias" || textBeforeWake("Jarvis") != nil {
        failures += 1
        print("FALLA: palabras antes de Jarvis")
    }
    let total = cases.count + 1 + answers.count + presence.count + questions.count + orders.count
        + goodbyes.count + 1
    print(failures == 0 ? "Autoprueba OK (\(total) casos)" : "\(failures) fallas")
    exit(failures == 0 ? 0 : 1)
}

func loadConfig() -> Config {
    guard let data = try? Data(contentsOf: configURL),
        let config = try? JSONDecoder().decode(Config.self, from: data),
        config.url.hasPrefix("https://")
    else { quit("Falta ~/.jarvis/oido.json con la url https del servidor.", code: 0) }
    return config
}

func keychainToken() -> String {
    let query: [String: Any] = [
        kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: "jarvis",
        kSecAttrAccount as String: "token",
        kSecReturnData as String: true,
    ]
    var item: CFTypeRef?
    guard SecItemCopyMatching(query as CFDictionary, &item) == errSecSuccess,
        let data = item as? Data, let token = String(data: data, encoding: .utf8)
    else { quit("No encontré el token en el Llavero (servicio jarvis, cuenta token).", code: 0) }
    return token.trimmingCharacters(in: .whitespacesAndNewlines)
}

/// Guarda el recordatorio en la lista «Tareas» (o la predeterminada). alert: «AAAA-MM-DD HH:MM»
/// en hora local, como lo manda el servidor.
func saveReminder(title: String, alert: String?) -> Bool {
    let store = EKEventStore()
    let lists = store.calendars(for: .reminder)
    guard let list = lists.first(where: { $0.title == "Tareas" })
        ?? store.defaultCalendarForNewReminders()
    else {
        log("recordatorio_fallo motivo=sin_acceso")
        return false
    }
    let reminder = EKReminder(eventStore: store)
    reminder.title = title
    reminder.calendar = list
    if let alert, !alert.isEmpty {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = .current
        formatter.dateFormat = "yyyy-MM-dd HH:mm"
        guard let date = formatter.date(from: alert) else {
            log("recordatorio_fallo motivo=fecha")
            return false
        }
        var due = Calendar.current.dateComponents(
            [.year, .month, .day, .hour, .minute], from: date)
        due.timeZone = .current
        reminder.dueDateComponents = due
        reminder.addAlarm(EKAlarm(absoluteDate: date))
    }
    do {
        try store.save(reminder, commit: true)
        // Solo la fecha y hora (no el título), para revisar que quede a la hora correcta.
        log("recordatorio_guardado alerta=\(alert ?? "sin_hora") zona=\(TimeZone.current.identifier)")
        return true
    } catch {
        log("recordatorio_fallo motivo=guardar")
        return false
    }
}

final class Oido {
    let config: Config
    let token: String
    let recognizer: SFSpeechRecognizer
    let engine = AVAudioEngine()
    // El micrófono entrega audio en otro hilo; el candado protege `request`.
    let lock = NSLock()
    var request: SFSpeechAudioBufferRecognitionRequest?
    var task: SFSpeechRecognitionTask?
    // Cada reinicio cambia la generación; los resultados de tareas viejas se ignoran.
    var generation = 0
    var pending: String?
    var silenceTimer: Timer?
    var restartTimer: Timer?
    var busy = false
    var micFormat: AVAudioFormat?
    // Detección de voz por volumen (protegido por `lock`): ruido de fondo y última vez que
    // se oyó a alguien hablar.
    var noiseFloor: Float = 0.01
    var lastVoice = Date.distantPast
    var wakeAt = Date()
    // Clasificador de sonidos mientras decide si hay conversación (protegido por `lock`).
    var analyzer: SNAudioStreamAnalyzer?
    var analyzerPosition: AVAudioFramePosition = 0
    var checking = false
    var nextRecadosCheck = Date()
    var confirmIds: [String] = []
    var confirmUntil: Date?
    // Después de «¿Sí, señor?» lo que diga cuenta como pregunta aunque no diga «Jarvis».
    var followUpUntil: Date?
    // Ya empezó a hablar dentro de la ventana: se le escucha hasta que termine.
    var capturing = false
    // La última respuesta de JARVIS terminó en pregunta: «sí, gracias» es un sí.
    var askedBack = false

    init(config: Config, token: String, recognizer: SFSpeechRecognizer) {
        self.config = config
        self.token = token
        self.recognizer = recognizer
    }

    func start() {
        // Si cambia el micrófono (AirPods, monitor) o la Mac despierta, se reabre.
        _ = NotificationCenter.default.addObserver(
            forName: .AVAudioEngineConfigurationChange, object: engine, queue: .main
        ) { [weak self] _ in self?.restartEngine() }
        _ = Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { [weak self] _ in
            guard let self, !self.engine.isRunning else { return }
            self.restartEngine()
        }
        _ = Timer.scheduledTimer(withTimeInterval: pollEvery, repeats: true) { [weak self] _ in
            self?.tick()
        }
        openMicrophone()
        log("escuchando")
        listen()
    }

    func openMicrophone() {
        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.sampleRate > 0, format.channelCount > 0 else {
            quit("No hay micrófono disponible.")
        }
        micFormat = format
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { [weak self] buffer, _ in
            guard let self else { return }
            self.lock.lock()
            let current = self.request
            let sound = self.analyzer
            let position = self.analyzerPosition
            if sound != nil { self.analyzerPosition += AVAudioFramePosition(buffer.frameLength) }
            let volume = level(buffer)
            // El piso de ruido baja de inmediato y sube despacio; voz = bastante más fuerte.
            self.noiseFloor = volume < self.noiseFloor
                ? volume : min(volume, self.noiseFloor * 1.002 + 0.00001)
            if volume > max(0.004, self.noiseFloor * 3.5) { self.lastVoice = Date() }
            self.lock.unlock()
            current?.append(buffer)
            sound?.analyze(buffer, atAudioFramePosition: position)
        }
        engine.prepare()
        do {
            try engine.start()
        } catch {
            quit("No pude abrir el micrófono: \(error.localizedDescription)")
        }
    }

    func restartEngine() {
        log("micrófono_reabierto")
        engine.stop()
        engine.inputNode.removeTap(onBus: 0)
        openMicrophone()
        if !busy { listen() }
    }

    func setRequest(_ value: SFSpeechAudioBufferRecognitionRequest?) {
        lock.lock()
        let old = request
        request = value
        lock.unlock()
        old?.endAudio()
    }

    func endTask() {
        silenceTimer?.invalidate()
        silenceTimer = nil
        restartTimer?.invalidate()
        restartTimer = nil
        setRequest(nil)
        task?.cancel()
        task = nil
        generation += 1
    }

    func listen() {
        endTask()
        pending = nil
        capturing = false
        let newRequest = SFSpeechAudioBufferRecognitionRequest()
        newRequest.shouldReportPartialResults = true
        newRequest.requiresOnDeviceRecognition = true
        newRequest.taskHint = .dictation
        newRequest.contextualStrings = ["Jarvis", "Hey Jarvis", "Oye Jarvis"]
        let mine = generation
        task = recognizer.recognitionTask(with: newRequest) { [weak self] result, error in
            DispatchQueue.main.async {
                self?.handle(result: result, failed: error != nil, generation: mine)
            }
        }
        setRequest(newRequest)
        restartTimer = Timer.scheduledTimer(withTimeInterval: restartEvery, repeats: false) {
            [weak self] _ in
            guard let self, self.pending == nil, !self.busy else { return }
            self.listen()
        }
    }

    func restartSoon() {
        endTask()
        DispatchQueue.main.asyncAfter(deadline: .now() + 1) { [weak self] in
            guard let self, !self.busy, self.task == nil else { return }
            self.listen()
        }
    }

    func handle(result: SFSpeechRecognitionResult?, failed: Bool, generation mine: Int) {
        guard mine == generation, !busy else { return }
        if let until = confirmUntil {
            if Date() > until {
                confirmUntil = nil
                confirmIds = []
            } else if let result, confirms(result.bestTranscription.formattedString) {
                call("POST", "/recados/resultado", body: ["ids": confirmIds, "resultado": "escuchado"])
                log("recados_escuchados")
                confirmUntil = nil
                confirmIds = []
            }
        }
        var heard: String?
        if let result {
            let said = result.bestTranscription.formattedString
            heard = command(after: said)
            // «Gracias, Jarvis» / «adiós, Jarvis»: el nombre va al final; no es «¿Sí, señor?».
            if heard == "", let before = textBeforeWake(said), isDismissal(before + " jarvis") {
                heard = before
            }
            let inWindow = followUpUntil.map { Date() <= $0.addingTimeInterval(followUpLag) }
            if inWindow == false && !capturing {
                // Se acabó la ventana: lo siguiente necesita «Jarvis» y ya no es respuesta.
                followUpUntil = nil
                askedBack = false
            }
            if heard == nil, capturing || inWindow == true {
                let text = said.trimmingCharacters(in: .whitespacesAndNewlines)
                if !text.isEmpty {
                    heard = text
                    capturing = true
                }
            }
        }
        if let heard {
            if pending == nil {
                // Solo el evento y cuántas palabras, nunca lo que dijo.
                let words = heard.split(whereSeparator: \.isWhitespace).count
                log("despierto palabras=\(words) seguimiento=\(followUpUntil != nil)")
            }
            if pending == nil { wakeAt = Date() }
            pending = heard
            scheduleFinish(heard.isEmpty ? waitAfterBareWake : (config.silencio ?? 1.5))
        }
        if failed || result?.isFinal == true {
            if let pending, !pending.isEmpty {
                finish()
            } else {
                restartSoon()
            }
        }
    }

    /// Termina la pregunta cuando el micrófono lleva `wait` segundos en silencio.
    func scheduleFinish(_ wait: TimeInterval) {
        silenceTimer?.invalidate()
        silenceTimer = Timer.scheduledTimer(withTimeInterval: wait, repeats: false) {
            [weak self] _ in
            guard let self else { return }
            self.lock.lock()
            let quiet = Date().timeIntervalSince(self.lastVoice)
            self.lock.unlock()
            // Sigue hablando: esperar a que se calle (con tope por si es ruido).
            if quiet < wait && Date().timeIntervalSince(self.wakeAt) < maxCommandSeconds {
                self.scheduleFinish(max(0.3, wait - quiet))
                return
            }
            self.finish()
        }
    }

    func finish() {
        let text = String((pending ?? "").prefix(maxCommandLength))
        endTask()
        pending = nil
        followUpUntil = nil
        capturing = false
        let answering = askedBack
        askedBack = false
        guard !text.isEmpty else {
            // Solo dijo «Jarvis»: contesta y escucha lo que siga sin repetir su nombre.
            log("solo_jarvis")
            busy = true
            say(bareReplies.randomElement() ?? "¿Sí, señor?") { [weak self] in
                guard let self else { return }
                self.busy = false
                self.followUpUntil = Date().addingTimeInterval(followUpAfterBareWake)
                self.listen()
            }
            return
        }
        if isDismissal(text, answeringQuestion: answering) {
            // «Gracias», «es todo», «adiós, Jarvis»: se calla y vuelve a esperar «Jarvis».
            log("despedida")
            listen()
            return
        }
        if isPresenceCheck(text) {
            busy = true
            log("presencia")
            say(presenceReplies.randomElement() ?? "Aquí estoy, señor.") { [weak self] in
                guard let self else { return }
                self.busy = false
                // «Aquí estoy, señor» invita a seguir: lo siguiente cuenta sin «Jarvis».
                self.followUpUntil = Date().addingTimeInterval(followUpAfterBareWake)
                self.listen()
            }
            return
        }
        busy = true
        let acknowledged = looksLikeAction(text)
        let seconds = Int(Date().timeIntervalSince(wakeAt))
        log("pregunta_enviada caracteres=\(text.count) orden=\(acknowledged) segundos=\(seconds)")
        // La orden va al servidor mientras JARVIS dice «Claro, yo me encargo».
        var answer = ""
        var outcome: String?
        let group = DispatchGroup()
        group.enter()
        ask(text) { reply, result in
            answer = reply
            outcome = result
            group.leave()
        }
        if acknowledged {
            group.enter()
            say(ackReplies.randomElement() ?? "Claro.") { group.leave() }
        }
        group.notify(queue: .main) { [weak self] in
            guard let self else { return }
            let finishTurn = { (question: Bool) in
                self.busy = false
                // Como en una plática: lo que diga en los siguientes segundos cuenta aunque
                // no diga «Jarvis» («Nada, señor» → «entonces agrega…»; «¿Lo envío?» → «sí»).
                // Si le preguntó algo, le da más tiempo para pensar la respuesta.
                self.askedBack = question
                self.followUpUntil = Date().addingTimeInterval(
                    question ? followUpAfterQuestion : followUpWithin)
                self.listen()
                // Si pidió abrir algo («abre YouTube»), se abre ya, sin esperar el minuto.
                self.tick()
            }
            // Ya dijo «Claro, yo me encargo» y salió bien: no hay nada más que decir.
            if acknowledged && outcome == "hecha" {
                log("orden_hecha")
                finishTurn(false)
                return
            }
            if outcome == "fallo" { log("orden_fallo") }
            self.say(answer) { finishTurn(asksBack(answer)) }
        }
    }

    /// Petición al servidor; `done` recibe el JSON (o nil si falló) en el hilo principal.
    func call(
        _ method: String, _ path: String, body: [String: Any]? = nil, quiet: Bool = false,
        done: (([String: Any]?) -> Void)? = nil
    ) {
        var base = config.url
        while base.hasSuffix("/") { base.removeLast() }
        guard let url = URL(string: base + path) else {
            done?(nil)
            return
        }
        var request = URLRequest(url: url, timeoutInterval: 30)
        request.httpMethod = method
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        if let body {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = try? JSONSerialization.data(withJSONObject: body)
        }
        URLSession.shared.dataTask(with: request) { data, response, _ in
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            var json: [String: Any]?
            if status == 200, let data {
                json = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
            } else if !quiet {
                log("servidor_fallo ruta=\(path) http=\(status)")
            }
            DispatchQueue.main.async { done?(json) }
        }.resume()
    }

    /// Cada minuto: primero las tareas que ya tocan; luego, si él está en la Mac, recados.
    func tick() {
        guard !busy, !checking else { return }
        call("GET", "/mac/tareas", quiet: true) { [weak self] json in
            guard let self, !self.busy, !self.checking else { return }
            if let task = (json?["tareas"] as? [[String: Any]])?.first {
                self.runTask(task)
                return
            }
            guard userActive(), Date() >= self.nextRecadosCheck else { return }
            self.call("GET", "/recados", quiet: true) { [weak self] json in
                guard let self, let text = json?["texto"] as? String,
                    let items = json?["recados"] as? [[String: Any]], !items.isEmpty
                else { return }
                self.checkThenSay(ids: items.compactMap { $0["id"] as? String }, text: text)
            }
        }
    }

    /// Abre en Safari y en las apps lo que él pidió para esta hora.
    func runTask(_ task: [String: Any]) {
        let pages = (task["paginas"] as? [String] ?? []).filter {
            $0.lowercased().hasPrefix("https://") || $0.lowercased().hasPrefix("http://")
        }
        let apps = (task["apps"] as? [String] ?? []).filter {
            !$0.isEmpty && !$0.contains("/") && !$0.hasPrefix("-")
        }
        let named = task["navegador"] as? String ?? "Safari"
        let browser = browsers.contains(named) ? named : "Safari"
        if !pages.isEmpty { openWith(["-a", browser] + pages) }
        for app in apps { openWith(["-a", app]) }
        if let id = task["id"] as? String {
            call("POST", "/mac/tareas/hecho", body: ["ids": [id]])
        }
        log("tarea_abierta paginas=\(pages.count) apps=\(apps.count)")
        // «Abre YouTube»: JARVIS ya contestó; no se vuelve a hablar.
        let text = task["texto"] as? String ?? ""
        guard !text.isEmpty else { return }
        busy = true
        endTask()
        say(text) { [weak self] in
            self?.busy = false
            self?.listen()
        }
    }

    func openWith(_ arguments: [String]) {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/open")
        process.arguments = arguments
        do {
            try process.run()
        } catch {
            log("abrir_fallo")
        }
    }

    /// Escucha unos segundos si hay conversación; si no, dice los recados.
    func checkThenSay(ids: [String], text: String) {
        guard !ids.isEmpty, let format = micFormat,
            let classify = try? SNClassifySoundRequest(classifierIdentifier: .version1)
        else { return }
        let counter = SoundCounter()
        let sound = SNAudioStreamAnalyzer(format: format)
        do {
            try sound.add(classify, withObserver: counter)
        } catch {
            log("analisis_fallo")
            return
        }
        checking = true
        lock.lock()
        analyzer = sound
        analyzerPosition = 0
        lock.unlock()
        DispatchQueue.main.asyncAfter(deadline: .now() + (config.escucha ?? 20)) { [weak self] in
            guard let self else { return }
            self.lock.lock()
            self.analyzer = nil
            self.lock.unlock()
            self.checking = false
            log("recados_escucha \(counter.summary)")
            if counter.conversation {
                log("recados_ocupado")
                self.call("POST", "/recados/resultado", body: ["ids": ids, "resultado": "ocupado"])
                self.nextRecadosCheck = Date().addingTimeInterval(busyBackoff)
                return
            }
            // Si mientras tanto le pidió algo a JARVIS, se intenta en el siguiente minuto.
            guard !self.busy else { return }
            self.busy = true
            self.endTask()
            self.say(text) { [weak self] in
                guard let self else { return }
                self.call("POST", "/recados/resultado", body: ["ids": ids, "resultado": "hablado"])
                log("recados_dichos cantidad=\(ids.count)")
                self.busy = false
                self.confirmIds = ids
                self.confirmUntil = Date().addingTimeInterval(confirmWithin)
                self.listen()
            }
        }
    }

    /// `done(respuesta, accion)`: accion es «hecha», «fallo» o nil (solo contestó).
    func ask(_ text: String, done: @escaping (String, String?) -> Void) {
        var base = config.url
        while base.hasSuffix("/") { base.removeLast() }
        guard let url = URL(string: base + "/ask") else {
            done("La dirección del servidor no es válida.", "fallo")
            return
        }
        var request = URLRequest(url: url, timeoutInterval: 100)
        request.httpMethod = "POST"
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try? JSONSerialization.data(
            withJSONObject: ["texto": text, "dispositivo": "Mac"])
        URLSession.shared.dataTask(with: request) { data, response, error in
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            var reply: String
            var outcome: String? = "fallo"
            if error != nil {
                log("servidor_fallo motivo=red")
                reply = "No pude conectarme con el servidor."
            } else if status == 401 || status == 403 {
                log("servidor_fallo http=\(status)")
                reply = "El servidor no aceptó mi token; hay que volver a instalarme."
            } else if status != 200 {
                log("servidor_fallo http=\(status)")
                reply = "El servidor tuvo un problema; intente de nuevo en un momento."
            } else if let data,
                let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                let answer = json["respuesta"] as? String
            {
                reply = answer
                outcome = json["accion"] as? String
                if let title = json["recordatorio_titulo"] as? String, !title.isEmpty,
                    !saveReminder(title: title, alert: json["recordatorio_alerta"] as? String)
                {
                    reply = "No pude guardarlo en Recordatorios."
                    outcome = "fallo"
                }
            } else {
                log("servidor_fallo motivo=respuesta")
                reply = "No entendí la respuesta del servidor."
            }
            DispatchQueue.main.async { done(reply, outcome) }
        }.resume()
    }

    func say(_ text: String, done: @escaping () -> Void) {
        let voice = config.voz
        DispatchQueue.global().async {
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/say")
            var arguments = ["-f", "-"]
            if let voice, !voice.isEmpty { arguments = ["-v", voice] + arguments }
            process.arguments = arguments
            let pipe = Pipe()
            process.standardInput = pipe
            do {
                try process.run()
                pipe.fileHandleForWriting.write(Data(spoken(text).utf8))
                try? pipe.fileHandleForWriting.close()
                process.waitUntilExit()
            } catch {
                log("voz_fallo")
            }
            DispatchQueue.main.async(execute: done)
        }
    }
}

// Se conserva viva mientras macOS pregunta el permiso.
let reminderStore = EKEventStore()

func requestReminderAccess(then: @escaping () -> Void) {
    let store = reminderStore
    let finish: (Bool, Error?) -> Void = { granted, _ in
        log(granted ? "recordatorios_permitidos" : "recordatorios_sin_permiso")
        DispatchQueue.main.async(execute: then)
    }
    if #available(macOS 14.0, *) {
        store.requestFullAccessToReminders(completion: finish)
    } else {
        store.requestAccess(to: .reminder, completion: finish)
    }
}

if CommandLine.arguments.contains("--autoprueba") { selfTest() }

let config = loadConfig()
let token = keychainToken()
let locale = Locale(identifier: config.idioma ?? "es-MX")
guard let recognizer = SFSpeechRecognizer(locale: locale) else {
    quit("No hay reconocimiento de voz para \(locale.identifier).", code: 0)
}
let oido = Oido(config: config, token: token, recognizer: recognizer)

SFSpeechRecognizer.requestAuthorization { status in
    DispatchQueue.main.async {
        guard status == .authorized else {
            quit("Sin permiso de Reconocimiento de voz (Ajustes del Sistema → Privacidad).", code: 0)
        }
        // Privacidad: solo se escucha si el reconocimiento ocurre dentro de la Mac.
        guard recognizer.supportsOnDeviceRecognition else {
            quit(
                "El español todavía no se reconoce dentro de la Mac. Activa Dictado en "
                    + "Ajustes del Sistema → Teclado y espera a que se descargue; "
                    + "reintento en un minuto.")
        }
        AVCaptureDevice.requestAccess(for: .audio) { granted in
            DispatchQueue.main.async {
                guard granted else {
                    quit("Sin permiso de Micrófono (Ajustes del Sistema → Privacidad).", code: 0)
                }
                requestReminderAccess { oido.start() }
            }
        }
    }
}

RunLoop.main.run()
