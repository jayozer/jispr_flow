import AVFAudio
import Foundation
import Speech

// A one-shot helper isolates the macOS 26 Speech API from the macOS 14 app.
// stdin is a JSON header followed by raw mono Int16 PCM, never a filename.
@main
enum AppleSpeech {
    struct Header: Decodable {
        var language: String
        var sampleRate: Int
        var hints: [String]
    }

    enum Failure: Error {
        case invalidAudio, unavailableLocale
    }

    static func main() async {
        guard #available(macOS 26.0, *) else { exit(2) }
        do {
            let bytes = FileHandle.standardInput.readDataToEndOfFile()
            guard let newline = bytes.firstIndex(of: 10) else { exit(3) }
            let header = try JSONDecoder().decode(Header.self, from: bytes.prefix(upTo: newline))
            let text = try await recognize(header, bytes.suffix(from: newline + 1))
            FileHandle.standardOutput.write(Data(text.utf8))
        } catch Failure.unavailableLocale {
            exit(4)
        } catch {
            exit(5)
        }
    }

    @available(macOS 26.0, *)
    private static func recognize(_ header: Header, _ pcm: Data) async throws -> String {
        let requested = Locale(identifier: header.language)
        let installed = await DictationTranscriber.installedLocales
        let preferred = await DictationTranscriber.supportedLocale(equivalentTo: requested)
        let matching = installed.filter {
            $0.language.languageCode == requested.language.languageCode &&
            (requested.region == nil || $0.region == requested.region)
        }
        guard let locale = matching.first(where: { $0 == preferred }) ?? matching.first else {
            throw Failure.unavailableLocale
        }
        let module = DictationTranscriber(locale: locale, preset: .longDictation)
        guard let format = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [module]),
              format.channelCount == 1, header.sampleRate > 0,
              header.sampleRate <= 192000, pcm.count >= 2, pcm.count < Int(UInt32.max)
        else { throw Failure.invalidAudio }
        let analyzer = SpeechAnalyzer(modules: [module])
        let context = AnalysisContext()
        context.contextualStrings[.general] = header.hints
        try await analyzer.setContext(context)
        let reader = Task {
            var transcript = ""
            for try await result in module.results where result.isFinal {
                transcript += String(result.text.characters)
            }
            return transcript
        }
        do {
            let buffer = try convert(pcm, inputRate: header.sampleRate, format: format)
            let inputs = AsyncStream<AnalyzerInput>.makeStream()
            inputs.continuation.yield(AnalyzerInput(buffer: buffer))
            inputs.continuation.finish()
            _ = try await analyzer.analyzeSequence(inputs.stream)
            try await analyzer.finalizeAndFinishThroughEndOfInput()
            return try await reader.value
        } catch {
            reader.cancel()
            await analyzer.cancelAndFinishNow()
            throw error
        }
    }

    private static func convert(
        _ pcm: Data, inputRate: Int, format: AVAudioFormat
    ) throws -> AVAudioPCMBuffer {
        let frames = AVAudioFrameCount(pcm.count / 2)
        guard let inputFormat = AVAudioFormat(
            commonFormat: .pcmFormatInt16, sampleRate: Double(inputRate),
            channels: 1, interleaved: false
        ), let input = AVAudioPCMBuffer(pcmFormat: inputFormat, frameCapacity: frames),
            let samples = input.int16ChannelData?[0] else { throw Failure.invalidAudio }
        input.frameLength = frames
        _ = pcm.copyBytes(to: UnsafeMutableBufferPointer(start: samples, count: Int(frames)))
        if inputFormat == format { return input }
        let capacity = ceil(Double(frames) * format.sampleRate / Double(inputRate)) + 128
        guard capacity < Double(UInt32.max),
              let output = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: UInt32(capacity)),
              let converter = AVAudioConverter(from: inputFormat, to: format)
        else { throw Failure.invalidAudio }
        // AVAudioConverter requests the input synchronously during this call.
        nonisolated(unsafe) var sent = false
        nonisolated(unsafe) let source = input
        var error: NSError?
        let status = converter.convert(to: output, error: &error) { _, state in
            if sent {
                state.pointee = .endOfStream
                return nil
            }
            sent = true
            state.pointee = .haveData
            return source
        }
        guard status != .error, output.frameLength > 0 else { throw Failure.invalidAudio }
        return output
    }
}
