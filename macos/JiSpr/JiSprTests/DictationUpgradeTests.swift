import XCTest
@testable import JiSpr

final class DictationUpgradeTests: XCTestCase {
    private func pill(_ state: DictationState, _ detail: String, at position: String = "caret") -> FloatingPillConfiguration {
        FloatingPillConfiguration(enabled: true, style: "compact", state: state, detail: detail,
                                  audioLevel: 0.4, hotkey: "fn", position: position)
    }

    func testPreviewShowsRecentDraftOnlyDuringPreview() {
        let transcript = String(repeating: "hello ", count: 30) + "last\nword"
        for position in ["caret", "bottom"] {
            let draft = FloatingPillPresentation(configuration: pill(.preview, transcript, at: position))
            XCTAssertTrue(draft.draft?.hasSuffix("last word") == true)
            XCTAssertLessThanOrEqual(draft.draft?.count ?? 1000, 140)
            XCTAssertGreaterThan(draft.width, 260)
            XCTAssertNil(FloatingPillPresentation(configuration: pill(.inserted, transcript, at: position)).draft)
        }
        XCTAssertNil(FloatingPillPresentation(configuration: pill(.preview, " ")).draft)
    }

    func testDeliveryOutcomesAreDistinctAndRemainVisibleAfterIdle() {
        for value in ["held", "copied"] {
            let state = DictationState(hostValue: value)
            XCTAssertFalse(state.isBusy)
            XCTAssertNotEqual(state, .error)
            XCTAssertNotEqual(state.title, DictationState.inserted.title)
            XCTAssertEqual(FloatingPillController.transition(
                for: pill(.idle, ""), displayed: pill(state, ""), idlePending: false
            ), .delayIdle)
        }
        XCTAssertEqual(Set(LastDictationAction.allCases.map(\.rawValue)),
                       ["copy_last", "paste_last", "undo_last", "restore_raw"])
    }

    func testProfileRoundTripsAndVocabularyKeepsPreferredSpelling() throws {
        let terms = AppProfile.parseVocabulary("  GitHub  \n\nJiSpr\ngithub\n\r\n")
        XCTAssertEqual(terms, ["GitHub", "JiSpr"])
        let profile = AppProfile(appID: "example.editor", cleanupLevel: "literal", vocabulary: terms)
        let bytes = try JSONSerialization.data(withJSONObject: profile.payload)
        XCTAssertEqual(try JSONDecoder().decode(AppProfile.self, from: bytes), profile)
        XCTAssertTrue(AppProfile.cleanupTitle("literal").contains("Developer Mode"))
    }

    func testTimingAndPreviewPayloadsDecode() throws {
        let event = try JSONDecoder().decode(HostMessage.self, from: Data("""
        {"v":1,"event":"timing","timing":{"queue_ms":2,"recognition_ms":31.1,
         "polish_ms":2.1,"insertion_ms":4.2,"total_ms":39.4}}
        """.utf8))
        XCTAssertEqual(event.timing?.totalMS, 39.4)
        XCTAssertEqual(event.timing?.queueMS, 2)
        XCTAssertNil(event.timing?.route)
        let processing = try JSONDecoder().decode(HostMessage.self, from: Data("""
        {"v":1,"event":"state","state":"processing","detail":"","release_elapsed_ms":4.8}
        """.utf8))
        XCTAssertEqual(processing.release_elapsed_ms, 4.8)
    }

    func testTimingKeepsHumanReadableRouteWithoutRequiringQueueData() throws {
        for route in ["S1-mini", "Qwen4", "Rules · fallback", "Literal"] {
            let event = try JSONDecoder().decode(HostMessage.self, from: Data("""
            {"v":1,"event":"timing","timing":{"route":"\(route)","recognition_ms":20,
             "polish_ms":3,"insertion_ms":1,"total_ms":24}}
            """.utf8))
            XCTAssertEqual(event.timing?.route, route)
            XCTAssertNil(event.timing?.queueMS)
        }
    }

    @MainActor
    func testSetupPreservesAutomaticRoutingWhenSwitchingSpeechModels() {
        let commands = SetupTestCommands()
        let setup = SetupStore { commands.send($0, payload: $1) }
        setup.beginSession()
        setup.receiveReply(id: commands.lastID("setup_catalog"),
                           result: SetupTestFixtures.catalog(polish: "auto"))
        XCTAssertTrue(setup.supportsAutomaticPolish)
        XCTAssertEqual(setup.polishBackend, "auto")
        setup.openModels()
        setup.selectModel(SetupTestFixtures.multilingualID)
        setup.applySelection()
        let changes = commands.calls.last?.payload
        XCTAssertEqual(changes?["polish_backend"] as? String, "auto")
        XCTAssertNil(changes?["normalizer_model"])
        XCTAssertNil(changes?["rewrite_model"])
        XCTAssertNil(changes?["lmstudio_model"])
    }

    @MainActor
    func testSetupOffersAutomaticRoutingOnlyOnSupportedHostsAndPreservesEdits() {
        let (setup, commands) = makeSetup()
        setup.updatePolishOptions(["lmstudio", "rules"])
        setup.setPolishBackend("auto")
        XCTAssertEqual(setup.polishBackend, "rules")
        setup.updatePolishOptions(["lmstudio", "rules", "auto"])
        setup.setPolishBackend("auto")
        setup.receiveReply(id: commands.lastID("setup_catalog"),
                           result: SetupTestFixtures.catalog(polish: "lmstudio"))
        XCTAssertEqual(setup.polishBackend, "auto")
        setup.setPolishBackend("lmstudio")
        setup.savedPolishBackend("auto")
        setup.applySelection()
        XCTAssertEqual(commands.calls.last?.payload["polish_backend"] as? String, "auto")
    }

    @MainActor
    func testOlderHostDropsAnUnsupportedAutomaticDraft() {
        let (setup, commands) = makeSetup()
        setup.updatePolishOptions(["lmstudio", "rules", "auto"])
        setup.setPolishBackend("auto")
        setup.endSession()
        setup.beginSession()
        setup.updatePolishOptions(["lmstudio", "rules"])
        setup.receiveReply(id: commands.lastID("setup_catalog"),
                           result: SetupTestFixtures.catalog(polish: "lmstudio"))
        XCTAssertFalse(setup.supportsAutomaticPolish)
        XCTAssertEqual(setup.polishBackend, "lmstudio")
        setup.applySelection()
        XCTAssertEqual(commands.calls.last?.payload["polish_backend"] as? String, "lmstudio")
    }

    @MainActor
    private func makeSetup() -> (SetupStore, SetupTestCommands) {
        let commands = SetupTestCommands()
        let model = SetupStore { commands.send($0, payload: $1) }
        model.beginSession()
        model.receiveReply(id: commands.lastID("setup_catalog"), result: SetupTestFixtures.catalog())
        model.openModels()
        return (model, commands)
    }

    @MainActor
    func testPracticeTimingRequiresInsertionAndResetsAtNewRecording() throws {
        let (setup, commands) = makeSetup()
        setup.applySelection()
        setup.receiveReply(id: commands.lastID("setup_apply"), result: ["applied": .bool(true)])
        setup.updatePermissions(accessibility: true, inputMonitoring: true, microphone: true)
        setup.continueToPractice()
        setup.startPractice()
        setup.updateEngine(state: .recording, detail: "", audioLevel: 0.5)
        setup.markProcessing(elapsedMS: 17, now: 10)
        setup.setPracticeText("Expected", now: 10.2)
        XCTAssertNil(setup.practiceArrivalMS)
        let event = try JSONDecoder().decode(HostMessage.self, from: Data("""
        {"v":1,"event":"dictation","inserted":true,"app_id":"","dictation":null}
        """.utf8))
        XCTAssertNil(event.dictation)
        setup.receivePracticeDictation(inserted: try XCTUnwrap(event.inserted), appID: event.app_id)
        XCTAssertEqual(try XCTUnwrap(setup.practiceArrivalMS), 217, accuracy: 0.01)
        setup.setPracticeText("Edited", now: 12)
        XCTAssertEqual(try XCTUnwrap(setup.practiceArrivalMS), 217, accuracy: 0.01)
        setup.updateEngine(state: .idle, detail: "", audioLevel: 0)
        setup.updateEngine(state: .recording, detail: "", audioLevel: 0.5)
        XCTAssertNil(setup.practiceArrivalMS)
    }

    @MainActor
    func testComparisonSuppressesStaleJobsAndLeavesModelUnchanged() throws {
        let (setup, commands) = makeSetup()
        let comparison = setup.comparison
        comparison.open(models: setup.comparableModels)
        XCTAssertEqual(comparison.selection.count, 2)
        comparison.start()
        comparison.start()
        XCTAssertEqual(commands.calls.filter { $0.command == "compare_start" }.count, 1)
        setup.receiveReply(id: commands.lastID("compare_start"), result: [:])
        comparison.stop()
        setup.receiveReply(id: commands.lastID("compare_stop"), result: ["count": .int(1)])
        comparison.run(models: setup.comparableModels, language: "es")
        let call = try XCTUnwrap(commands.calls.last)
        XCTAssertEqual(call.command, "compare_run")
        XCTAssertEqual(call.payload["model_ids"] as? [String], [SetupTestFixtures.multilingualID])
        let id = try XCTUnwrap(call.payload["job_id"] as? String)
        let bytes = Data("""
        {"v":1,"event":"comparison","comparison":{"job_id":"\(id)","done":true,
        "results":[{"model_id":"parakeet-v3","transcripts":["hola"],"median_ms":27.3,"error":""}]}}
        """.utf8)
        let update = try XCTUnwrap(JSONDecoder().decode(HostMessage.self, from: bytes).comparison)
        comparison.receive(VoiceComparison(jobID: "old", results: update.results, done: true))
        XCTAssertEqual(comparison.stage, .running)
        XCTAssertTrue(comparison.results.isEmpty)
        comparison.receive(update)
        XCTAssertEqual(comparison.results.first?.transcripts, ["hola"])
        XCTAssertEqual(setup.selectedModelID, SetupTestFixtures.englishID)
        comparison.reset(close: true)
        XCTAssertEqual(commands.calls.last?.command, "compare_reset")
        comparison.receive(update)
        XCTAssertTrue(comparison.results.isEmpty)
        XCTAssertFalse(comparison.isOpen)
    }

    @MainActor
    func testClosingDuringCaptureDiscardsLateReplies() {
        let (setup, commands) = makeSetup()
        let comparison = setup.comparison
        comparison.open(models: setup.comparableModels)
        comparison.start()
        let startID = commands.lastID("compare_start")
        var resumed = false
        comparison.onClose = { resumed = true }
        setup.onWindowClosed()
        XCTAssertFalse(resumed)
        XCTAssertTrue(setup.receiveReply(id: startID, result: [:]))
        XCTAssertEqual(comparison.stage, .resetting)
        setup.receiveReply(id: commands.lastID("compare_reset"), result: [:])
        XCTAssertTrue(resumed)
        XCTAssertEqual(comparison.stage, .idle)
        XCTAssertEqual(comparison.samples, 0)
    }

    @MainActor
    func testComparisonLimitsSamplesAndSurfacesMicrophoneFailures() {
        let (setup, commands) = makeSetup()
        let comparison = setup.comparison
        comparison.open(models: setup.comparableModels)
        comparison.start()
        setup.receiveError(id: commands.lastID("compare_start"), message: "No microphone")
        XCTAssertEqual(comparison.stage, .idle)
        XCTAssertEqual(comparison.errorMessage, "No microphone")
        for index in 1...3 {
            comparison.start()
            setup.receiveReply(id: commands.lastID("compare_start"), result: [:])
            comparison.stop()
            setup.receiveReply(id: commands.lastID("compare_stop"), result: ["count": .int(index)])
        }
        comparison.start()
        XCTAssertEqual(comparison.stage, .idle)
        XCTAssertNil(comparison.errorMessage)
        XCTAssertEqual(comparison.samples, 3)
    }
}
