import Foundation

struct AppProfile: Codable, Equatable, Identifiable, Sendable {
    var appID = ""
    var cleanupLevel = ""
    var style = ""
    var vocabulary: [String] = []

    var id: String { appID }

    enum CodingKeys: String, CodingKey {
        case appID = "app_id"
        case cleanupLevel = "cleanup_level"
        case style, vocabulary
    }

    var payload: [String: Any] {
        ["app_id": appID, "cleanup_level": cleanupLevel, "style": style, "vocabulary": vocabulary]
    }

    static func parseVocabulary(_ text: String) -> [String] {
        var seen = Set<String>()
        return text.components(separatedBy: .newlines)
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty && seen.insert($0.lowercased()).inserted }
    }

    static func cleanupTitle(_ value: String) -> String {
        switch value {
        case "": "Use global setting"
        case "none": "None"
        case "literal": "Developer Mode (literal)"
        default: value.capitalized
        }
    }
}

enum LastDictationAction: String, CaseIterable, Identifiable {
    case paste = "paste_last"
    case copy = "copy_last"
    case undo = "undo_last"
    case restore = "restore_raw"

    var id: String { rawValue }
    var title: String {
        switch self {
        case .paste: "Paste Last"
        case .copy: "Copy Last"
        case .undo: "Undo Last Dictation"
        case .restore: "Restore Raw Transcript"
        }
    }
    var symbol: String {
        switch self {
        case .paste: "doc.on.clipboard"
        case .copy: "doc.on.doc"
        case .undo: "arrow.uturn.backward"
        case .restore: "clock.arrow.circlepath"
        }
    }
}

struct DictationTiming: Codable, Equatable, Sendable {
    let route: String?
    let queueMS: Double?
    let recognitionMS: Double
    let polishMS: Double
    let insertionMS: Double
    let totalMS: Double

    enum CodingKeys: String, CodingKey {
        case route
        case queueMS = "queue_ms"
        case recognitionMS = "recognition_ms"
        case polishMS = "polish_ms"
        case insertionMS = "insertion_ms"
        case totalMS = "total_ms"
    }
}
