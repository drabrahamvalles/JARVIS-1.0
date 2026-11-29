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
import Security
import Speech

let home = FileManager.default.homeDirectoryForCurrentUser
let configURL = home.appendingPathComponent(".jarvis/oido.json")
// Formas en que el reconocimiento en español puede escribir «Jarvis».
let wakeWords: Set<String> = ["jarvis", "yarvis", "jarbis", "yarbis", "harvis", "charvis"]
let maxCommandLength = 2000
// Si dice solo «Jarvis» y se queda pensando, se le dan unos segundos más.
let waitAfterBareWake: TimeInterval = 5
// Cada cuánto se reinicia el reconocimiento si no se ha dicho «Jarvis» (las tareas largas
// de Apple se cortan solas y el texto acumulado crece).
let restartEvery: TimeInterval = 50

struct Config: Codable {
    let url: String
    var idioma: String?
    var voz: String?
    var silencio: Double?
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
    print(failures == 0 ? "Autoprueba OK (\(cases.count + 1) casos)" : "\(failures) fallas")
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
        reminder.dueDateComponents = Calendar.current.dateComponents(
            [.year, .month, .day, .hour, .minute], from: date)
        reminder.addAlarm(EKAlarm(absoluteDate: date))
    }
    do {
        try store.save(reminder, commit: true)
        log("recordatorio_guardado")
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
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { [weak self] buffer, _ in
            guard let self else { return }
            self.lock.lock()
            let current = self.request
            self.lock.unlock()
            current?.append(buffer)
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
        if let result, let heard = command(after: result.bestTranscription.formattedString) {
            pending = heard
            silenceTimer?.invalidate()
            let wait = heard.isEmpty ? waitAfterBareWake : (config.silencio ?? 1.5)
            silenceTimer = Timer.scheduledTimer(withTimeInterval: wait, repeats: false) {
                [weak self] _ in self?.finish()
            }
        }
        if failed || result?.isFinal == true {
            if let pending, !pending.isEmpty {
                finish()
            } else {
                restartSoon()
            }
        }
    }

    func finish() {
        let text = String((pending ?? "").prefix(maxCommandLength))
        endTask()
        pending = nil
        guard !text.isEmpty else {
            listen()
            return
        }
        busy = true
        log("pregunta_enviada caracteres=\(text.count)")
        ask(text) { [weak self] answer in
            guard let self else { return }
            self.say(answer) {
                self.busy = false
                self.listen()
            }
        }
    }

    func ask(_ text: String, done: @escaping (String) -> Void) {
        var base = config.url
        while base.hasSuffix("/") { base.removeLast() }
        guard let url = URL(string: base + "/ask") else {
            done("La dirección del servidor no es válida.")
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
                if let title = json["recordatorio_titulo"] as? String, !title.isEmpty,
                    !saveReminder(title: title, alert: json["recordatorio_alerta"] as? String)
                {
                    reply += " Pero no pude guardarlo en Recordatorios de esta Mac."
                }
            } else {
                log("servidor_fallo motivo=respuesta")
                reply = "No entendí la respuesta del servidor."
            }
            DispatchQueue.main.async { done(reply) }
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
