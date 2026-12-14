import SwiftUI

struct WritingSettingsView: View {
    let store: AppStore

    var body: some View {
        DetailPage("Writing", subtitle: "Shape the text JiSpr inserts for you.") {
            SectionCard("Polish and Style") {
                pickerRow(
                    "Cleanup level", key: "cleanup_level", options: store.options("cleanup_level"),
                    help: store.stringValue("cleanup_level") == "literal"
                        ? "Insert the raw transcript without commands, aliases or rewriting."
                        : "Choose Developer Mode for literal text, file paths and code."
                )
                pickerRow("Writing style", key: "style", options: store.snapshot?.styles ?? [])
                SettingRow(
                    "Additional prompt",
                    help: "Extra instructions appended to JiSpr's protected local prompt.",
                    source: store.source("lmstudio_system_prompt"),
                    editable: store.isEditable("lmstudio_system_prompt")
                ) {
                    TextEditor(text: store.stringBinding("lmstudio_system_prompt"))
                        .font(.body)
                        .frame(minHeight: 88)
                        .padding(5)
                        .background(.background, in: RoundedRectangle(cornerRadius: 7))
                        .overlay {
                            RoundedRectangle(cornerRadius: 7)
                                .stroke(.separator, lineWidth: 1)
                        }
                }
            }

            SectionCard("Context and Insertion") {
                pickerRow(
                    "Streaming", key: "streaming", options: store.options("streaming"),
                    help: "Live preview shows drafts in the floating pill. Sentence insertion requires hands-free mode."
                )
                if store.stringValue("streaming") == "live-preview" && !store.boolValue("floating_pill") {
                    Label("Enable the floating pill in Appearance to see live drafts.", systemImage: "info.circle")
                        .font(.callout).foregroundStyle(.secondary)
                }
                toggleRow(
                    "Focused-field context",
                    help: "Read nearby text locally so new writing continues naturally.",
                    key: "context_awareness"
                )
                pickerRow("Insert method", key: "insert_method", options: store.options("insert_method"))
                toggleRow(
                    "Preserve clipboard",
                    help: "Restore the previous clipboard after pasting unless something else was copied.",
                    key: "preserve_clipboard"
                )
            }

            SectionCard("Local Translation") {
                SettingRow(
                    "Translate into",
                    help: "Enter a language or leave blank to turn off. Requires a general-purpose LM Studio model.",
                    source: store.source("translation_target"),
                    editable: store.isEditable("translation_target")
                ) {
                    TextField("Spanish, French…", text: store.stringBinding("translation_target"))
                        .textFieldStyle(.roundedBorder)
                        .frame(width: 240)
                        .accessibilityLabel("Translation target language")
                }
            }

            SectionCard("Transforms", subtitle: "Optional rewrites after dictation") {
                pickerRow(
                    "Default transform",
                    key: "transform_default",
                    options: store.snapshot?.transforms ?? []
                )
                pickerRow(
                    "Auto-transform",
                    key: "auto_transform",
                    options: [""] + (store.snapshot?.transforms ?? []),
                    emptyLabel: "Disabled"
                )
                SettingRow(
                    "Transform hotkey",
                    source: store.source("transform_hotkey"),
                    editable: store.isEditable("transform_hotkey")
                ) {
                    TextField("Disabled", text: store.stringBinding("transform_hotkey"))
                        .textFieldStyle(.roundedBorder)
                        .frame(width: 220)
                }
                SettingRow(
                    "Voice command hotkey",
                    source: store.source("command_hotkey"),
                    editable: store.isEditable("command_hotkey")
                ) {
                    TextField("Disabled", text: store.stringBinding("command_hotkey"))
                        .textFieldStyle(.roundedBorder)
                        .frame(width: 220)
                }
            }
        }
    }

    @ViewBuilder
    private func pickerRow(
        _ title: String,
        key: String,
        options: [String],
        emptyLabel: String = "",
        help: String? = nil
    ) -> some View {
        SettingRow(title, help: help, source: store.source(key), editable: store.isEditable(key)) {
            Picker(title, selection: store.stringBinding(key)) {
                ForEach(options, id: \.self) { value in
                    if key == "cleanup_level" {
                        Text(AppProfile.cleanupTitle(value)).tag(value)
                    } else if key == "streaming" {
                        Text(value == "live-preview" ? "Live preview" :
                            value == "sentence" ? "Sentence insertion" : "Off")
                            .tag(value)
                            .disabled(value == "sentence" && store.stringValue("mode") != "hands-free")
                    } else {
                        Text(value.isEmpty ? emptyLabel : value).tag(value)
                    }
                }
            }
            .labelsHidden()
            .frame(width: 240)
        }
    }

    @ViewBuilder
    private func toggleRow(_ title: String, help: String, key: String) -> some View {
        SettingRow(
            title,
            help: help,
            source: store.source(key),
            editable: store.isEditable(key)
        ) {
            Toggle(title, isOn: store.boolBinding(key))
                .labelsHidden()
                .toggleStyle(.switch)
        }
    }
}
