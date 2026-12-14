import SwiftUI

struct VoiceComparisonView: View {
    let setup: SetupStore
    @State private var recordingStart = Date()

    private var comparison: VoiceComparisonStore { setup.comparison }
    private let suggestions = [
        "Move the team meeting to Thursday morning.",
        "Ask Priya to check the GitHub issue for JiSpr Flow.",
        "Send the report on Friday, sorry, Thursday after lunch.",
    ]

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                VStack(alignment: .leading, spacing: 5) {
                    Text("Compare on My Voice").font(.title2.weight(.semibold))
                    Text("Use the same recordings with different speech models. Your audio stays on this Mac.")
                        .foregroundStyle(.secondary)
                }
                Spacer()
            }
            .padding(22)
            Divider()
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    modelSelection
                    if !setup.comparableModels.isEmpty {
                        Divider()
                        recording
                    }
                    if let error = comparison.errorMessage {
                        Label(error, systemImage: "exclamationmark.triangle")
                            .foregroundStyle(.orange)
                    }
                    if !comparison.results.isEmpty || comparison.stage == .running {
                        Divider()
                        results
                    }
                }
                .padding(22)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            Divider()
            HStack {
                Button("Close") { comparison.reset(close: true) }
                    .keyboardShortcut(.cancelAction)
                if comparison.samples > 0 || comparison.errorMessage != nil || comparison.stage == .running {
                    Button(comparison.stage == .running ? "Cancel and Clear" : "Clear Samples") {
                        comparison.reset()
                    }
                    .disabled(comparison.stage == .resetting)
                }
                Spacer()
                Button("Compare Models") {
                    comparison.run(models: setup.comparableModels, language: setup.language)
                }
                .buttonStyle(.borderedProminent)
                .disabled(comparison.stage != .idle || comparison.samples == 0 || comparison.selection.isEmpty)
            }
            .padding(18)
        }
        .frame(width: 660, height: 554)
        .task(id: comparison.stage) {
            guard comparison.stage == .recording else { return }
            recordingStart = Date()
            do {
                try await Task.sleep(for: .seconds(15))
                if comparison.stage == .recording { comparison.stop() }
            } catch { return }
        }
    }

    private var modelSelection: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("Verified models").font(.headline)
                Spacer()
                Text(SetupStore.languageTitle(setup.language)).foregroundStyle(.secondary)
            }
            if setup.comparableModels.isEmpty {
                Text("Close this sheet and verify a model for the selected language first.")
                    .foregroundStyle(.secondary)
            } else {
                ForEach(setup.comparableModels) { model in
                    Toggle(model.name, isOn: Binding(
                        get: { comparison.selection.contains(model.id) },
                        set: { _ in comparison.toggleModel(model.id) }
                    ))
                    .disabled(comparison.stage != .idle)
                }
                if setup.comparableModels.count == 1 {
                    Text("Try this model now, or verify another for a side-by-side comparison.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
        }
    }

    @ViewBuilder private var recording: some View {
        if setup.microphoneGranted {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Text("Record up to three samples").font(.headline)
                    Spacer()
                    Text("\(comparison.samples) of 3").foregroundStyle(.secondary)
                }
                if comparison.samples < 3 {
                    if ["en", "auto"].contains(setup.language) {
                        Text("Try “\(suggestions[comparison.samples])” or use a phrase of your own.")
                    } else {
                        Text("Say a phrase you use often. Include names or technical words that are hard to recognize.")
                    }
                    HStack(spacing: 12) {
                        if comparison.stage == .recording || comparison.stage == .stopping {
                            Button {
                                comparison.stop()
                            } label: {
                                Label("Stop Recording", systemImage: "stop.circle.fill")
                            }
                            .tint(.red)
                            .disabled(comparison.stage != .recording)
                            ProgressView(timerInterval: recordingStart...recordingStart.addingTimeInterval(15),
                                         countsDown: false)
                                .accessibilityLabel("Recording progress")
                        } else {
                            Button {
                                comparison.start()
                            } label: {
                                Label(comparison.stage == .starting ? "Preparing…" : "Record Sample",
                                      systemImage: "mic.fill")
                            }
                            .disabled(comparison.stage != .idle || comparison.selection.isEmpty)
                            Text("15 seconds maximum").foregroundStyle(.secondary)
                        }
                    }
                }
                Text("Recording pauses regular dictation. Closing this sheet discards the samples and results.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        } else {
            VStack(alignment: .leading, spacing: 8) {
                Text("Allow microphone access to record samples.").font(.headline)
                HStack {
                    Button("Request Access") { setup.requestPermission(.microphone) }
                    Button("Open Settings") { setup.openPermissionSettings(.microphone) }
                }
            }
        }
    }

    private var results: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 10) {
                Text("What each model heard").font(.headline)
                if comparison.stage == .running {
                    ProgressView().controlSize(.small)
                    Text("Comparing…").foregroundStyle(.secondary)
                }
            }
            Text("Median recognition time excludes setup. Choosing a model returns you to setup to apply it.")
                .font(.caption).foregroundStyle(.secondary)
            ForEach(comparison.results) { item in
                if let model = setup.comparableModels.first(where: { $0.id == item.modelID }) {
                    GroupBox {
                        VStack(alignment: .leading, spacing: 10) {
                            HStack {
                                Text(model.name).font(.headline)
                                Spacer()
                                if let ms = item.medianMS, item.succeeded {
                                    Text("\(ms.formatted(.number.precision(.fractionLength(0)))) ms")
                                        .font(.callout.monospacedDigit())
                                }
                                Button("Choose Model") {
                                    setup.selectModel(item.id)
                                    comparison.reset(close: true)
                                }
                                .disabled(!item.succeeded || comparison.stage != .idle)
                            }
                            if let error = item.error, !error.isEmpty {
                                Text(error).foregroundStyle(.orange)
                            }
                            ForEach(Array(item.transcripts.enumerated()), id: \.offset) { index, text in
                                HStack(alignment: .firstTextBaseline) {
                                    Text("\(index + 1)").foregroundStyle(.secondary)
                                    Text(text.isEmpty ? "No words detected" : text)
                                        .textSelection(.enabled)
                                }
                            }
                        }
                        .padding(8)
                    }
                }
            }
        }
    }
}
