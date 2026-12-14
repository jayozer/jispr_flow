import Foundation
import Observation

struct VoiceComparison: Codable, Equatable, Sendable {
    let jobID: String
    let results: [Result]
    let done: Bool

    enum CodingKeys: String, CodingKey {
        case jobID = "job_id"
        case results, done
    }

    struct Result: Codable, Equatable, Identifiable, Sendable {
        let modelID: String
        let transcripts: [String]
        let medianMS: Double?
        let error: String?

        var id: String { modelID }
        var succeeded: Bool { (error ?? "").isEmpty && !transcripts.isEmpty }

        enum CodingKeys: String, CodingKey {
            case modelID = "model_id"
            case medianMS = "median_ms"
            case transcripts, error
        }
    }
}

/// Sample audio lives only in the engine. A sheet owns a temporary comparison
/// and never changes the active speech model or the regular dictation history.
@MainActor
@Observable
final class VoiceComparisonStore {
    enum Stage: Equatable { case idle, starting, recording, stopping, running, resetting }
    private enum Request { case start, stop, run(String), reset, close }

    private(set) var isOpen = false
    private(set) var stage: Stage = .idle
    private(set) var samples = 0
    private(set) var selection: Set<String> = []
    private(set) var results: [VoiceComparison.Result] = []
    private(set) var errorMessage: String?

    @ObservationIgnored var onClose: (() -> Void)?
    @ObservationIgnored private let send: (String, [String: Any]) -> String
    private var jobID: String?
    private var pending: [String: Request] = [:]
    private var retired = Set<String>()

    init(send: @escaping (String, [String: Any]) -> String) {
        self.send = send
    }

    func open(models: [SetupSpeechModel]) {
        guard !isOpen, pending.isEmpty else { return }
        selection = Set(models.filter(\.isReady).map(\.id))
        errorMessage = nil
        isOpen = true
    }

    func toggleModel(_ id: String) {
        guard isOpen, stage == .idle else { return }
        if !selection.insert(id).inserted { selection.remove(id) }
        results = []
    }

    func start() {
        guard isOpen, stage == .idle, samples < 3 else { return }
        stage = .starting
        results = []
        errorMessage = nil
        pending[send("compare_start", [:])] = .start
    }

    func stop() {
        guard isOpen, stage == .recording else { return }
        stage = .stopping
        pending[send("compare_stop", [:])] = .stop
    }

    func run(models: [SetupSpeechModel], language: String) {
        let ids = models.filter { selection.contains($0.id) && $0.isReady && $0.languages.contains(language) }
            .map(\.id)
        guard isOpen, stage == .idle, samples > 0, !ids.isEmpty else { return }
        stage = .running
        results = []
        errorMessage = nil
        selection = Set(ids)
        let id = UUID().uuidString
        jobID = id
        pending[send("compare_run", [
            "model_ids": ids, "language": language, "job_id": id,
        ])] = .run(id)
    }

    func reset(close: Bool = false) {
        guard isOpen else { return }
        let needsReset = stage != .idle || samples > 0 || errorMessage != nil
        clear()
        isOpen = !close
        guard needsReset else {
            if close { onClose?() }
            return
        }
        stage = .resetting
        pending[send("compare_reset", [:])] = close ? .close : .reset
    }

    func endSession() {
        isOpen = false
        clear()
        selection = []
    }

    private func clear() {
        retired.formUnion(pending.keys)
        pending.removeAll()
        jobID = nil
        results = []
        samples = 0
        errorMessage = nil
        stage = .idle
    }

    func receive(_ update: VoiceComparison) {
        guard isOpen, stage == .running, update.jobID == jobID else { return }
        for item in update.results where selection.contains(item.id) {
            results.removeAll { $0.id == item.id }
            results.append(item)
        }
        if update.done {
            jobID = nil
            stage = .idle
            if results.isEmpty { errorMessage = "No results arrived. Try recording again." }
        }
    }

    @discardableResult
    func receiveReply(id: String, result: [String: JSONValue]?, error: String? = nil) -> Bool {
        if retired.remove(id) != nil { return true }
        guard let request = pending.removeValue(forKey: id) else { return false }
        if case .close = request {
            stage = .idle
            onClose?()
            return true
        }
        guard isOpen else { return true }
        if case let .run(expectedID) = request, jobID != expectedID { return true }
        if let error {
            errorMessage = error
            stage = .idle
            jobID = nil
            return true
        }
        switch request {
        case .start:
            stage = .recording
        case .stop:
            stage = .idle
            guard case let .int(value)? = result?["count"], value == samples + 1, value <= 3 else {
                errorMessage = "Recording count changed. Clear the samples and try again."
                return true
            }
            samples = value
        case .run:
            break // Only an event with our job ID can finish the comparison.
        case .reset:
            stage = .idle
        case .close:
            break
        }
        return true
    }
}
