import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct AppModesSettingsView: View {
    let store: AppStore
    @State private var editing: AppProfile?
    @State private var removing: AppProfile?

    private var profiles: [AppProfile] {
        (store.snapshot?.appProfiles ?? []).sorted { $0.appID.localizedStandardCompare($1.appID) == .orderedAscending }
    }

    var body: some View {
        DetailPage("App Modes", subtitle: "Choose how JiSpr writes in each app on this Mac.") {
            SectionCard("Use app modes") {
                Toggle("Apply app settings and vocabulary", isOn: store.boolBinding("context_styles"))
                    .toggleStyle(.switch)
                    .disabled(!store.isEditable("context_styles"))
                Text("Match an app by its bundle identifier. Other apps keep your global writing settings.")
                    .font(.callout).foregroundStyle(.secondary)
            }
            SectionCard("Applications", subtitle: "Save each app separately. The app list stays on this Mac.") {
                if let message = store.snapshot?.profilesError {
                    Label(message, systemImage: "exclamationmark.triangle").foregroundStyle(.orange)
                } else {
                    if profiles.isEmpty {
                        Text("Use Developer Mode in a code editor or add a glossary of project names to a chat app.")
                            .foregroundStyle(.secondary)
                    }
                    ForEach(profiles) { profile in
                        profileRow(profile)
                        Divider()
                    }
                    Button {
                        store.clearProfileError()
                        editing = AppProfile()
                    } label: {
                        Label("Add Application…", systemImage: "plus")
                    }
                    .disabled(!store.isHostOnline || store.isSavingProfile)
                }
            }
        }
        .sheet(item: $editing) { profile in
            AppProfileEditor(
                profile: profile,
                existing: profiles,
                levels: store.options("cleanup_level"),
                styles: store.snapshot?.styles ?? [],
                canSave: store.isHostOnline && !store.isSavingProfile,
                error: store.profileError,
                save: store.saveProfile
            )
            .interactiveDismissDisabled(store.isSavingProfile)
            .onChange(of: store.profileRevision) { editing = nil }
        }
        .alert("Remove this app mode?", isPresented: Binding(
            get: { removing != nil },
            set: { if !$0 { removing = nil } }
        ), presenting: removing) { profile in
            Button("Remove", role: .destructive) { store.removeProfile(profile) }
            Button("Cancel", role: .cancel) {}
        } message: { profile in
            Text("JiSpr will stop using the saved writing options and vocabulary for \(profile.appID).")
        }
    }

    private func profileRow(_ profile: AppProfile) -> some View {
        let url = NSWorkspace.shared.urlForApplication(withBundleIdentifier: profile.appID)
        return HStack(spacing: 12) {
            if let url {
                Image(nsImage: NSWorkspace.shared.icon(forFile: url.path))
                    .resizable().frame(width: 32, height: 32)
            } else {
                Image(systemName: "app.dashed").font(.title2).frame(width: 32)
            }
            VStack(alignment: .leading, spacing: 4) {
                Text(url?.deletingPathExtension().lastPathComponent ?? profile.appID)
                    .font(.headline).lineLimit(1).truncationMode(.middle)
                Text([AppProfile.cleanupTitle(profile.cleanupLevel),
                      profile.style.isEmpty ? "" : profile.style.capitalized,
                      profile.vocabulary.isEmpty ? "" : "\(profile.vocabulary.count) terms"]
                    .filter { !$0.isEmpty }.joined(separator: " · "))
                    .font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            Button("Edit…") {
                store.clearProfileError()
                editing = profile
            }
            Button(role: .destructive) { removing = profile } label: {
                Image(systemName: "trash")
            }
            .accessibilityLabel("Remove mode for \(profile.appID)")
        }
        .help(profile.appID)
        .disabled(!store.isHostOnline || store.isSavingProfile)
    }
}

struct AppProfileEditor: View {
    let profile: AppProfile
    let existing: [AppProfile]
    let levels: [String]
    let styles: [String]
    let canSave: Bool
    let error: String?
    let save: (AppProfile) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var appID = ""
    @State private var cleanup = ""
    @State private var style = ""
    @State private var terms = ""
    @State private var choosing = false
    @State private var selectionError: String?

    private var value: AppProfile {
        AppProfile(
            appID: appID.trimmingCharacters(in: .whitespacesAndNewlines),
            cleanupLevel: cleanup, style: style, vocabulary: AppProfile.parseVocabulary(terms)
        )
    }

    private var duplicate: Bool {
        profile.appID.isEmpty && existing.contains { $0.appID.caseInsensitiveCompare(value.appID) == .orderedSame }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(profile.appID.isEmpty ? "Add an app mode" : "Edit app mode")
                .font(.title2.weight(.semibold))
            Text("Application").font(.headline)
            HStack {
                TextField("Bundle identifier, such as com.apple.mail", text: $appID)
                    .textFieldStyle(.roundedBorder)
                    .disabled(!profile.appID.isEmpty)
                if profile.appID.isEmpty {
                    Button("Choose App…") { choosing = true }
                }
            }
            if duplicate {
                Text("This app already has a mode. Edit its existing entry instead.")
                    .foregroundStyle(.orange)
            }
            HStack {
                Picker("Cleanup", selection: $cleanup) {
                    ForEach([""] + levels, id: \.self) {
                        Text(AppProfile.cleanupTitle($0)).tag($0)
                    }
                }
                Picker("Style", selection: $style) {
                    Text("Use global setting").tag("")
                    ForEach(styles, id: \.self) { Text($0.capitalized).tag($0) }
                }
                .disabled(cleanup == "literal" || cleanup == "none")
            }
            if cleanup == "literal" {
                Text("Developer Mode inserts the raw transcript. Commands, snippets and rewrites are off.")
                    .font(.callout).foregroundStyle(.secondary)
            }
            VStack(alignment: .leading, spacing: 6) {
                Text("Vocabulary").font(.headline)
                Text("Add names, products and technical terms, one per line. Put important terms first.")
                    .font(.callout).foregroundStyle(.secondary)
                TextEditor(text: $terms)
                    .font(.body)
                    .padding(6)
                    .frame(height: 128)
                    .background(.background, in: RoundedRectangle(cornerRadius: 7))
                    .overlay { RoundedRectangle(cornerRadius: 7).stroke(.separator) }
                    .accessibilityLabel("App vocabulary")
            }
            if let message = selectionError ?? error {
                Label(message, systemImage: "exclamationmark.triangle")
                    .font(.callout).foregroundStyle(.orange)
            }
            HStack {
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("Save App Mode") { save(value) }
                    .keyboardShortcut(.defaultAction)
                    .disabled(!canSave || duplicate || value.appID.isEmpty || value == profile)
            }
        }
        .frame(width: 520, alignment: .leading)
        .padding(24)
        .onAppear {
            appID = profile.appID
            cleanup = profile.cleanupLevel
            style = profile.style
            terms = profile.vocabulary.joined(separator: "\n")
        }
        .fileImporter(isPresented: $choosing, allowedContentTypes: [.applicationBundle]) { result in
            do {
                let url = try result.get()
                guard let id = Bundle(url: url)?.bundleIdentifier else {
                    selectionError = "Choose a macOS application with a bundle identifier."
                    return
                }
                selectionError = nil
                appID = id
            } catch {
                selectionError = error.localizedDescription
            }
        }
    }
}
