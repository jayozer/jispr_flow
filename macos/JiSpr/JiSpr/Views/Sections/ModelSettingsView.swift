import SwiftUI

struct ModelSettingsView: View {
    let store: AppStore
    @Environment(\.openWindow) private var openWindow

    private var usesAppleSpeech: Bool {
        store.stringValue("asr_backend") == "apple-dictation"
    }

    private var appleSpeechAvailable: Bool {
        if #available(macOS 26, *) { return true }
        return false
    }

    var body: some View {
        DetailPage("Models", subtitle: "Local speech recognition and writing polish.") {
            SectionCard("Speech Model Downloads", subtitle: "Choose, download, and verify a local model") {
                HStack {
                    Text("Manage installed models or return to guided setup.")
                        .foregroundStyle(.secondary)
                    Spacer()
                    Button("Manage Models…") {
                        store.requestSetupWindow(modelsOnly: true)
                        openWindow(id: "guided-setup")
                        NSApp.activate(ignoringOtherApps: true)
                    }
                    .buttonStyle(.borderedProminent)
                }
            }
            SectionCard("Speech Recognition", subtitle: "Audio never leaves this Mac") {
                pickerRow("Preset", key: "asr_profile")
                pickerRow("Backend", key: "asr_backend", marksCustom: true)

                if usesAppleSpeech {
                    Label("Apple Dictation uses a language installed in System Settings → Keyboard → Dictation. Requires macOS 26 or later.",
                          systemImage: "info.circle")
                        .font(.callout).foregroundStyle(.secondary)
                } else {
                    SettingRow(
                        "Model",
                        help: "Hugging Face identifier or a local model directory.",
                        source: store.source("asr_model"),
                        editable: store.isEditable("asr_model")
                    ) {
                        TextField("Model identifier", text: customModelBinding)
                            .textFieldStyle(.roundedBorder)
                            .frame(minWidth: 260)
                    }
                }

                SettingRow(
                    "Language",
                    help: usesAppleSpeech
                        ? "Use an installed language such as en or en-US. Automatic detection is unavailable."
                        : "Use auto to detect each utterance.",
                    source: store.source("asr_language"),
                    editable: store.isEditable("asr_language")
                ) {
                    TextField(usesAppleSpeech ? "en-US" : "auto", text: store.stringBinding("asr_language"))
                        .textFieldStyle(.roundedBorder)
                        .frame(width: 220)
                }

                if !usesAppleSpeech {
                    pickerRow("Device", key: "asr_device")
                    pickerRow("Compute type", key: "asr_compute_type")
                }
                if store.stringValue("asr_backend") == "mlx-parakeet" {
                    SettingRow(
                        "Vocabulary boosting",
                        help: "Favor approved names and terms during recognition. This can add processing time.",
                        source: store.source("parakeet_boost"),
                        editable: store.isEditable("parakeet_boost")
                    ) {
                        Toggle("Boost vocabulary", isOn: store.boolBinding("parakeet_boost"))
                            .labelsHidden().toggleStyle(.switch)
                    }
                }
            }

            SectionCard("Writing Polish", subtitle: "LM Studio stays on localhost") {
                pickerRow("Backend", key: "polish_backend")
                if store.stringValue("polish_backend") == "rules" {
                    Text("Local rules handle cleanup without a writing model.")
                        .font(.callout).foregroundStyle(.secondary)
                } else {
                    writingModels
                    SettingRow(
                        "Live polish limit (seconds)",
                        help: "Fall back to local rules if cleanup takes too long. Set 0 to use the server timeout.",
                        source: store.source("live_polish_timeout"),
                        editable: store.isEditable("live_polish_timeout")
                    ) {
                        TextField("Seconds", value: store.doubleBinding("live_polish_timeout"), format: .number)
                            .textFieldStyle(.roundedBorder).frame(width: 130)
                    }
                }
            }
        }
    }

    @ViewBuilder private var writingModels: some View {
        let automatic = store.stringValue("polish_backend") == "auto"
        if automatic {
            modelRow("English cleanup", key: "normalizer_model",
                     help: "S1-mini cleans up everyday English dictation by default.",
                     placeholder: "s1-mini-mlx")
            modelRow("Rewriting", key: "rewrite_model",
                     help: "Qwen4 handles the email style, high cleanup, custom prompts, other languages, automatic language detection, translation and voice commands by default.",
                     placeholder: "qwen/qwen4-35b-a3b")
            Text("Spoken key actions and snippet triggers use rules. Developer Mode skips cleanup. If a model is unavailable, dictation falls back to local rules.")
                .font(.caption)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
        } else {
            modelRow("LM Studio model", key: "lmstudio_model",
                     help: "Choose an explicit model ID or leave blank to use the first loaded model.",
                     placeholder: "Auto-select")
            if isS1Mini(selectedPolishModel) {
                Text("S1-mini cleans up English dictation. Custom instructions, commands and snippets use rules. Select a general-purpose model for rewriting and translation.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        HStack(spacing: 10) {
            Text(store.modelStatus).font(.caption).foregroundStyle(.secondary)
            Spacer()
            Button("Refresh") { store.refreshModels() }
                .accessibilityLabel("Refresh LM Studio models")
        }
    }

    private func modelRow(_ title: String, key: String, help: String, placeholder: String) -> some View {
        SettingRow(title, help: help, source: store.source(key), editable: store.isEditable(key)) {
            HStack(spacing: 6) {
                TextField(placeholder, text: store.stringBinding(key))
                    .textFieldStyle(.roundedBorder)
                    .accessibilityLabel("\(title) model ID")
                if !store.loadedModels.isEmpty {
                    Menu {
                        if key == "lmstudio_model" {
                            Button("Auto-select") { store.setDraft(.string(""), for: key) }
                            Divider()
                        }
                        ForEach(store.loadedModels, id: \.self) { model in
                            Button {
                                store.setDraft(.string(model), for: key)
                            } label: {
                                let title = isS1Mini(model) ? "S1-mini by Superwhisper (\(model))" : model
                                if store.stringValue(key) == model {
                                    Label(title, systemImage: "checkmark")
                                } else {
                                    Text(title)
                                }
                            }
                            .disabled(key == "rewrite_model" && isS1Mini(model))
                        }
                    } label: {
                        Image(systemName: "list.bullet")
                    }
                    .fixedSize()
                    .accessibilityLabel("Choose \(title) model")
                    .help("Choose a model from LM Studio")
                }
            }
        }
    }

    private var selectedPolishModel: String {
        let model = store.stringValue("lmstudio_model")
        return model.isEmpty ? (store.loadedModels.first ?? "") : model
    }

    private func isS1Mini(_ model: String) -> Bool {
        model.range(of: #"(?i)(?:^|[/\\])s1-mini(?:$|[-_.:@/])"#,
                    options: .regularExpression) != nil
    }

    private var customModelBinding: Binding<String> {
        Binding(
            get: { store.stringValue("asr_model") },
            set: {
                store.setDraft(.string($0), for: "asr_model")
                store.setDraft(.string("custom"), for: "asr_profile")
            }
        )
    }

    @ViewBuilder
    private func pickerRow(_ title: String, key: String, marksCustom: Bool = false) -> some View {
        SettingRow(
            title,
            source: store.source(key),
            editable: store.isEditable(key)
        ) {
            Picker(title, selection: pickerBinding(key, marksCustom: marksCustom)) {
                ForEach(store.options(key), id: \.self) { value in
                    Text(key == "polish_backend" && value == "auto" ? "Automatic (auto)"
                         : value == "apple-dictation" ? "Apple Dictation" : value)
                        .tag(value)
                        .disabled(value == "apple-dictation" && !appleSpeechAvailable)
                }
            }
            .labelsHidden()
            .frame(width: 240)
        }
    }

    private func pickerBinding(_ key: String, marksCustom: Bool) -> Binding<String> {
        Binding(
            get: { store.stringValue(key) },
            set: {
                store.setDraft(.string($0), for: key)
                if marksCustom { store.setDraft(.string("custom"), for: "asr_profile") }
                if key == "asr_backend" {
                    let language = store.stringValue("asr_language")
                    if $0 == "apple-dictation" && language == "auto" {
                        store.setDraft(.string("en"), for: "asr_language")
                    } else if $0 != "apple-dictation", let base = language.split(separator: "-").first,
                              language.contains("-") {
                        store.setDraft(.string(base.lowercased()), for: "asr_language")
                    }
                }
            }
        )
    }
}
