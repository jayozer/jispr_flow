/// The engine's successful event-tap diagnostic can race its start reply.
/// Clear Fn-specific feedback independently of the current dictation state.
struct FnHotkeyFeedback: Equatable {
    static let permissionDetail = "Fn hotkey needs permission"
    static let relaunchBanner = "Fn hotkey is paused. Quit JiSpr, then reopen it from Applications. "
        + "If Fn still fails, remove the old JiSpr entries from Accessibility and Input Monitoring "
        + "and add the copy in Applications."

    let state: DictationState
    let detail: String
    let banner: String?

    // A start reply confirms that a worker was launched. Only the listener
    // itself can confirm that its event tap was created successfully.
    static func awaitingAccess(
        state: DictationState, detail: String, mode: String?, hotkey: String?
    ) -> Bool {
        state == .warning && detail == permissionDetail
            && mode != "hands-free" && (hotkey ?? "fn").lowercased() == "fn"
    }

    static func isPermissionHint(_ diagnostic: String) -> Bool {
        diagnostic.hasPrefix("hint : Grant Accessibility AND Input Monitoring permission")
    }

    static func listenerActivated(
        state: DictationState,
        detail: String,
        banner: String?
    ) -> FnHotkeyFeedback {
        let wasPermissionWarning = state == .warning && detail == permissionDetail
        let wasPermissionBanner = banner?.hasPrefix("Fn hotkey is paused.") == true
        return FnHotkeyFeedback(
            state: wasPermissionWarning ? .idle : state,
            detail: wasPermissionWarning ? "Ready for your hotkey" : detail,
            banner: wasPermissionBanner ? nil : banner
        )
    }
}
