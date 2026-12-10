import AppKit
import ApplicationServices
import AVFoundation
import Carbon
import Foundation
import SwiftUI
import UniformTypeIdentifiers

// MARK: - Bounded Privacy-Safe Rotating Logger (<= 200 KB total on disk, mode 0700/0600)

final class BoundedLogger {
    static let shared = BoundedLogger()

    private let queue = DispatchQueue(label: "com.local.vanishcam.logger", qos: .utility)
    private let maxBytes: UInt64 = 100 * 1024
    private let iso = ISO8601DateFormatter()
    private var lastLine = ""
    private var lastLineCount = 0
    private var lastLineTime = Date.distantPast

    let logDir: URL
    let logFile: URL
    let backupFile: URL

    private init() {
        logDir = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Logs/VanishCam", isDirectory: true)
        logFile = logDir.appendingPathComponent("vanishcam.log")
        backupFile = logDir.appendingPathComponent("vanishcam.log.1")
        ensureDir()
    }

    private func ensureDir() {
        let fm = FileManager.default
        if !fm.fileExists(atPath: logDir.path) {
            try? fm.createDirectory(at: logDir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        } else {
            try? fm.setAttributes([.posixPermissions: 0o700], ofItemAtPath: logDir.path)
        }
    }

    func log(_ level: String, _ message: String) {
        let trimmed = message.replacingOccurrences(of: "\r", with: "").trimmingCharacters(in: .newlines)
        guard !trimmed.isEmpty else { return }
        let clipped = trimmed.count > 512 ? String(trimmed.prefix(512)) + "..." : trimmed
        queue.async { [weak self] in
            self?.writeLineLocked(level: level, message: clipped)
        }
    }

    private func writeLineLocked(level: String, message: String) {
        let now = Date()
        if message == lastLine && now.timeIntervalSince(lastLineTime) < 1.0 {
            lastLineCount += 1
            if lastLineCount > 10 { return }
        } else {
            lastLine = message
            lastLineCount = 1
            lastLineTime = now
        }

        ensureDir()
        let fm = FileManager.default
        if let attrs = try? fm.attributesOfItem(atPath: logFile.path),
           let size = attrs[.size] as? UInt64,
           size >= maxBytes {
            try? fm.removeItem(at: backupFile)
            try? fm.moveItem(at: logFile, to: backupFile)
        }

        let line = "\(iso.string(from: now)) [\(level)] \(message)\n"
        guard let data = line.data(using: .utf8) else { return }

        if !fm.fileExists(atPath: logFile.path) {
            fm.createFile(atPath: logFile.path, contents: data, attributes: [.posixPermissions: 0o600])
        } else if let fh = try? FileHandle(forWritingTo: logFile) {
            _ = try? fh.seekToEnd()
            try? fh.write(contentsOf: data)
            try? fh.close()
        }
    }
}

// MARK: - Models & Observable UI Store

struct CustomVoiceOption: Decodable, Identifiable, Hashable {
    var id: String { slug }
    let slug: String
    let label: String
}

struct EngineStatus: Decodable {
    let type: String
    let state: String?
    let bg_mode: String?
    let effect_style: String?
    let virtual_bg_label: String?
    let bg_revision: Int?
    let has_bg: Bool?
    let has_room_bg: Bool?
    let vcam_ready: Bool?
    let vcam_device: String?
    let vcam_error: String?
    let gesture_enabled: Bool?
    let gesture_mode: String?
    let onboarding_done: Bool?
    let leave_call_after_vanish: Bool?
    let reappear_gesture: Bool?
    let preview_enabled: Bool?
    let camera_index: Int?
    let countdown: Double?
    let namaste_progress: Double?
    let namaste_source: String?
    let hands_count: Int?
    let fps: Double?
    let voice_enabled: Bool?
    let voice_starting: Bool?
    let voice_ready: Bool?
    let voice_preset: String?
    let voice_poof_sfx: Bool?
    let voice_monitor: Bool?
    let voice_input_device: String?
    let voice_output_device: String?
    let voice_has_virtual_mic: Bool?
    let voice_ai_available: Bool?
    let voice_ai_loading: Bool?
    let voice_testing: Bool?
    let voice_recording: Bool?
    let voice_error: String?
    let voice_warning: String?
    let voice_in_level: Double?
    let voice_out_level: Double?
    let voice_custom_clips: [CustomVoiceOption]?
    let voice_inputs: [String]?
    let voice_outputs: [String]?
    let message: String?
    let level: String?
}

struct CameraOption: Identifiable, Hashable {
    var id: String { uniqueID }
    let index: Int
    let uniqueID: String
    let name: String
}

final class PanelViewModel: ObservableObject {
    @Published var isRunning = false
    @Published var isStopping = false
    @Published var engineState = "OFF"
    @Published var bgMode: String = "virtual" // "virtual" | "blur" | "real"
    @Published var effectStyle: String = "poof" // "poof" | "mist" | "vortex"
    @Published var virtualBgLabel: String = "Mountains"
    @Published var hasBackground = false
    @Published var hasRoomBackground = false
    @Published var targetThumbnail: NSImage?
    @Published var vcamReady = false
    @Published var vcamDevice: String?
    @Published var vcamError: String?
    @Published var gestureEnabled = true
    @Published var gestureMode: String = "namaste" // "namaste" | "peace" | "wave"
    @Published var leaveCallAfterVanish = false
    @Published var accessibilityTrusted = false
    @Published var showOnboarding = false
    @Published var onboardingStep: Int = 0
    @Published var reappearGestureEnabled = true
    @Published var countdown: Double = 0
    @Published var namasteProgress: Double = 0
    @Published var namasteSource: String = "none"
    @Published var handsCount: Int = 0
    @Published var fps: Double = 0
    @Published var noticeText: String?
    @Published var previewImage: NSImage?
    @Published var cameras: [CameraOption] = []
    @Published var selectedCameraIndex: Int = 0
    @Published var captureQuitsAfter = false
    @Published var obsInstalled = true
    @Published var voiceEnabled = false
    @Published var voiceStarting = false
    @Published var voiceReady = false
    @Published var voicePreset = "narrator"
    @Published var voicePoofSfx = true
    @Published var voiceMonitor = false
    @Published var voiceInputDevice: String?
    @Published var voiceOutputDevice: String?
    @Published var voiceHasVirtualMic = false
    @Published var voiceAiAvailable = false
    @Published var voiceAiLoading = false
    @Published var voiceTesting = false
    @Published var voiceRecording = false
    @Published var voiceError: String?
    @Published var voiceWarning: String?
    @Published var voiceInLevel: Double = 0
    @Published var voiceOutLevel: Double = 0
    @Published var voiceCustomClips: [CustomVoiceOption] = []
    @Published var voiceInputs: [String] = []
    @Published var voiceOutputs: [String] = []

    var onTogglePower: (() -> Void)?
    var onCapture: (() -> Void)?
    var onCaptureAndOff: (() -> Void)?
    var onToggleVanish: (() -> Void)?
    var onSelectBgMode: ((String) -> Void)?
    var onSelectEffectStyle: ((String) -> Void)?
    var onChooseVirtualImage: (() -> Void)?
    var onSelectVirtualPreset: ((String) -> Void)?
    var onToggleGesture: ((Bool) -> Void)?
    var onSelectGestureMode: ((String) -> Void)?
    var onToggleLeaveCall: ((Bool) -> Void)?
    var onOpenAccessibilitySettings: (() -> Void)?
    var onCompleteOnboarding: (() -> Void)?
    var onReplayOnboarding: (() -> Void)?
    var onToggleReappearGesture: ((Bool) -> Void)?
    var onSelectCamera: ((Int) -> Void)?
    var onOpenCameraExtensions: (() -> Void)?
    var onOpenOBS: (() -> Void)?
    var onOpenLogs: (() -> Void)?
    var onDismissNotice: (() -> Void)?
    var onToggleVoice: ((Bool) -> Void)?
    var onSelectVoicePreset: ((String) -> Void)?
    var onToggleVoicePoofSfx: ((Bool) -> Void)?
    var onToggleVoiceMonitor: ((Bool) -> Void)?
    var onSelectVoiceInput: ((String) -> Void)?
    var onSelectVoiceOutput: ((String) -> Void)?
    var onImportCustomVoice: (() -> Void)?
    var onRecordCustomVoice: (() -> Void)?
    var onDeleteCustomVoice: ((String) -> Void)?
    var onTestVoice: (() -> Void)?
    var onInstallBlackHole: (() -> Void)?
    var onInstallVoiceAI: (() -> Void)?
    var onCopyCommand: ((String, String) -> Void)?
}

// MARK: - Pure-SwiftUI Apple Control Center Switch

struct AppleSwitch: View {
    let isOn: Bool
    var disabled: Bool = false
    var action: (Bool) -> Void

    var body: some View {
        Button {
            guard !disabled else { return }
            action(!isOn)
        } label: {
            ZStack(alignment: isOn ? .trailing : .leading) {
                Capsule()
                    .fill(
                        isOn
                            ? Color(red: 0.22, green: 0.56, blue: 1.0)
                            : Color.white.opacity(0.20)
                    )
                    .frame(width: 38, height: 22)
                Circle()
                    .fill(Color.white)
                    .shadow(color: .black.opacity(0.28), radius: 1.5, x: 0, y: 1)
                    .frame(width: 18, height: 18)
                    .padding(2)
            }
            .opacity(disabled ? 0.45 : 1.0)
            .animation(.spring(response: 0.22, dampingFraction: 0.82), value: isOn)
        }
        .buttonStyle(.plain)
        .disabled(disabled)
    }
}

// MARK: - Native Apple-Style SwiftUI Control Panel

struct VanishCamPanelView: View {
    @ObservedObject var vm: PanelViewModel
    @State private var showSettings = false
    @State private var showTargetOverlay = false
    @State private var showVoice = false

    private static let studioVoicePresets: [(id: String, title: String)] = [
        ("off", "Normal Mic"),
        ("podcast", "Podcast Pro"),
        ("narrator", "Cinema Narrator"),
        ("dark_lord", "Dark Helmet"),
        ("radio", "1940s Radio"),
        ("helium", "Helium"),
        ("droid", "Cyber Droid"),
        ("god_voice", "God Voice"),
    ]

    private static let builtinAiVoices: [(slug: String, title: String)] = [
        ("velvet_narrator", "Velvet Narrator"),
        ("movie_trailer", "Movie Trailer"),
        ("british_narrator", "British Narrator"),
    ]

    private var activeVoiceLabel: String {
        let raw: String
        if vm.voicePreset.hasPrefix("ai:") {
            let slug = String(vm.voicePreset.dropFirst(3))
            raw = Self.builtinAiVoices.first(where: { $0.slug == slug })?.title ?? slug
        } else if vm.voicePreset.hasPrefix("custom:") {
            let slug = String(vm.voicePreset.dropFirst(7))
            raw = vm.voiceCustomClips.first(where: { $0.slug == slug })?.label ?? slug
        } else {
            raw = Self.studioVoicePresets.first(where: { $0.id == vm.voicePreset })?.title ?? "Voice"
        }
        return raw.count > 15 ? String(raw.prefix(14)) + "…" : raw
    }

    private var canToggleVanish: Bool {
        vm.isRunning && vm.hasBackground && (vm.engineState == "LIVE" || vm.engineState == "VANISHED")
    }

    private var needsRoomCapture: Bool {
        vm.bgMode != "virtual"
    }

    private var effectDisplayName: String {
        switch vm.effectStyle {
        case "mist": return "Soft Mist"
        case "vortex": return "Dust Devil"
        default: return "Smoke Poof"
        }
    }

    private var effectIconName: String {
        switch vm.effectStyle {
        case "mist": return "aqi.medium"
        case "vortex": return "tornado"
        default: return "cloud.fill"
        }
    }

    private var gestureBadgeTitle: String {
        switch vm.gestureMode {
        case "peace": return "✌️ Peace"
        case "wave": return "👋 Wave"
        default: return "🙏 Namaste"
        }
    }

    private var gestureHoldPrompt: String {
        let returning = vm.engineState == "VANISHED"
        switch vm.gestureMode {
        case "peace":
            return returning ? "Hold ✌️ Peace to return…" : "Hold ✌️ Peace to vanish…"
        case "wave":
            return returning ? "Keep waving 👋 to return…" : "Keep waving 👋 to vanish…"
        default:
            return returning ? "Hold 🙏 Namaste to return…" : "Hold 🙏 Namaste to vanish…"
        }
    }

    private func cycleGestureMode() {
        if !vm.gestureEnabled {
            vm.onToggleGesture?(true)
            return
        }
        let order = ["namaste", "peace", "wave"]
        let idx = order.firstIndex(of: vm.gestureMode) ?? 0
        vm.onSelectGestureMode?(order[(idx + 1) % order.count])
    }

    private func closeVoiceOverlay() {
        showVoice = false
        if vm.voiceMonitor {
            vm.onToggleVoiceMonitor?(false)
        }
    }

    private var vanishTargetTitle: String {
        switch vm.bgMode {
        case "virtual": return vm.virtualBgLabel
        case "blur": return vm.hasRoomBackground ? "Blurred Room" : "No Room Captured"
        default: return vm.hasRoomBackground ? "Captured Room" : "No Room Captured"
        }
    }

    private var statusDotColor: Color {
        if !vm.isRunning { return Color.secondary.opacity(0.6) }
        switch vm.engineState {
        case "STARTING": return .blue
        case "CAPTURING": return .cyan
        case "VANISHING", "VANISHED": return Color(red: 0.68, green: 0.52, blue: 1.0)
        case "REAPPEARING": return .mint
        default: return vm.vcamReady ? Color(red: 0.22, green: 0.85, blue: 0.48) : .orange
        }
    }

    private var statusTitle: String {
        if vm.isStopping { return "Stopping…" }
        if !vm.isRunning { return "Camera Off · Idle" }
        switch vm.engineState {
        case "STARTING": return "Starting camera…"
        case "CAPTURING": return "Capturing empty room"
        case "VANISHING": return "Vanishing…"
        case "VANISHED": return "Vanished"
        case "REAPPEARING": return "Returning…"
        default:
            return vm.vcamReady ? (vm.vcamDevice ?? "OBS Virtual Camera") : "Preview Only"
        }
    }

    var body: some View {
        VStack(spacing: 12) {
            // 1. Hero 16:9 Pure Video Stage
            ZStack {
                RoundedRectangle(cornerRadius: 14, style: .continuous)
                    .fill(
                        LinearGradient(
                            colors: [Color(white: 0.11), Color(white: 0.07)],
                            startPoint: .top,
                            endPoint: .bottom
                        )
                    )

                if vm.isRunning, let img = vm.previewImage {
                    Image(nsImage: img)
                        .resizable()
                        .aspectRatio(contentMode: .fill)
                        .scaleEffect(x: -1, y: 1) // FaceTime-style self-view mirror
                        .frame(width: 672, height: 378)
                        .clipped()
                } else if vm.isRunning {
                    VStack(spacing: 10) {
                        ProgressView()
                            .controlSize(.regular)
                        Text("Starting camera & Namaste engine…")
                            .font(.system(size: 13, weight: .medium))
                            .foregroundStyle(.secondary)
                    }
                } else {
                    VStack(spacing: 12) {
                        ZStack {
                            Circle()
                                .fill(Color.white.opacity(0.06))
                                .frame(width: 58, height: 58)
                            Image(systemName: "wind")
                                .font(.system(size: 26, weight: .medium))
                                .foregroundStyle(.white.opacity(0.85))
                        }
                        VStack(spacing: 4) {
                            Text("VanishCam is Off")
                                .font(.system(size: 16, weight: .semibold))
                                .foregroundStyle(.white)
                            Text("Zero background CPU or webcam access until you turn it on.")
                                .font(.system(size: 12.5))
                                .foregroundStyle(.secondary)
                        }
                        Button {
                            vm.onTogglePower?()
                        } label: {
                            Label("Turn On Camera", systemImage: "power")
                                .font(.system(size: 13, weight: .semibold))
                                .padding(.horizontal, 16)
                                .padding(.vertical, 8)
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(Color(red: 0.24, green: 0.52, blue: 0.98))
                        .controlSize(.regular)
                        .padding(.top, 2)
                    }
                }

                // Top Frosted Glass Status Overlay
                VStack {
                    HStack(spacing: 8) {
                        HStack(spacing: 7) {
                            Circle()
                                .fill(statusDotColor)
                                .frame(width: 7.5, height: 7.5)
                            Text(statusTitle)
                                .font(.system(size: 12, weight: .semibold))
                                .foregroundStyle(.white)
                            if vm.isRunning && vm.fps > 1 && vm.engineState == "LIVE" {
                                Text(String(format: "· %.0f fps", vm.fps))
                                    .font(.system(size: 11.5, weight: .regular))
                                    .foregroundStyle(.white.opacity(0.65))
                            }
                        }
                        .padding(.horizontal, 11)
                        .padding(.vertical, 6)
                        .background(.ultraThinMaterial, in: Capsule())
                        .overlay(Capsule().strokeBorder(Color.white.opacity(0.14), lineWidth: 0.75))

                        Spacer()

                        Button {
                            withAnimation(.easeInOut(duration: 0.18)) {
                                if showVoice {
                                    closeVoiceOverlay()
                                } else {
                                    showVoice = true
                                    showSettings = false
                                    showTargetOverlay = false
                                    if vm.showOnboarding { vm.onCompleteOnboarding?() }
                                }
                            }
                        } label: {
                            HStack(spacing: 5) {
                                Circle()
                                    .fill(vm.voiceReady ? Color(red: 0.22, green: 0.85, blue: 0.48) : (vm.voiceEnabled ? Color.orange : Color.white.opacity(0.35)))
                                    .frame(width: 6, height: 6)
                                Image(systemName: "waveform")
                                    .font(.system(size: 11, weight: .semibold))
                                Text(vm.voiceEnabled ? activeVoiceLabel : "Voice")
                                    .font(.system(size: 11.5, weight: .semibold))
                                    .lineLimit(1)
                            }
                            .foregroundStyle(.white.opacity(showVoice || vm.voiceEnabled ? 0.96 : 0.85))
                            .padding(.horizontal, 10)
                            .padding(.vertical, 5.5)
                            .background(
                                showVoice ? AnyShapeStyle(Color(red: 0.22, green: 0.54, blue: 0.98)) : AnyShapeStyle(.ultraThinMaterial),
                                in: Capsule()
                            )
                            .overlay(Capsule().strokeBorder(Color.white.opacity(0.16), lineWidth: 0.75))
                        }
                        .buttonStyle(.plain)
                        .help("Voice Studio: studio character voices & 10s local AI voice cloning")

                        Button {
                            cycleGestureMode()
                        } label: {
                            Text(vm.gestureEnabled ? gestureBadgeTitle : "Gesture Off")
                                .font(.system(size: 11.5, weight: .semibold))
                                .foregroundStyle(vm.gestureEnabled ? .white : .white.opacity(0.55))
                                .padding(.horizontal, 10)
                                .padding(.vertical, 5.5)
                                .background(.ultraThinMaterial, in: Capsule())
                                .overlay(Capsule().strokeBorder(Color.white.opacity(0.16), lineWidth: 0.75))
                        }
                        .buttonStyle(.plain)
                        .help("Click to cycle vanish gesture: 🙏 Namaste, ✌️ Peace Sign, 👋 Wave")

                        Button {
                            withAnimation(.easeInOut(duration: 0.18)) {
                                showSettings.toggle()
                                if showSettings {
                                    if showVoice { closeVoiceOverlay() }
                                    showTargetOverlay = false
                                    if vm.showOnboarding { vm.onCompleteOnboarding?() }
                                }
                            }
                        } label: {
                            Image(systemName: showSettings ? "xmark" : "gearshape.fill")
                                .font(.system(size: 12, weight: .semibold))
                                .foregroundStyle(.white.opacity(0.90))
                                .frame(width: 28, height: 28)
                                .background(
                                    showSettings ? AnyShapeStyle(Color(red: 0.22, green: 0.54, blue: 0.98)) : AnyShapeStyle(.ultraThinMaterial),
                                    in: Circle()
                                )
                                .overlay(Circle().strokeBorder(Color.white.opacity(0.16), lineWidth: 0.75))
                        }
                        .buttonStyle(.plain)
                        .help("Settings & shortcuts")
                    }
                    .padding(12)

                    Spacer()

                    // Animated Gesture Hold Lock Ring
                    if vm.isRunning && vm.namasteProgress > 0.04 && (vm.engineState == "LIVE" || vm.engineState == "VANISHED") {
                        HStack(spacing: 10) {
                            ZStack {
                                Circle()
                                    .stroke(Color.white.opacity(0.22), lineWidth: 3)
                                    .frame(width: 22, height: 22)
                                Circle()
                                    .trim(from: 0, to: CGFloat(min(1.0, vm.namasteProgress)))
                                    .stroke(
                                        Color(red: 1.0, green: 0.80, blue: 0.25),
                                        style: StrokeStyle(lineWidth: 3, lineCap: .round)
                                    )
                                    .rotationEffect(.degrees(-90))
                                    .frame(width: 22, height: 22)
                            }
                            Text(gestureHoldPrompt)
                                .font(.system(size: 12.5, weight: .semibold))
                                .foregroundStyle(.white)
                            Text("\(Int(round(vm.namasteProgress * 100)))%")
                                .font(.system(size: 12, weight: .bold, design: .rounded))
                                .foregroundStyle(Color(red: 1.0, green: 0.84, blue: 0.36))
                                .monospacedDigit()
                        }
                        .padding(.horizontal, 14)
                        .padding(.vertical, 8)
                        .background(.ultraThinMaterial, in: Capsule())
                        .overlay(Capsule().strokeBorder(Color(red: 1.0, green: 0.82, blue: 0.30).opacity(0.45), lineWidth: 1))
                        .padding(.bottom, vm.showOnboarding && vm.onboardingStep == 2 ? 78 : 14)
                        .transition(.scale(scale: 0.92).combined(with: .opacity))
                    }
                }

                // Center Apple Photo Booth 3-2-1 Countdown Overlay
                if vm.isRunning && vm.engineState == "CAPTURING" {
                    let secs = vm.countdown.isFinite ? max(0, Int(ceil(vm.countdown))) : 0
                    VStack(spacing: 12) {
                        ZStack {
                            Circle()
                                .fill(.ultraThinMaterial)
                                .frame(width: 96, height: 96)
                                .overlay(Circle().strokeBorder(Color.white.opacity(0.25), lineWidth: 1.5))
                            if secs > 0 {
                                Text("\(secs)")
                                    .font(.system(size: 46, weight: .bold, design: .rounded))
                                    .foregroundStyle(.white)
                                    .monospacedDigit()
                            } else {
                                ProgressView()
                                    .controlSize(.large)
                            }
                        }
                        Text(secs > 0
                             ? (vm.captureQuitsAfter ? "Step out of frame — turning off after capture" : "Step out of frame")
                             : "Saving empty room…")
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(.white)
                            .padding(.horizontal, 14)
                            .padding(.vertical, 6)
                            .background(.ultraThinMaterial, in: Capsule())
                    }
                    .transition(.opacity)
                }
                // Frosted inline Settings overlay inside the 16:9 stage (fixed window height = zero Tahoe layout crash!)
                if showSettings {
                    ZStack {
                        Color.black.opacity(0.68)
                            .onTapGesture {
                                withAnimation(.easeOut(duration: 0.15)) { showSettings = false }
                            }
                        VStack(alignment: .leading, spacing: 10) {
                            HStack {
                                Text("Settings & Shortcuts")
                                    .font(.system(size: 13, weight: .semibold))
                                    .foregroundStyle(.white)
                                Spacer()
                                Button {
                                    withAnimation(.easeOut(duration: 0.15)) { showSettings = false }
                                } label: {
                                    Image(systemName: "xmark.circle.fill")
                                        .font(.system(size: 17))
                                        .foregroundStyle(.white.opacity(0.75))
                                }
                                .buttonStyle(.plain)
                            }
                            inlineSettingsDrawer
                        }
                        .padding(16)
                        .frame(width: 596)
                        .background(Color(red: 0.11, green: 0.115, blue: 0.135), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(Color.white.opacity(0.14), lineWidth: 1))
                    }
                    .transition(.opacity)
                }

                // Frosted inline Voice Studio overlay inside the 16:9 stage (fixed height = zero Tahoe layout crash)
                if showVoice {
                    voiceOverlay
                        .transition(.opacity)
                }

                // Contextual banner pinned inside top-bottom of the 16:9 stage (never resizes NSWindow!)
                if let banner = activeBanner, !showSettings, !showTargetOverlay, !showVoice, !vm.showOnboarding {
                    VStack {
                        Spacer()
                        HStack(spacing: 10) {
                            Image(systemName: banner.icon)
                                .font(.system(size: 12.5, weight: .semibold))
                                .foregroundStyle(banner.tint)
                            Text(banner.text)
                                .font(.system(size: 11.5))
                                .foregroundStyle(.white.opacity(0.92))
                                .lineLimit(2)
                            Spacer(minLength: 8)
                            if let actionTitle = banner.actionTitle, let action = banner.action {
                                Button(actionTitle, action: action)
                                    .buttonStyle(.bordered)
                                    .controlSize(.small)
                            } else if banner.dismissible {
                                Button {
                                    vm.onDismissNotice?()
                                } label: {
                                    Image(systemName: "xmark")
                                        .font(.system(size: 10, weight: .bold))
                                        .foregroundStyle(.secondary)
                                }
                                .buttonStyle(.plain)
                            }
                        }
                        .padding(.horizontal, 12)
                        .padding(.vertical, 8)
                        .background(Color(red: 0.10, green: 0.105, blue: 0.125).opacity(0.94), in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: 10, style: .continuous)
                                .strokeBorder(banner.tint.opacity(0.42), lineWidth: 0.9)
                        )
                        .padding(10)
                    }
                    .transition(.opacity)
                }

                // Optional inline Vanish Target Inspection Overlay (never collapses like nested popovers!)
                if showTargetOverlay {
                    ZStack {
                        Color.black.opacity(0.76)
                            .onTapGesture {
                                withAnimation(.easeOut(duration: 0.15)) { showTargetOverlay = false }
                            }
                        VStack(spacing: 12) {
                            HStack {
                                Text("What Teams Sees When You Vanish")
                                    .font(.system(size: 13, weight: .semibold))
                                    .foregroundStyle(.white)
                                Spacer()
                                Button {
                                    withAnimation(.easeOut(duration: 0.15)) { showTargetOverlay = false }
                                } label: {
                                    Image(systemName: "xmark.circle.fill")
                                        .font(.system(size: 17))
                                        .foregroundStyle(.white.opacity(0.75))
                                }
                                .buttonStyle(.plain)
                            }
                            if let thumb = vm.targetThumbnail {
                                Image(nsImage: thumb)
                                    .resizable()
                                    .aspectRatio(contentMode: .fill)
                                    .frame(width: 448, height: 252)
                                    .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                                    .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(Color.white.opacity(0.18), lineWidth: 0.75))
                            } else {
                                RoundedRectangle(cornerRadius: 10, style: .continuous)
                                    .fill(Color.white.opacity(0.06))
                                    .frame(width: 448, height: 252)
                                    .overlay(
                                        Text("No empty room captured yet")
                                            .font(.system(size: 13, weight: .medium))
                                            .foregroundStyle(.secondary)
                                    )
                            }
                            Text(vm.bgMode == "virtual"
                                 ? "Keep Teams Video Effects set to None so your vanish smoke stays crisp."
                                 : "If you appear in this image, click Re-capture and step out of frame for 3 seconds.")
                                .font(.system(size: 11.5))
                                .foregroundStyle(.white.opacity(0.72))
                        }
                        .padding(18)
                        .frame(width: 492)
                        .background(Color(red: 0.11, green: 0.115, blue: 0.135), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(Color.white.opacity(0.14), lineWidth: 1))
                    }
                    .transition(.opacity)
                }

                // First-Run 3-Step Guided Onboarding (fixed inside 672x378 stage -> zero macOS 26 Tahoe layout crash!)
                if vm.showOnboarding && !showSettings && !showTargetOverlay && !showVoice {
                    onboardingOverlay
                        .transition(.opacity)
                }
            }
            .frame(width: 672, height: 378)
            .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 14, style: .continuous)
                    .strokeBorder(Color.white.opacity(0.10), lineWidth: 1)
            )
            .animation(.easeOut(duration: 0.18), value: vm.namasteProgress > 0.04)
            .animation(.easeInOut(duration: 0.2), value: vm.engineState)

            // 2. Background & Live Vanish-Target Strip (ALWAYS shows exact image you'll vanish into!)
            HStack(spacing: 12) {
                // Clickable live Vanish-Target Thumbnail
                Button {
                    withAnimation(.easeOut(duration: 0.15)) {
                        showTargetOverlay.toggle()
                        if showTargetOverlay {
                            if showVoice { closeVoiceOverlay() }
                            showSettings = false
                        }
                    }
                } label: {
                    HStack(spacing: 9) {
                        ZStack {
                            RoundedRectangle(cornerRadius: 7, style: .continuous)
                                .fill(Color.white.opacity(0.06))
                                .frame(width: 72, height: 40)
                            if let thumb = vm.targetThumbnail {
                                Image(nsImage: thumb)
                                    .resizable()
                                    .aspectRatio(contentMode: .fill)
                                    .frame(width: 72, height: 40)
                                    .clipShape(RoundedRectangle(cornerRadius: 7, style: .continuous))
                            } else {
                                Image(systemName: "photo.badge.plus")
                                    .font(.system(size: 15))
                                    .foregroundStyle(.secondary)
                            }
                        }
                        .overlay(
                            RoundedRectangle(cornerRadius: 7, style: .continuous)
                                .strokeBorder(Color.white.opacity(0.18), lineWidth: 0.75)
                        )

                        VStack(alignment: .leading, spacing: 2) {
                            Text("VANISH TARGET")
                                .font(.system(size: 9.5, weight: .bold))
                                .foregroundStyle(.secondary)
                                .tracking(0.5)
                            Text(vanishTargetTitle)
                                .font(.system(size: 12, weight: .semibold))
                                .foregroundStyle(.white)
                                .lineLimit(1)
                        }
                        .frame(minWidth: 108, alignment: .leading)
                    }
                }
                .buttonStyle(.plain)
                .help("Click to inspect the exact background people see when you vanish")

                Spacer(minLength: 4)

                // Sleek Pure-SwiftUI 3-Mode Pill Switcher (consistent dark vibrancy)
                HStack(spacing: 2) {
                    modePill("Virtual BG", id: "virtual")
                    modePill("Blur", id: "blur")
                    modePill("Real Room", id: "real")
                }
                .padding(3)
                .background(Color.black.opacity(0.32), in: RoundedRectangle(cornerRadius: 8, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 8, style: .continuous)
                        .strokeBorder(Color.white.opacity(0.08), lineWidth: 0.75)
                )

                // Mode-specific quick action
                if vm.bgMode == "virtual" {
                    Button {
                        vm.onChooseVirtualImage?()
                    } label: {
                        Label("Choose…", systemImage: "photo.on.rectangle")
                            .font(.system(size: 11.5, weight: .medium))
                            .padding(.horizontal, 10)
                            .padding(.vertical, 6)
                            .background(Color.white.opacity(0.10), in: RoundedRectangle(cornerRadius: 7, style: .continuous))
                    }
                    .buttonStyle(.plain)
                    .foregroundStyle(.white)
                    .help("Pick your Teams / company virtual background image")
                } else {
                    Button {
                        vm.onCapture?()
                    } label: {
                        Label(vm.hasRoomBackground ? "Re-capture" : "Capture 3s", systemImage: "camera.viewfinder")
                            .font(.system(size: 11.5, weight: .medium))
                            .padding(.horizontal, 10)
                            .padding(.vertical, 6)
                            .background(Color.white.opacity(0.10), in: RoundedRectangle(cornerRadius: 7, style: .continuous))
                    }
                    .buttonStyle(.plain)
                    .foregroundStyle(.white)
                    .disabled(vm.isStopping)
                }
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 8)
            .background(Color.white.opacity(0.045), in: RoundedRectangle(cornerRadius: 11, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 11, style: .continuous)
                    .strokeBorder(Color.white.opacity(0.08), lineWidth: 0.75)
            )

            // 4. Clean Native Action Dock
            HStack(spacing: 8) {
                Button {
                    vm.onTogglePower?()
                } label: {
                    Label(vm.isRunning ? "Turn Off" : "Turn On", systemImage: "power")
                        .font(.system(size: 12, weight: .semibold))
                        .frame(minWidth: 82)
                }
                .buttonStyle(.bordered)
                .tint(vm.isRunning ? .red : .accentColor)
                .controlSize(.large)
                .disabled(vm.isStopping)

                Spacer(minLength: 4)

                if needsRoomCapture {
                    Button {
                        vm.onCaptureAndOff?()
                    } label: {
                        Label("Capture & Off", systemImage: "moon.zzz")
                            .font(.system(size: 12, weight: .medium))
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.large)
                    .disabled(!vm.isRunning || vm.engineState == "CAPTURING")
                    .help("Capture empty room for your next call, then shut down camera")
                } else {
                    HStack(spacing: 5) {
                        presetChip("Mountains", preset: "mountains")
                        presetChip("Office", preset: "office")
                        presetChip("Studio", preset: "studio")
                    }
                }

                // Direct 1-click inline Effect Style Pills (ZERO nested popover — never collapses!)
                HStack(spacing: 2) {
                    effectInlinePill("Poof", icon: "cloud.fill", id: "poof")
                    effectInlinePill("Mist", icon: "aqi.medium", id: "mist")
                    effectInlinePill("Vortex", icon: "tornado", id: "vortex")
                }
                .padding(3)
                .background(Color.black.opacity(0.32), in: RoundedRectangle(cornerRadius: 8, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 8, style: .continuous)
                        .strokeBorder(Color.white.opacity(0.08), lineWidth: 0.75)
                )
                .fixedSize()
                .help("Switch vanish animation: Smoke Poof, Soft Mist, or Dust Devil")

                Button {
                    vm.onToggleVanish?()
                } label: {
                    Label(
                        vm.engineState == "VANISHED" ? "Re-appear" : "Vanish",
                        systemImage: vm.engineState == "VANISHED" ? "sparkles" : effectIconName
                    )
                    .font(.system(size: 12, weight: .semibold))
                    .frame(minWidth: 86)
                }
                .buttonStyle(.borderedProminent)
                .tint(vm.engineState == "VANISHED"
                      ? Color(red: 0.45, green: 0.36, blue: 0.94)
                      : Color(red: 0.22, green: 0.52, blue: 0.98))
                .controlSize(.large)
                .disabled(!canToggleVanish)
                .help("Trigger \(effectDisplayName) vanish manually (⌃⌥D)")
            }
        }
        .padding(.horizontal, 16)
        .padding(.top, 34)
        .padding(.bottom, 16)
        .frame(width: 704, height: 556, alignment: .top)
        .background(Color(red: 0.085, green: 0.088, blue: 0.10))
    }

    private struct BannerInfo {
        let icon: String
        let text: String
        let tint: Color
        let actionTitle: String?
        let action: (() -> Void)?
        let dismissible: Bool
    }

    private var activeBanner: BannerInfo? {
        // Prioritize actionable setup blockers over transient informational notices
        if vm.isRunning && vm.engineState != "STARTING" && !vm.vcamReady {
            if vm.obsInstalled {
                if #available(macOS 15.0, *) {
                    return BannerInfo(
                        icon: "exclamationmark.triangle.fill",
                        text: "Preview only — to use in Teams, click Open Settings → Camera Extensions (ⓘ) → enable OBS Virtual Camera, then reopen Teams.",
                        tint: .orange,
                        actionTitle: "Open Settings",
                        action: { vm.onOpenCameraExtensions?() },
                        dismissible: false
                    )
                } else {
                    return BannerInfo(
                        icon: "exclamationmark.triangle.fill",
                        text: "Preview only — to use in Teams, click Open Settings → Privacy & Security → allow OBS Virtual Camera, then reopen Teams.",
                        tint: .orange,
                        actionTitle: "Open Settings",
                        action: { vm.onOpenCameraExtensions?() },
                        dismissible: false
                    )
                }
            }
            return BannerInfo(
                icon: "exclamationmark.triangle.fill",
                text: "Install OBS Studio (brew install --cask obs), open it once, then enable Camera Extensions in System Settings.",
                tint: .orange,
                actionTitle: "Open OBS",
                action: { vm.onOpenOBS?() },
                dismissible: false
            )
        }
        if let vwarn = vm.voiceWarning, !vwarn.isEmpty {
            return BannerInfo(
                icon: "exclamationmark.triangle.fill",
                text: vwarn,
                tint: .orange,
                actionTitle: "Voice Studio",
                action: { withAnimation(.easeOut(duration: 0.15)) { showVoice = true } },
                dismissible: false
            )
        }
        if vm.isRunning && vm.engineState == "LIVE" && !vm.hasBackground {
            return BannerInfo(
                icon: "sparkles",
                text: "Capture your empty room once (or switch to Virtual BG — no room capture needed).",
                tint: Color(red: 0.30, green: 0.65, blue: 1.0),
                actionTitle: "Capture (3s)",
                action: { vm.onCapture?() },
                dismissible: false
            )
        }
        if let notice = vm.noticeText, !notice.isEmpty {
            return BannerInfo(
                icon: "info.circle.fill",
                text: notice,
                tint: .cyan,
                actionTitle: nil,
                action: nil,
                dismissible: true
            )
        }
        return nil
    }

    private func effectInlinePill(_ title: String, icon: String, id: String) -> some View {
        let selected = vm.effectStyle == id
        return Button {
            vm.onSelectEffectStyle?(id)
        } label: {
            HStack(spacing: 3.5) {
                Image(systemName: icon)
                    .font(.system(size: 10, weight: .semibold))
                Text(title)
                    .font(.system(size: 11, weight: selected ? .semibold : .medium))
                    .lineLimit(1)
            }
            .foregroundStyle(selected ? .white : .white.opacity(0.62))
            .padding(.horizontal, 7.5)
            .padding(.vertical, 5)
            .background(
                selected ? Color.white.opacity(0.17) : Color.clear,
                in: RoundedRectangle(cornerRadius: 6, style: .continuous)
            )
            .fixedSize()
        }
        .buttonStyle(.plain)
    }

    private var inlineSettingsDrawer: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 10) {
                Text("Vanish Gesture")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(.white)
                HStack(spacing: 2) {
                    gesturePill("🙏 Namaste", id: "namaste")
                    gesturePill("✌️ Peace", id: "peace")
                    gesturePill("👋 Wave", id: "wave")
                }
                .padding(2)
                .background(Color.black.opacity(0.32), in: RoundedRectangle(cornerRadius: 7, style: .continuous))
                Spacer()
                HStack(spacing: 6) {
                    Text("Enabled")
                        .font(.system(size: 11.5))
                        .foregroundStyle(.secondary)
                    AppleSwitch(isOn: vm.gestureEnabled) { vm.onToggleGesture?($0) }
                }
            }

            HStack(spacing: 18) {
                HStack(spacing: 8) {
                    Text("Re-appear gesture")
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(vm.gestureEnabled ? .white : .secondary)
                    AppleSwitch(isOn: vm.reappearGestureEnabled, disabled: !vm.gestureEnabled) {
                        vm.onToggleReappearGesture?($0)
                    }
                }
                HStack(spacing: 8) {
                    Text("Leave call after vanish")
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(.white)
                    AppleSwitch(isOn: vm.leaveCallAfterVanish) { vm.onToggleLeaveCall?($0) }
                    if vm.leaveCallAfterVanish && !vm.accessibilityTrusted {
                        Button("Grant Access") { vm.onOpenAccessibilitySettings?() }
                            .buttonStyle(.plain)
                            .font(.system(size: 11, weight: .semibold))
                            .foregroundStyle(Color(red: 0.42, green: 0.72, blue: 1.0))
                            .fixedSize()
                    }
                }
                Spacer()
            }

            if vm.cameras.count > 1 {
                HStack(spacing: 6) {
                    Text("Camera:")
                        .font(.system(size: 11.5))
                        .foregroundStyle(.secondary)
                    ForEach(vm.cameras) { cam in
                        let sel = cam.index == vm.selectedCameraIndex
                        Button {
                            vm.onSelectCamera?(cam.index)
                        } label: {
                            Text(cam.name)
                                .font(.system(size: 11, weight: sel ? .semibold : .regular))
                                .lineLimit(1)
                                .padding(.horizontal, 8)
                                .padding(.vertical, 4)
                                .background(sel ? Color.white.opacity(0.18) : Color.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 6))
                                .foregroundStyle(.white)
                        }
                        .buttonStyle(.plain)
                    }
                    Spacer()
                }
            }

            Divider().overlay(Color.white.opacity(0.08))

            HStack(spacing: 12) {
                Text("⌃⌥V Panel · ⌃⌥O Power · ⌃⌥B Room · ⌃⌥D Vanish")
                    .font(.system(size: 10.5))
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .fixedSize()
                Spacer(minLength: 6)
                Button("Setup Guide") {
                    withAnimation(.easeOut(duration: 0.15)) {
                        showSettings = false
                        vm.onReplayOnboarding?()
                    }
                }
                .buttonStyle(.plain)
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(Color(red: 0.42, green: 0.72, blue: 1.0))
                .fixedSize()
                Button("Camera Settings") { vm.onOpenCameraExtensions?() }
                    .buttonStyle(.plain)
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(Color(red: 0.42, green: 0.72, blue: 1.0))
                    .fixedSize()
                Button("Logs") { vm.onOpenLogs?() }
                    .buttonStyle(.plain)
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(Color(red: 0.42, green: 0.72, blue: 1.0))
                    .fixedSize()
            }
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        .background(Color.white.opacity(0.045), in: RoundedRectangle(cornerRadius: 11, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 11, style: .continuous)
                .strokeBorder(Color.white.opacity(0.09), lineWidth: 0.75)
        )
    }

    private func gesturePill(_ title: String, id: String) -> some View {
        let selected = vm.gestureMode == id
        return Button {
            vm.onSelectGestureMode?(id)
        } label: {
            Text(title)
                .font(.system(size: 11, weight: selected ? .semibold : .medium))
                .foregroundStyle(selected ? .white : .white.opacity(0.65))
                .padding(.horizontal, 8)
                .padding(.vertical, 4)
                .background(
                    selected ? Color(red: 0.22, green: 0.54, blue: 0.98).opacity(0.85) : Color.clear,
                    in: RoundedRectangle(cornerRadius: 5.5, style: .continuous)
                )
        }
        .buttonStyle(.plain)
    }

    @ViewBuilder
    private var onboardingOverlay: some View {
        if vm.onboardingStep == 2 {
            // Step 3: Bottom-pinned compact bar so live 16:9 video stays unobstructed!
            VStack(spacing: 6) {
                Spacer()
                if let msg = vm.noticeText, !msg.isEmpty {
                    HStack(spacing: 6) {
                        Image(systemName: "info.circle.fill")
                            .font(.system(size: 11))
                            .foregroundStyle(Color(red: 0.45, green: 0.75, blue: 1.0))
                        Text(msg)
                            .font(.system(size: 10.5))
                            .foregroundStyle(.white.opacity(0.92))
                            .lineLimit(2)
                        Spacer(minLength: 4)
                        Button { vm.onDismissNotice?() } label: {
                            Image(systemName: "xmark")
                                .font(.system(size: 9, weight: .bold))
                                .foregroundStyle(.white.opacity(0.55))
                        }
                        .buttonStyle(.plain)
                    }
                    .padding(.horizontal, 11)
                    .padding(.vertical, 6)
                    .background(Color(red: 0.10, green: 0.11, blue: 0.14).opacity(0.95), in: RoundedRectangle(cornerRadius: 9, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: 9, style: .continuous).strokeBorder(Color.blue.opacity(0.40), lineWidth: 0.8))
                    .padding(.horizontal, 12)
                }
                HStack(spacing: 10) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Step 3 of 3 · Try It Live")
                            .font(.system(size: 10.5, weight: .bold))
                            .foregroundStyle(Color(red: 0.45, green: 0.76, blue: 1.0))
                        Text(vm.isRunning
                             ? (vm.gestureMode == "peace"
                                ? "Flash ✌️ Peace sign in front of camera — or click Test Vanish."
                                : (vm.gestureMode == "wave"
                                   ? "Wave 👋 side-to-side at camera — or click Test Vanish."
                                   : "Hold 🙏 Namaste in front of camera — or click Test Vanish."))
                             : "Turn On your camera to test your vanish live.")
                            .font(.system(size: 11.5, weight: .medium))
                            .foregroundStyle(.white.opacity(0.92))
                            .lineLimit(1)
                    }
                    Spacer(minLength: 6)
                    if !vm.isRunning {
                        Button("Turn On") { vm.onTogglePower?() }
                            .buttonStyle(.borderedProminent)
                            .controlSize(.small)
                    } else {
                        Button(vm.engineState == "VANISHED" ? "Re-appear" : "Test Vanish") {
                            vm.onToggleVanish?()
                        }
                        .buttonStyle(.bordered)
                        .controlSize(.small)
                        .disabled(!canToggleVanish)
                    }
                    Button("Done") { vm.onCompleteOnboarding?() }
                        .buttonStyle(.borderedProminent)
                        .tint(Color(red: 0.22, green: 0.56, blue: 0.98))
                        .controlSize(.small)
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 10)
                .background(Color(red: 0.10, green: 0.11, blue: 0.135).opacity(0.95), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(Color.white.opacity(0.16), lineWidth: 1))
                .padding(12)
            }
        } else {
            ZStack {
                Color.black.opacity(0.74)
                VStack(alignment: .leading, spacing: 14) {
                    HStack {
                        HStack(spacing: 6) {
                            Text("Welcome to VanishCam")
                                .font(.system(size: 14.5, weight: .bold))
                                .foregroundStyle(.white)
                            Text("Step \(vm.onboardingStep + 1) of 3")
                                .font(.system(size: 11, weight: .semibold))
                                .foregroundStyle(Color(red: 0.50, green: 0.78, blue: 1.0))
                                .padding(.horizontal, 7)
                                .padding(.vertical, 2)
                                .background(Color.blue.opacity(0.18), in: Capsule())
                        }
                        Spacer()
                        Button("Skip") { vm.onCompleteOnboarding?() }
                            .buttonStyle(.plain)
                            .font(.system(size: 11.5, weight: .medium))
                            .foregroundStyle(.white.opacity(0.60))
                    }

                    if vm.onboardingStep == 0 {
                        // Step 1: Camera, Virtual Camera & Optional Virtual Mic check
                        VStack(spacing: 7) {
                            HStack(spacing: 10) {
                                Image(systemName: vm.isRunning ? "checkmark.circle.fill" : "video.fill")
                                    .font(.system(size: 15))
                                    .foregroundStyle(vm.isRunning ? Color(red: 0.24, green: 0.85, blue: 0.50) : Color(red: 0.35, green: 0.68, blue: 1.0))
                                VStack(alignment: .leading, spacing: 1.5) {
                                    Text("1. Camera Access")
                                        .font(.system(size: 12, weight: .semibold))
                                        .foregroundStyle(.white)
                                    Text(vm.isRunning ? "Camera is live and running 100% locally." : "Runs 100% locally. Microphone stays off until you enable Voice.")
                                        .font(.system(size: 10.5))
                                        .foregroundStyle(.white.opacity(0.68))
                                }
                                Spacer()
                                if !vm.isRunning {
                                    Button("Turn On") { vm.onTogglePower?() }
                                        .buttonStyle(.borderedProminent)
                                        .controlSize(.small)
                                }
                            }
                            .padding(.horizontal, 11)
                            .padding(.vertical, 8.5)
                            .background(Color.white.opacity(0.055), in: RoundedRectangle(cornerRadius: 9, style: .continuous))

                            HStack(spacing: 10) {
                                Image(systemName: vm.vcamReady ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                                    .font(.system(size: 15))
                                    .foregroundStyle(vm.vcamReady ? Color(red: 0.24, green: 0.85, blue: 0.50) : .orange)
                                VStack(alignment: .leading, spacing: 1.5) {
                                    Text("2. Virtual Camera (Teams / Zoom / Meet)")
                                        .font(.system(size: 12, weight: .semibold))
                                        .foregroundStyle(.white)
                                    Text(vm.vcamReady
                                         ? "Connected to \(vm.vcamDevice ?? "OBS Virtual Camera"). Select it in Teams/Zoom."
                                         : "Enable OBS Virtual Camera in Camera Extensions, then reopen Teams.")
                                        .font(.system(size: 10.5))
                                        .foregroundStyle(.white.opacity(0.68))
                                }
                                Spacer()
                                if !vm.vcamReady {
                                    Button("Open Settings") { vm.onOpenCameraExtensions?() }
                                        .buttonStyle(.bordered)
                                        .controlSize(.small)
                                }
                            }
                            .padding(.horizontal, 11)
                            .padding(.vertical, 8.5)
                            .background(Color.white.opacity(0.055), in: RoundedRectangle(cornerRadius: 9, style: .continuous))

                            HStack(spacing: 10) {
                                Image(systemName: vm.voiceHasVirtualMic ? "checkmark.circle.fill" : "waveform.circle.fill")
                                    .font(.system(size: 15))
                                    .foregroundStyle(vm.voiceHasVirtualMic ? Color(red: 0.24, green: 0.85, blue: 0.50) : Color(red: 0.65, green: 0.52, blue: 1.0))
                                VStack(alignment: .leading, spacing: 1.5) {
                                    Text("3. Virtual Mic (Optional · Voice Studio)")
                                        .font(.system(size: 12, weight: .semibold))
                                        .foregroundStyle(.white)
                                    Text(vm.voiceHasVirtualMic
                                         ? "BlackHole 2ch detected. Pick it as your Microphone in Teams/Zoom."
                                         : "Install BlackHole 2ch once for live studio voices & 10s AI voice cloning.")
                                        .font(.system(size: 10.5))
                                        .foregroundStyle(.white.opacity(0.68))
                                }
                                Spacer()
                                if !vm.voiceHasVirtualMic {
                                    Button("Install") { vm.onInstallBlackHole?() }
                                        .buttonStyle(.bordered)
                                        .controlSize(.small)
                                }
                            }
                            .padding(.horizontal, 11)
                            .padding(.vertical, 8.5)
                            .background(Color.white.opacity(0.055), in: RoundedRectangle(cornerRadius: 9, style: .continuous))
                        }

                        HStack {
                            Spacer()
                            Button("Next: Pick Style →") { vm.onboardingStep = 1 }
                                .buttonStyle(.borderedProminent)
                                .tint(Color(red: 0.22, green: 0.56, blue: 0.98))
                                .controlSize(.regular)
                        }
                    } else {
                        // Step 2: Pick Background, Gesture & Effect
                        VStack(alignment: .leading, spacing: 10) {
                            HStack {
                                Text("Vanish Gesture")
                                    .font(.system(size: 12, weight: .semibold))
                                    .foregroundStyle(.white)
                                Spacer()
                                HStack(spacing: 3) {
                                    gesturePill("🙏 Namaste", id: "namaste")
                                    gesturePill("✌️ Peace Sign", id: "peace")
                                    gesturePill("👋 Wave", id: "wave")
                                }
                                .padding(3)
                                .background(Color.black.opacity(0.35), in: RoundedRectangle(cornerRadius: 8, style: .continuous))
                            }

                            HStack {
                                Text("Background")
                                    .font(.system(size: 12, weight: .semibold))
                                    .foregroundStyle(.white)
                                Spacer()
                                HStack(spacing: 5) {
                                    presetChip("Mountains", preset: "mountains")
                                    presetChip("Office", preset: "office")
                                    presetChip("Studio", preset: "studio")
                                    Button {
                                        vm.onChooseVirtualImage?()
                                    } label: {
                                        Text("Custom…")
                                            .font(.system(size: 11, weight: .medium))
                                            .foregroundStyle(.white.opacity(0.90))
                                            .padding(.horizontal, 9)
                                            .padding(.vertical, 5)
                                            .background(Color.white.opacity(0.10), in: RoundedRectangle(cornerRadius: 7, style: .continuous))
                                            .overlay(
                                                RoundedRectangle(cornerRadius: 7, style: .continuous)
                                                    .strokeBorder(Color.white.opacity(0.16), lineWidth: 0.75)
                                            )
                                            .fixedSize()
                                    }
                                    .buttonStyle(.plain)
                                }
                            }

                            HStack {
                                Text("Vanish Effect")
                                    .font(.system(size: 12, weight: .semibold))
                                    .foregroundStyle(.white)
                                Spacer()
                                HStack(spacing: 2) {
                                    effectInlinePill("Smoke Poof", icon: "cloud.fill", id: "poof")
                                    effectInlinePill("Soft Mist", icon: "aqi.medium", id: "mist")
                                    effectInlinePill("Dust Devil", icon: "tornado", id: "vortex")
                                }
                                .padding(3)
                                .background(Color.black.opacity(0.35), in: RoundedRectangle(cornerRadius: 8, style: .continuous))
                            }
                        }
                        .padding(12)
                        .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 10, style: .continuous))

                        HStack {
                            Button("← Back") { vm.onboardingStep = 0 }
                                .buttonStyle(.bordered)
                            Spacer()
                            Button("Next: Try It Live →") {
                                vm.onboardingStep = 2
                                if !vm.isRunning { vm.onTogglePower?() }
                            }
                            .buttonStyle(.borderedProminent)
                            .tint(Color(red: 0.22, green: 0.56, blue: 0.98))
                        }
                    }
                    if let msg = vm.noticeText, !msg.isEmpty {
                        HStack(spacing: 6) {
                            Image(systemName: "info.circle.fill")
                                .font(.system(size: 11))
                                .foregroundStyle(Color(red: 0.45, green: 0.75, blue: 1.0))
                            Text(msg)
                                .font(.system(size: 10.5))
                                .foregroundStyle(.white.opacity(0.90))
                                .lineLimit(2)
                            Spacer(minLength: 4)
                            Button { vm.onDismissNotice?() } label: {
                                Image(systemName: "xmark")
                                    .font(.system(size: 9, weight: .bold))
                                    .foregroundStyle(.white.opacity(0.55))
                            }
                            .buttonStyle(.plain)
                        }
                        .padding(.horizontal, 9)
                        .padding(.vertical, 6)
                        .background(Color.blue.opacity(0.14), in: RoundedRectangle(cornerRadius: 7, style: .continuous))
                        .overlay(RoundedRectangle(cornerRadius: 7, style: .continuous).strokeBorder(Color.blue.opacity(0.32), lineWidth: 0.75))
                    }
                }
                .padding(18)
                .frame(width: 556)
                .background(Color(red: 0.105, green: 0.11, blue: 0.135), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(Color.white.opacity(0.15), lineWidth: 1))
            }
        }
    }

    private var voiceOverlay: some View {
        let cols = [GridItem(.adaptive(minimum: 122), spacing: 6)]
        return ZStack {
            Color.black.opacity(0.72)
                .onTapGesture { withAnimation(.easeOut(duration: 0.15)) { closeVoiceOverlay() } }
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 8) {
                    Image(systemName: "waveform.circle.fill")
                        .font(.system(size: 16))
                        .foregroundStyle(Color(red: 0.35, green: 0.68, blue: 1.0))
                    Text("Voice Studio")
                        .font(.system(size: 13.5, weight: .semibold))
                        .foregroundStyle(.white)
                    if vm.voiceStarting {
                        HStack(spacing: 5) {
                            ProgressView().controlSize(.mini)
                            Text("Starting…")
                                .font(.system(size: 10.5, weight: .semibold))
                                .foregroundStyle(.white.opacity(0.85))
                        }
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3)
                        .background(Color.blue.opacity(0.24), in: Capsule())
                    } else if vm.voiceAiLoading {
                        HStack(spacing: 5) {
                            ProgressView().controlSize(.mini)
                            Text("Warming AI Voice…")
                                .font(.system(size: 10.5, weight: .semibold))
                                .foregroundStyle(.white.opacity(0.85))
                        }
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3)
                        .background(Color.purple.opacity(0.24), in: Capsule())
                    } else if vm.voiceReady || vm.voiceMonitor {
                        HStack(spacing: 6) {
                            Text(vm.voiceReady ? "Live · \(vm.voiceOutputDevice ?? "BlackHole 2ch")" : "Hearing Live")
                                .font(.system(size: 10.5, weight: .semibold))
                                .foregroundStyle(Color(red: 0.35, green: 0.92, blue: 0.58))
                            // Live 6-bar VU meter showing active mic -> DSP signal
                            let vu = max(vm.voiceOutLevel, vm.voiceInLevel)
                            HStack(spacing: 2) {
                                ForEach(0..<6, id: \.self) { idx in
                                    let thresh = Double(idx + 1) / 6.5
                                    let lit = vu >= thresh * 0.85
                                    RoundedRectangle(cornerRadius: 1)
                                        .fill(lit ? (idx >= 5 ? Color.orange : Color(red: 0.30, green: 0.92, blue: 0.55)) : Color.white.opacity(0.18))
                                        .frame(width: 2.5, height: CGFloat(5 + idx * 1))
                                }
                            }
                            .frame(height: 11, alignment: .bottom)
                        }
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3)
                        .background(Color.green.opacity(0.16), in: Capsule())
                    } else if !vm.voiceHasVirtualMic {
                        Button {
                            vm.onInstallBlackHole?()
                        } label: {
                            HStack(spacing: 4) {
                                Image(systemName: "arrow.down.circle.fill")
                                    .font(.system(size: 10))
                                Text("Install BlackHole 2ch")
                                    .font(.system(size: 10.5, weight: .semibold))
                            }
                            .foregroundStyle(Color(red: 1.0, green: 0.78, blue: 0.36))
                            .padding(.horizontal, 8)
                            .padding(.vertical, 3.5)
                            .background(Color.orange.opacity(0.18), in: Capsule())
                            .overlay(Capsule().strokeBorder(Color.orange.opacity(0.45), lineWidth: 0.75))
                        }
                        .buttonStyle(.plain)
                    } else {
                        Text("Off · Pick BlackHole 2ch in Teams/Zoom")
                            .font(.system(size: 10.5))
                            .foregroundStyle(.white.opacity(0.58))
                    }
                    Spacer()
                    AppleSwitch(isOn: vm.voiceEnabled, disabled: vm.voiceStarting) { vm.onToggleVoice?($0) }
                    Button {
                        withAnimation(.easeOut(duration: 0.15)) { closeVoiceOverlay() }
                    } label: {
                        Image(systemName: "xmark.circle.fill")
                            .font(.system(size: 17))
                            .foregroundStyle(.white.opacity(0.75))
                    }
                    .buttonStyle(.plain)
                }

                // Instant Studio Character Voices (<25ms, 0% GPU)
                VStack(alignment: .leading, spacing: 6) {
                    Text("Instant Studio Voices (<25ms · zero GPU)")
                        .font(.system(size: 10.5, weight: .semibold))
                        .foregroundStyle(.white.opacity(0.58))
                    LazyVGrid(columns: cols, spacing: 6) {
                        ForEach(Self.studioVoicePresets, id: \.id) { item in
                            let selected = vm.voicePreset == item.id
                            Button {
                                vm.onSelectVoicePreset?(item.id)
                            } label: {
                                Text(item.title)
                                    .font(.system(size: 11.5, weight: selected ? .semibold : .medium))
                                    .foregroundStyle(selected ? .white : .white.opacity(0.82))
                                    .frame(maxWidth: .infinity)
                                    .padding(.vertical, 6)
                                    .background(
                                        selected ? Color(red: 0.22, green: 0.56, blue: 1.0) : Color.white.opacity(0.07),
                                        in: RoundedRectangle(cornerRadius: 7, style: .continuous)
                                    )
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }

                // Built-In CC0 Neural AI Voices + Local 10-second Voice Cloning
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 6) {
                        Text("Neural AI Voices (Built-In + 10s Local Clone)")
                            .font(.system(size: 10.5, weight: .semibold))
                            .foregroundStyle(.white.opacity(0.58))
                        Spacer()
                        Button {
                            vm.onImportCustomVoice?()
                        } label: {
                            Label("Drop 10s Clip…", systemImage: "plus")
                                .font(.system(size: 11, weight: .semibold))
                        }
                        .buttonStyle(.bordered)
                        .controlSize(.mini)
                        Button {
                            vm.onRecordCustomVoice?()
                        } label: {
                            Label(vm.voiceRecording ? "Recording…" : "Record 8s", systemImage: "mic.fill")
                                .font(.system(size: 11, weight: .semibold))
                        }
                        .buttonStyle(.bordered)
                        .controlSize(.mini)
                        .disabled(vm.voiceRecording || vm.voiceTesting)
                    }

                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 6) {
                            ForEach(Self.builtinAiVoices, id: \.slug) { ai in
                                let key = "ai:\(ai.slug)"
                                let selected = vm.voicePreset == key
                                Button {
                                    vm.onSelectVoicePreset?(key)
                                } label: {
                                    HStack(spacing: 4) {
                                        Image(systemName: "sparkles")
                                            .font(.system(size: 9.5, weight: .semibold))
                                            .foregroundStyle(selected ? .white : Color(red: 0.72, green: 0.58, blue: 1.0))
                                        Text(ai.title)
                                            .font(.system(size: 11, weight: selected ? .semibold : .medium))
                                            .foregroundStyle(.white)
                                    }
                                    .padding(.horizontal, 9)
                                    .padding(.vertical, 5)
                                    .background(
                                        selected ? Color(red: 0.56, green: 0.36, blue: 0.98) : Color.purple.opacity(0.14),
                                        in: Capsule()
                                    )
                                    .overlay(
                                        Capsule().strokeBorder(
                                            selected ? Color.clear : Color.purple.opacity(0.32),
                                            lineWidth: 0.75
                                        )
                                    )
                                }
                                .buttonStyle(.plain)
                            }
                            ForEach(vm.voiceCustomClips) { clip in
                                let key = "custom:\(clip.slug)"
                                let selected = vm.voicePreset == key
                                HStack(spacing: 4) {
                                    Button {
                                        vm.onSelectVoicePreset?(key)
                                    } label: {
                                        Text(clip.label)
                                            .font(.system(size: 11, weight: selected ? .semibold : .medium))
                                            .foregroundStyle(.white)
                                    }
                                    .buttonStyle(.plain)
                                    Button {
                                        vm.onDeleteCustomVoice?(clip.slug)
                                    } label: {
                                        Image(systemName: "xmark")
                                            .font(.system(size: 8.5, weight: .bold))
                                            .foregroundStyle(.white.opacity(0.62))
                                    }
                                    .buttonStyle(.plain)
                                }
                                .padding(.horizontal, 9)
                                .padding(.vertical, 5)
                                .background(
                                    selected ? Color(red: 0.56, green: 0.36, blue: 0.98) : Color.white.opacity(0.08),
                                    in: Capsule()
                                )
                            }
                        }
                    }

                    if (vm.voicePreset.hasPrefix("ai:") || vm.voicePreset.hasPrefix("custom:")) && !vm.voiceAiAvailable {
                        HStack(spacing: 8) {
                            Image(systemName: "sparkles")
                                .font(.system(size: 11))
                                .foregroundStyle(.orange)
                            Text("Enable true 10s neural cloning once:")
                                .font(.system(size: 10.5))
                                .foregroundStyle(.white.opacity(0.75))
                            Button("Install AI Clone in Terminal") {
                                vm.onInstallVoiceAI?()
                            }
                            .buttonStyle(.bordered)
                            .controlSize(.mini)
                        }
                    }
                }
                .padding(10)
                .background(Color.white.opacity(0.045), in: RoundedRectangle(cornerRadius: 9, style: .continuous))

                // Bottom Utility Row: Hear Myself (live!), Test 4s, Poof SFX, Mic & Output pickers
                HStack(spacing: 6) {
                    Button {
                        vm.onToggleVoiceMonitor?(!vm.voiceMonitor)
                    } label: {
                        Label(vm.voiceMonitor ? "Hearing Live" : "Hear Myself", systemImage: "headphones")
                            .font(.system(size: 11, weight: .semibold))
                            .lineLimit(1)
                            .foregroundStyle(.white)
                            .padding(.horizontal, 9)
                            .padding(.vertical, 5)
                            .background(
                                vm.voiceMonitor ? Color(red: 0.16, green: 0.72, blue: 0.42) : Color(red: 0.22, green: 0.56, blue: 1.0),
                                in: Capsule()
                            )
                            .fixedSize()
                    }
                    .buttonStyle(.plain)
                    .disabled(vm.voiceTesting || vm.voiceRecording)
                    .help("Listen to your converted voice live in real time (best with AirPods / headphones)")

                    Button {
                        vm.onTestVoice?()
                    } label: {
                        Label(vm.voiceTesting ? "Testing…" : "Test 4s", systemImage: "play.fill")
                            .font(.system(size: 11, weight: .medium))
                            .lineLimit(1)
                            .foregroundStyle(.white.opacity(0.86))
                            .padding(.horizontal, 8)
                            .padding(.vertical, 5)
                            .background(Color.white.opacity(0.10), in: Capsule())
                            .fixedSize()
                    }
                    .buttonStyle(.plain)
                    .disabled(vm.voiceTesting || vm.voiceRecording)

                    Button {
                        vm.onToggleVoicePoofSfx?(!vm.voicePoofSfx)
                    } label: {
                        Label("Poof SFX", systemImage: vm.voicePoofSfx ? "speaker.wave.2.fill" : "speaker.slash")
                            .font(.system(size: 11, weight: .medium))
                            .lineLimit(1)
                            .foregroundStyle(vm.voicePoofSfx ? .white : .white.opacity(0.55))
                            .padding(.horizontal, 8)
                            .padding(.vertical, 5)
                            .background(vm.voicePoofSfx ? Color.white.opacity(0.14) : Color.white.opacity(0.05), in: Capsule())
                            .fixedSize()
                    }
                    .buttonStyle(.plain)

                    Spacer(minLength: 4)

                    if !vm.voiceInputs.isEmpty {
                        Menu {
                            Button("Auto (Smart · Best for Calls)") { vm.onSelectVoiceInput?("") }
                            Divider()
                            ForEach(vm.voiceInputs, id: \.self) { name in
                                Button(name) { vm.onSelectVoiceInput?(name) }
                            }
                        } label: {
                            Label(vm.voiceInputDevice ?? "Auto Mic", systemImage: "mic")
                                .font(.system(size: 10.5))
                                .lineLimit(1)
                                .truncationMode(.tail)
                        }
                        .menuStyle(.borderlessButton)
                        .frame(maxWidth: 112, alignment: .trailing)
                    }
                    if !vm.voiceOutputs.isEmpty {
                        Menu {
                            ForEach(vm.voiceOutputs, id: \.self) { name in
                                Button(name) { vm.onSelectVoiceOutput?(name) }
                            }
                        } label: {
                            Label(vm.voiceOutputDevice ?? vm.voiceOutputs[0], systemImage: "cable.connector")
                                .font(.system(size: 10.5))
                                .lineLimit(1)
                                .truncationMode(.tail)
                        }
                        .menuStyle(.borderlessButton)
                        .frame(maxWidth: 112, alignment: .trailing)
                    } else {
                        Text(vm.voiceHasVirtualMic ? "BlackHole Ready" : "No Virtual Mic")
                            .font(.system(size: 10.5))
                            .lineLimit(1)
                            .foregroundStyle(.white.opacity(0.45))
                            .fixedSize()
                    }
                }

                // Inline live feedback / Teams safety strip (warning > error > notice > Teams Custom Setup reminder)
                if let warnMsg = vm.voiceWarning ?? vm.voiceError, !warnMsg.isEmpty {
                    HStack(spacing: 6) {
                        Image(systemName: "exclamationmark.triangle.fill")
                            .font(.system(size: 11))
                            .foregroundStyle(.orange)
                        Text(warnMsg)
                            .font(.system(size: 10.5, weight: .medium))
                            .foregroundStyle(.white.opacity(0.95))
                            .lineLimit(2)
                        Spacer(minLength: 4)
                    }
                    .padding(.horizontal, 9)
                    .padding(.vertical, 6)
                    .background(Color.orange.opacity(0.18), in: RoundedRectangle(cornerRadius: 7, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: 7, style: .continuous).strokeBorder(Color.orange.opacity(0.45), lineWidth: 0.75))
                } else if let msg = vm.noticeText, !msg.isEmpty {
                    HStack(spacing: 6) {
                        Image(systemName: "info.circle.fill")
                            .font(.system(size: 11))
                            .foregroundStyle(Color(red: 0.45, green: 0.75, blue: 1.0))
                        Text(msg)
                            .font(.system(size: 10.5))
                            .foregroundStyle(.white.opacity(0.88))
                            .lineLimit(2)
                        Spacer(minLength: 4)
                        Button { vm.onDismissNotice?() } label: {
                            Image(systemName: "xmark")
                                .font(.system(size: 9, weight: .bold))
                                .foregroundStyle(.white.opacity(0.55))
                        }
                        .buttonStyle(.plain)
                    }
                    .padding(.horizontal, 9)
                    .padding(.vertical, 6)
                    .background(Color.blue.opacity(0.14), in: RoundedRectangle(cornerRadius: 7, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: 7, style: .continuous).strokeBorder(Color.blue.opacity(0.32), lineWidth: 0.75))
                } else if vm.voiceEnabled || vm.voiceReady {
                    HStack(spacing: 6) {
                        Image(systemName: "checkmark.shield.fill")
                            .font(.system(size: 10.5))
                            .foregroundStyle(Color(red: 0.35, green: 0.90, blue: 0.58))
                        Text("Teams Custom Setup: Speaker = AirPods/Speakers (never BlackHole) · Mic = BlackHole 2ch · Noise Suppression = Off")
                            .font(.system(size: 10))
                            .foregroundStyle(.white.opacity(0.76))
                            .lineLimit(2)
                        Spacer(minLength: 2)
                    }
                    .padding(.horizontal, 9)
                    .padding(.vertical, 5)
                    .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 7, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: 7, style: .continuous).strokeBorder(Color.white.opacity(0.10), lineWidth: 0.75))
                }
            }
            .padding(16)
            .frame(width: 616)
            .background(Color(red: 0.105, green: 0.11, blue: 0.135), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(Color.white.opacity(0.14), lineWidth: 1))
        }
    }

    private func modePill(_ title: String, id: String) -> some View {
        let selected = vm.bgMode == id
        return Button {
            vm.onSelectBgMode?(id)
        } label: {
            Text(title)
                .font(.system(size: 11.5, weight: selected ? .semibold : .medium))
                .foregroundStyle(selected ? .white : .white.opacity(0.62))
                .padding(.horizontal, 11)
                .padding(.vertical, 5)
                .background(
                    selected ? Color.white.opacity(0.16) : Color.clear,
                    in: RoundedRectangle(cornerRadius: 6, style: .continuous)
                )
        }
        .buttonStyle(.plain)
    }

    private func presetChip(_ title: String, preset: String) -> some View {
        let expected: String
        switch preset {
        case "mountains": expected = "Mountains"
        case "office": expected = "Modern Office"
        default: expected = "Minimal Studio"
        }
        let selected = vm.virtualBgLabel == expected
        return Button {
            vm.onSelectVirtualPreset?(preset)
        } label: {
            Text(title)
                .font(.system(size: 11.5, weight: selected ? .semibold : .medium))
                .lineLimit(1)
                .foregroundStyle(selected ? .white : .white.opacity(0.70))
                .padding(.horizontal, 9)
                .padding(.vertical, 6)
                .background(
                    selected ? Color.white.opacity(0.16) : Color.white.opacity(0.06),
                    in: RoundedRectangle(cornerRadius: 8, style: .continuous)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 8, style: .continuous)
                        .strokeBorder(Color.white.opacity(selected ? 0.24 : 0.08), lineWidth: 0.75)
                )
                .fixedSize()
        }
        .buttonStyle(.plain)
        .help("Switch to built-in \(expected) virtual background")
    }
}

// MARK: - Global Hotkeys

final class GlobalHotkeyManager {
    enum HotkeyID: UInt32 {
        case togglePanel = 1
        case toggleEngine = 2
        case captureRoom = 3
        case toggleVanish = 4
    }

    private var eventHandlerRef: EventHandlerRef?
    private var hotKeyRefs: [EventHotKeyRef] = []
    private let onTrigger: (HotkeyID) -> Void
    private let signature: OSType = 0x5643414D
    private(set) var failedShortcuts: [String] = []

    init(onTrigger: @escaping (HotkeyID) -> Void) {
        self.onTrigger = onTrigger
        if installHandler() {
            registerAll()
        } else {
            BoundedLogger.shared.log("WARN", "Global hotkey EventHandler installation failed.")
        }
    }

    deinit {
        for ref in hotKeyRefs {
            UnregisterEventHotKey(ref)
        }
        if let handler = eventHandlerRef {
            RemoveEventHandler(handler)
        }
    }

    private func installHandler() -> Bool {
        var eventType = EventTypeSpec(
            eventClass: OSType(kEventClassKeyboard),
            eventKind: UInt32(kEventHotKeyPressed)
        )
        let selfPtr = Unmanaged.passUnretained(self).toOpaque()
        let status = InstallEventHandler(
            GetApplicationEventTarget(),
            { _, event, userData in
                guard let userData = userData, let event = event else {
                    return OSStatus(eventNotHandledErr)
                }
                var hkID = EventHotKeyID()
                let res = GetEventParameter(
                    event,
                    EventParamName(kEventParamDirectObject),
                    EventParamType(typeEventHotKeyID),
                    nil,
                    MemoryLayout<EventHotKeyID>.size,
                    nil,
                    &hkID
                )
                let mgr = Unmanaged<GlobalHotkeyManager>.fromOpaque(userData).takeUnretainedValue()
                guard res == noErr, hkID.signature == mgr.signature, let id = HotkeyID(rawValue: hkID.id) else {
                    return OSStatus(eventNotHandledErr)
                }
                DispatchQueue.main.async {
                    mgr.onTrigger(id)
                }
                return noErr
            },
            1,
            &eventType,
            selfPtr,
            &eventHandlerRef
        )
        return status == noErr
    }

    private func registerAll() {
        let mods = UInt32(controlKey | optionKey)
        register(keyCode: UInt32(kVK_ANSI_V), modifiers: mods, id: .togglePanel, label: "⌃⌥V")
        register(keyCode: UInt32(kVK_ANSI_O), modifiers: mods, id: .toggleEngine, label: "⌃⌥O")
        register(keyCode: UInt32(kVK_ANSI_B), modifiers: mods, id: .captureRoom, label: "⌃⌥B")
        register(keyCode: UInt32(kVK_ANSI_D), modifiers: mods, id: .toggleVanish, label: "⌃⌥D")
    }

    private func register(keyCode: UInt32, modifiers: UInt32, id: HotkeyID, label: String) {
        var ref: EventHotKeyRef?
        let hkID = EventHotKeyID(signature: signature, id: id.rawValue)
        let status = RegisterEventHotKey(keyCode, modifiers, hkID, GetApplicationEventTarget(), 0, &ref)
        if status == noErr, let validRef = ref {
            hotKeyRefs.append(validRef)
        } else {
            failedShortcuts.append(label)
            BoundedLogger.shared.log("WARN", "Could not register global hotkey \(label) (OSStatus \(status))")
        }
    }
}

// MARK: - SwiftUI Window Host Controller

final class ControlPanelController: NSWindowController, NSWindowDelegate {
    private struct FileStamp: Equatable {
        let ino: UInt64
        let sec: Int
        let nsec: Int
    }

    static let panelSize = NSSize(width: 704, height: 556)

    let viewModel: PanelViewModel
    private let previewPath: String
    private var refreshTimer: Timer?
    private let decodeQueue = DispatchQueue(label: "com.local.vanishcam.preview-decode", qos: .userInitiated)
    private var lastStamp: FileStamp?
    private var isDecoding = false
    var onCloseWindow: (() -> Void)?

    init(viewModel: PanelViewModel, previewURL: URL) {
        self.viewModel = viewModel
        self.previewPath = previewURL.path

        let hosting = NSHostingController(rootView: VanishCamPanelView(vm: viewModel))
        // Keep sizingOptions empty on macOS 26 Tahoe to prevent NSHostingView constraint-loop SIGABRT crashes,
        // and explicitly stamp the 704x556 size BEFORE and AFTER attaching contentViewController
        // (otherwise AppKit's setContentViewController shrinks the NSWindow to hosting.view's 0x0 initial rect!).
        hosting.sizingOptions = []
        hosting.preferredContentSize = Self.panelSize
        hosting.view.frame = NSRect(origin: .zero, size: Self.panelSize)

        let window = NSWindow(
            contentRect: NSRect(origin: .zero, size: Self.panelSize),
            styleMask: [.titled, .closable, .miniaturizable, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        window.contentViewController = hosting
        window.setContentSize(Self.panelSize)
        window.contentMinSize = Self.panelSize
        window.contentMaxSize = Self.panelSize
        window.title = "VanishCam"
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = NSColor(calibratedRed: 0.085, green: 0.088, blue: 0.10, alpha: 1.0)
        window.isMovableByWindowBackground = true
        window.isReleasedWhenClosed = false
        window.isRestorable = false
        window.level = .normal
        window.collectionBehavior = [.moveToActiveSpace]
        window.center()

        super.init(window: window)
        window.delegate = self
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    private func centerWindowOnActiveScreen(_ win: NSWindow) {
        let mouse = NSEvent.mouseLocation
        let targetScreen = NSScreen.screens.first(where: { NSMouseInRect(mouse, $0.frame, false) })
            ?? NSScreen.main
            ?? NSScreen.screens.first
        if let scr = targetScreen {
            let vf = scr.visibleFrame
            let x = vf.origin.x + (vf.width - win.frame.width) / 2.0
            let y = vf.origin.y + (vf.height - win.frame.height) / 2.0
            win.setFrameOrigin(NSPoint(x: round(x), y: round(y)))
        }
    }

    private func isMostlyOnScreen(_ win: NSWindow) -> Bool {
        NSScreen.screens.contains { scr in
            let inter = scr.visibleFrame.intersection(win.frame)
            return inter.width >= win.frame.width * 0.75 && inter.height >= win.frame.height * 0.75
        }
    }

    func show(recenterOnActiveScreen: Bool = true) {
        if let win = window {
            if win.frame.width < 600 || win.frame.height < 400 {
                win.setContentSize(Self.panelSize)
            }
            let needsRecenter = recenterOnActiveScreen && (!win.isVisible || win.isMiniaturized || !isMostlyOnScreen(win))
            if needsRecenter {
                centerWindowOnActiveScreen(win)
            }
            if win.isMiniaturized {
                win.deminiaturize(nil)
            }
            NSApp.unhide(nil)
            NSRunningApplication.current.activate(options: [.activateAllWindows])
            NSApp.activate()
            win.orderFrontRegardless()
            win.makeKeyAndOrderFront(nil)
            if needsRecenter && !isMostlyOnScreen(win) {
                centerWindowOnActiveScreen(win)
            }
            BoundedLogger.shared.log("INFO", "Window shown frame=\(Int(win.frame.origin.x)),\(Int(win.frame.origin.y)) \(Int(win.frame.width))x\(Int(win.frame.height))")
        }
        syncPollingState()
    }

    func hide() {
        stopPolling()
        viewModel.previewImage = nil
        lastStamp = nil
        window?.orderOut(nil)
    }

    func syncPollingState() {
        let visible = window?.isVisible ?? false
        let mini = window?.isMiniaturized ?? false
        let shouldPoll = visible && !mini && viewModel.isRunning
        if shouldPoll {
            if refreshTimer == nil { startPolling() }
        } else {
            stopPolling()
            if !viewModel.isRunning {
                viewModel.previewImage = nil
                lastStamp = nil
            }
        }
    }

    private func startPolling() {
        stopPolling()
        // Poll at ~30 Hz using POSIX stat (never caches like URL.resourceValues!)
        refreshTimer = Timer.scheduledTimer(withTimeInterval: 0.033, repeats: true) { [weak self] _ in
            self?.pollPreviewFrame()
        }
    }

    private func stopPolling() {
        refreshTimer?.invalidate()
        refreshTimer = nil
    }

    private func pollPreviewFrame() {
        guard viewModel.isRunning && !isDecoding else { return }
        let path = previewPath
        let prevStamp = lastStamp
        isDecoding = true
        decodeQueue.async { [weak self] in
            guard let self = self else { return }
            defer {
                DispatchQueue.main.async { self.isDecoding = false }
            }
            var st = stat()
            guard stat(path, &st) == 0 else { return }
            let stamp = FileStamp(
                ino: UInt64(st.st_ino),
                sec: st.st_mtimespec.tv_sec,
                nsec: st.st_mtimespec.tv_nsec
            )
            if let prev = prevStamp, prev == stamp {
                return
            }
            guard let data = try? Data(contentsOf: URL(fileURLWithPath: path)),
                  let img = NSImage(data: data) else { return }
            DispatchQueue.main.async {
                guard self.viewModel.isRunning && (self.window?.isVisible ?? false) else { return }
                self.lastStamp = stamp
                self.viewModel.previewImage = img
            }
        }
    }

    func windowWillMiniaturize(_ notification: Notification) { stopPolling() }
    func windowDidDeminiaturize(_ notification: Notification) { syncPollingState() }
    func windowWillClose(_ notification: Notification) {
        stopPolling()
        viewModel.previewImage = nil
        lastStamp = nil
        onCloseWindow?()
    }
}

// MARK: - Opt-In Native Call Leaver (macOS Accessibility AXUIElement + CGEvent, zero AppleScript)

enum CallLeaver {
    private static let teamsBundles: Set<String> = ["com.microsoft.teams2", "com.microsoft.teams"]
    private static let zoomBundle = "us.zoom.xos"
    private static let browserBundles: Set<String> = [
        "com.google.Chrome",
        "company.thebrowser.Browser", // Arc
        "com.apple.Safari",
        "com.brave.Browser",
        "com.microsoft.edgemac",
    ]

    static func isTrusted(prompt: Bool = false) -> Bool {
        let opts = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: prompt] as CFDictionary
        return AXIsProcessTrustedWithOptions(opts)
    }

    private static func windowTitles(for pid: pid_t) -> [String] {
        let appEl = AXUIElementCreateApplication(pid)
        var winsObj: CFTypeRef?
        guard AXUIElementCopyAttributeValue(appEl, kAXWindowsAttribute as CFString, &winsObj) == .success,
              let wins = winsObj as? [AXUIElement] else {
            return []
        }
        return wins.compactMap { win in
            var tObj: CFTypeRef?
            if AXUIElementCopyAttributeValue(win, kAXTitleAttribute as CFString, &tObj) == .success,
               let title = tObj as? String {
                return title
            }
            return nil
        }
    }

    private static func postKey(keyCode: CGKeyCode, flags: CGEventFlags) {
        let src = CGEventSource(stateID: .hidSystemState)
        let down = CGEvent(keyboardEventSource: src, virtualKey: keyCode, keyDown: true)
        down?.flags = flags
        let up = CGEvent(keyboardEventSource: src, virtualKey: keyCode, keyDown: false)
        up?.flags = flags
        down?.post(tap: .cghidEventTap)
        usleep(25_000)
        up?.post(tap: .cghidEventTap)
    }

    private static func pressZoomLeaveMeetingButton(pid: pid_t) -> Bool {
        let appEl = AXUIElementCreateApplication(pid)
        var winsObj: CFTypeRef?
        guard AXUIElementCopyAttributeValue(appEl, kAXWindowsAttribute as CFString, &winsObj) == .success,
              let wins = winsObj as? [AXUIElement] else {
            return false
        }
        var queue = wins
        var visited = 0
        while !queue.isEmpty && visited < 120 {
            let el = queue.removeFirst()
            visited += 1
            var roleObj: CFTypeRef?
            _ = AXUIElementCopyAttributeValue(el, kAXRoleAttribute as CFString, &roleObj)
            if (roleObj as? String) == (kAXButtonRole as String) {
                var titleObj: CFTypeRef?
                _ = AXUIElementCopyAttributeValue(el, kAXTitleAttribute as CFString, &titleObj)
                let t = (titleObj as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                // Strictly press "Leave Meeting" / "Leave Webinar" — NEVER "End Meeting for All"!
                if t.caseInsensitiveCompare("Leave Meeting") == .orderedSame
                    || t.caseInsensitiveCompare("Leave Webinar") == .orderedSame {
                    return AXUIElementPerformAction(el, kAXPressAction as CFString) == .success
                }
            }
            var kidsObj: CFTypeRef?
            if AXUIElementCopyAttributeValue(el, kAXChildrenAttribute as CFString, &kidsObj) == .success,
               let kids = kidsObj as? [AXUIElement] {
                queue.append(contentsOf: kids)
            }
        }
        return false
    }

    /// Safely leaves an active Teams, Zoom, or Google Meet call after verifying frontmost focus.
    static func leaveActiveCall(completion: @escaping (String?) -> Void) {
        guard isTrusted(prompt: false) else {
            completion("Enable Accessibility for VanishCam in Settings to auto-leave calls.")
            return
        }

        let running = NSWorkspace.shared.runningApplications
        let frontPID = NSWorkspace.shared.frontmostApplication?.processIdentifier

        enum TargetKind { case teams, zoom, meet }
        var candidates: [(prio: Int, app: NSRunningApplication, kind: TargetKind)] = []

        for app in running {
            guard let bid = app.bundleIdentifier else { continue }
            let isFront = (app.processIdentifier == frontPID)
            if teamsBundles.contains(bid) {
                let titles = windowTitles(for: app.processIdentifier)
                if !titles.isEmpty {
                    candidates.append((isFront ? 0 : 1, app, .teams))
                }
            } else if bid == zoomBundle {
                let titles = windowTitles(for: app.processIdentifier)
                if titles.contains(where: { $0.localizedCaseInsensitiveContains("Zoom Meeting") || $0.localizedCaseInsensitiveContains("Zoom Webinar") }) {
                    candidates.append((isFront ? 0 : 2, app, .zoom))
                }
            } else if browserBundles.contains(bid) {
                let titles = windowTitles(for: app.processIdentifier)
                if titles.contains(where: {
                    $0.hasPrefix("Meet -") || $0.hasPrefix("Meet –") || $0.localizedCaseInsensitiveContains("Google Meet")
                }) {
                    candidates.append((isFront ? 0 : 3, app, .meet))
                }
            }
        }

        guard let target = candidates.sorted(by: { $0.prio < $1.prio }).first else {
            completion("No active Teams, Zoom, or Meet call found.")
            return
        }

        target.app.activate(options: [.activateAllWindows])
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.12) {
            guard NSWorkspace.shared.frontmostApplication?.processIdentifier == target.app.processIdentifier else {
                completion("Could not focus call window safely.")
                return
            }
            switch target.kind {
            case .teams:
                postKey(keyCode: CGKeyCode(kVK_ANSI_H), flags: [.maskCommand, .maskShift])
                BoundedLogger.shared.log("INFO", "Auto-leave: sent Cmd+Shift+H to Microsoft Teams.")
                completion("Left Microsoft Teams call.")
            case .zoom:
                postKey(keyCode: CGKeyCode(kVK_ANSI_W), flags: [.maskCommand])
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.20) {
                    let pressed = pressZoomLeaveMeetingButton(pid: target.app.processIdentifier)
                    BoundedLogger.shared.log("INFO", "Auto-leave: Zoom Leave Meeting pressed=\(pressed).")
                    completion(pressed ? "Left Zoom meeting." : "Opened Zoom Leave dialog.")
                }
            case .meet:
                postKey(keyCode: CGKeyCode(kVK_ANSI_W), flags: [.maskCommand])
                BoundedLogger.shared.log("INFO", "Auto-leave: closed verified Google Meet tab.")
                completion("Left Google Meet call.")
            }
        }
    }
}

// MARK: - Menu Bar Controller

final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private static let reopenNotification = Notification.Name("com.local.vanishcam.reopenPanel")

    private var statusItem: NSStatusItem!
    private var statusMenu: NSMenu!
    private var hotkeys: GlobalHotkeyManager?
    private var appNapActivity: NSObjectProtocol?

    // Worker lifecycle
    private var workerProcess: Process?
    private var workerGeneration: UInt64 = 0
    private var stdinPipe: Pipe?
    private var stdoutPipe: Pipe?
    private var stderrPipe: Pipe?
    private var stdoutData = Data()
    private var stderrData = Data()
    private var expectedStop = false
    private var isStopping = false
    private var unexpectedCrashCount = 0

    // State mirror
    private var engineState = "OFF"
    private var bgMode = "virtual"
    private var effectStyle = "poof"
    private var virtualBgLabel = "Mountains"
    private var lastBgRevision = -1
    private var hasBackground = false
    private var hasRoomBackground = false
    private var vcamReady = false
    private var vcamDevice: String?
    private var vcamError: String?
    private var gestureEnabled = true
    private var gestureMode = "namaste"
    private var onboardingDone = false
    private var leaveCallAfterVanish = false
    private var reappearGestureEnabled = true
    private var selectedCameraIndex = 0
    private var selectedCameraUniqueID: String?
    private var currentFPS: Double = 0
    private var currentCountdown: Double = 0
    private var currentNamasteProgress: Double = 0
    private var currentNamasteSource: String = "none"
    private var currentHandsCount: Int = 0
    private var noticeText: String?
    private var noticeClearWorkItem: DispatchWorkItem?
    private var pendingCaptureAfterStart = false
    private var captureQuitsAfter = false
    private var obsInstalled = true
    private var voiceEnabled = false
    private var voiceStarting = false
    private var voiceReady = false
    private var voicePreset = "narrator"
    private var voicePoofSfx = true
    private var voiceMonitor = false
    private var voiceInputDevice: String?
    private var voiceInputOverride: String?
    private var voiceOutputDevice: String?
    private var voiceHasVirtualMic = false
    private var voiceAiAvailable = false
    private var voiceAiLoading = false
    private var voiceTesting = false
    private var voiceRecording = false
    private var voiceError: String?
    private var voiceWarning: String?
    private var voiceInLevel: Double = 0
    private var voiceOutLevel: Double = 0
    private var voiceCustomClips: [CustomVoiceOption] = []
    private var voiceInputs: [String] = []
    private var voiceOutputs: [String] = []
    private var pendingVoiceEnableAfterStart = false
    private var pendingVoiceMonitorAfterStart = false
    private var pendingVoiceTestAfterStart = false
    private var pendingVoiceRecordLabelAfterStart: String?

    private var cameras: [CameraOption] = []
    private let panelVM = PanelViewModel()
    private var panelController: ControlPanelController?
    private var isPanelOpen = false

    private lazy var appSupportDir: URL = {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/VanishCam", isDirectory: true)
    }()
    private lazy var previewURL: URL = {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Caches/VanishCam/preview.jpg")
    }()
    private lazy var targetThumbURL: URL = {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Caches/VanishCam/target_thumb.jpg")
    }()

    private var projectRoot: String? {
        guard let plistRoot = Bundle.main.object(forInfoDictionaryKey: "VanishCamProjectRoot") as? String,
              !plistRoot.isEmpty else {
            return nil
        }
        return URL(fileURLWithPath: plistRoot).standardizedFileURL.resolvingSymlinksInPath().path
    }

    private var isRunning: Bool {
        workerProcess?.isRunning == true && !isStopping
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        if let bundleID = Bundle.main.bundleIdentifier {
            let myPID = ProcessInfo.processInfo.processIdentifier
            let others = NSRunningApplication.runningApplications(withBundleIdentifier: bundleID)
                .filter { $0.processIdentifier != myPID }
            if !others.isEmpty {
                DistributedNotificationCenter.default().post(name: Self.reopenNotification, object: nil)
                NSApp.terminate(nil)
                return
            }
        }

        NSApp.setActivationPolicy(.regular)
        setupApplicationMainMenu()
        BoundedLogger.shared.log("INFO", "VanishCam app launched (pid=\(ProcessInfo.processInfo.processIdentifier))")

        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem.autosaveName = "VanishCamStatusItem"
        loadPersistedSettingsForIdleUI()
        wirePanelCallbacks()
        detectCameras()
        setupNativeStatusMenu()
        registerGlobalHotkeys()
        registerSystemObservers()
        refreshUI()
        // Always open the main VanishCam window immediately on launch (and re-assert front once runloop starts)
        openPanel()
        DispatchQueue.main.async { [weak self] in
            self?.openPanel()
        }
    }

    private func setupApplicationMainMenu() {
        let mainMenu = NSMenu()
        let appMenuItem = NSMenuItem()
        let appMenu = NSMenu(title: "VanishCam")
        appMenu.addItem(withTitle: "Open Window", action: #selector(openPanelMenuAction), keyEquivalent: "o")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "Hide VanishCam", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "Quit VanishCam", action: #selector(quitApp), keyEquivalent: "q")
        appMenuItem.submenu = appMenu
        mainMenu.addItem(appMenuItem)

        let windowMenuItem = NSMenuItem()
        let windowMenu = NSMenu(title: "Window")
        windowMenu.addItem(withTitle: "Close Window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        windowMenu.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windowMenuItem.submenu = windowMenu
        mainMenu.addItem(windowMenuItem)

        NSApp.mainMenu = mainMenu
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        openPanel()
        return true
    }

    func applicationWillTerminate(_ notification: Notification) {
        expectedStop = true
        stopEngineSync()
        deleteResidualPreview()
        BoundedLogger.shared.log("INFO", "VanishCam terminated cleanly")
    }

    /// Loads saved config & background thumbnail while idle so the user always sees their active target.
    private func loadPersistedSettingsForIdleUI() {
        let cfgURL = appSupportDir.appendingPathComponent("config.json")
        if let data = try? Data(contentsOf: cfgURL),
           let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
            if let m = obj["bg_mode"] as? String { bgMode = m }
            if let e = obj["effect_style"] as? String { effectStyle = e }
            if let ge = obj["gesture_enabled"] as? Bool { gestureEnabled = ge }
            if let g = obj["gesture_mode"] as? String, ["namaste", "peace", "wave"].contains(g) { gestureMode = g }
            if let rg = obj["reappear_gesture"] as? Bool { reappearGestureEnabled = rg }
            if let ob = obj["onboarding_done"] as? Bool { onboardingDone = ob }
            if let lc = obj["leave_call_after_vanish"] as? Bool { leaveCallAfterVanish = lc }
            if let l = obj["virtual_bg_label"] as? String { virtualBgLabel = l }
            if let vp = obj["voice_preset"] as? String, !vp.isEmpty { voicePreset = vp }
            if let ps = obj["voice_poof_sfx"] as? Bool { voicePoofSfx = ps }
            if let vi = obj["voice_input_device"] as? String, !vi.isEmpty {
                voiceInputDevice = vi
                voiceInputOverride = vi
            }
            if let vo = obj["voice_output_device"] as? String, !vo.isEmpty { voiceOutputDevice = vo }
        }
        reloadIdleCustomVoiceClips()
        detectIdleVoiceCapabilities()
        panelVM.showOnboarding = !onboardingDone
        panelVM.onboardingStep = 0
        hasRoomBackground = FileManager.default.fileExists(atPath: appSupportDir.appendingPathComponent("background.jpg").path)
        hasBackground = (bgMode == "virtual") || hasRoomBackground
        reloadTargetThumbnail()
    }

    private func reloadTargetThumbnail() {
        // Use live engine-rendered target_thumb.jpg ONLY while running; when idle, read persisted sources directly
        // so switching backgrounds/modes while off never shows a stale cached thumbnail from a prior session.
        let candidates: [URL]
        if isRunning {
            candidates = [targetThumbURL]
        } else if bgMode == "virtual" {
            var list = [appSupportDir.appendingPathComponent("virtual_bg.jpg")]
            if let root = projectRoot {
                let presetFile: String
                switch virtualBgLabel {
                case "Modern Office": presetFile = "bg_modern_office.jpg"
                case "Minimal Studio": presetFile = "bg_minimal_studio.jpg"
                default: presetFile = "bg_mountains.jpg"
                }
                list.append(URL(fileURLWithPath: "\(root)/assets/\(presetFile)"))
                list.append(URL(fileURLWithPath: "\(root)/assets/bg_mountains.jpg"))
            }
            candidates = list
        } else {
            candidates = [appSupportDir.appendingPathComponent("background.jpg")]
        }

        for url in candidates {
            if let data = try? Data(contentsOf: url), let img = NSImage(data: data) {
                panelVM.targetThumbnail = img
                return
            }
        }
        panelVM.targetThumbnail = nil
    }

    private func wirePanelCallbacks() {
        panelVM.onTogglePower = { [weak self] in self?.toggleEngine() }
        panelVM.onCapture = { [weak self] in self?.captureEmptyRoom() }
        panelVM.onCaptureAndOff = { [weak self] in self?.captureAndTurnOff() }
        panelVM.onToggleVanish = { [weak self] in self?.toggleVanish() }
        panelVM.onSelectBgMode = { [weak self] mode in self?.setBgMode(mode) }
        panelVM.onSelectEffectStyle = { [weak self] style in self?.setEffectStyle(style) }
        panelVM.onChooseVirtualImage = { [weak self] in self?.chooseVirtualBgImage() }
        panelVM.onSelectVirtualPreset = { [weak self] preset in self?.selectVirtualPreset(preset) }
        panelVM.onToggleGesture = { [weak self] enabled in
            guard let self = self else { return }
            self.gestureEnabled = enabled
            if self.isRunning {
                self.sendCommand(["cmd": "set_gesture", "enabled": enabled])
            } else {
                self.persistIdleConfig()
            }
            self.refreshUI()
        }
        panelVM.onSelectGestureMode = { [weak self] mode in self?.setGestureMode(mode) }
        panelVM.onToggleLeaveCall = { [weak self] enabled in self?.setLeaveCallAfterVanish(enabled) }
        panelVM.onOpenAccessibilitySettings = { [weak self] in self?.openAccessibilitySettings() }
        panelVM.onCompleteOnboarding = { [weak self] in self?.completeOnboarding() }
        panelVM.onReplayOnboarding = { [weak self] in
            guard let self = self else { return }
            self.panelVM.onboardingStep = 0
            self.panelVM.showOnboarding = true
            self.refreshUI()
        }
        panelVM.onToggleReappearGesture = { [weak self] enabled in
            guard let self = self else { return }
            self.reappearGestureEnabled = enabled
            if self.isRunning {
                self.sendCommand(["cmd": "set_reappear_gesture", "enabled": enabled])
            } else {
                self.persistIdleConfig()
            }
            self.refreshUI()
        }
        panelVM.onSelectCamera = { [weak self] idx in
            guard let self = self else { return }
            self.selectedCameraIndex = idx
            if let cam = self.cameras.first(where: { $0.index == idx }) {
                self.selectedCameraUniqueID = cam.uniqueID
            }
            if self.isRunning {
                self.sendCommand(["cmd": "set_camera", "index": idx])
            }
            self.refreshUI()
        }
        panelVM.onOpenCameraExtensions = { [weak self] in self?.openCameraExtensions() }
        panelVM.onOpenOBS = { [weak self] in self?.openOBS() }
        panelVM.onOpenLogs = { [weak self] in self?.openLogsFolder() }
        panelVM.onDismissNotice = { [weak self] in
            self?.noticeText = nil
            self?.refreshUI()
        }
        panelVM.onToggleVoice = { [weak self] enabled in self?.setVoiceEnabled(enabled) }
        panelVM.onSelectVoicePreset = { [weak self] preset in self?.setVoicePreset(preset) }
        panelVM.onToggleVoicePoofSfx = { [weak self] enabled in self?.setVoicePoofSfx(enabled) }
        panelVM.onToggleVoiceMonitor = { [weak self] enabled in self?.setVoiceMonitor(enabled) }
        panelVM.onSelectVoiceInput = { [weak self] name in self?.setVoiceInput(name) }
        panelVM.onSelectVoiceOutput = { [weak self] name in self?.setVoiceOutput(name) }
        panelVM.onImportCustomVoice = { [weak self] in self?.chooseCustomVoiceFile() }
        panelVM.onRecordCustomVoice = { [weak self] in self?.promptRecordCustomVoice() }
        panelVM.onDeleteCustomVoice = { [weak self] slug in self?.deleteCustomVoice(slug) }
        panelVM.onTestVoice = { [weak self] in self?.testVoice() }
        panelVM.onInstallBlackHole = { [weak self] in self?.installBlackHole() }
        panelVM.onInstallVoiceAI = { [weak self] in self?.installVoiceAI() }
        panelVM.onCopyCommand = { [weak self] cmd, msg in
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(cmd, forType: .string)
            self?.showNotice(msg, autoClearSeconds: 6.0)
            self?.refreshUI()
        }
    }

    private func registerSystemObservers() {
        DistributedNotificationCenter.default().addObserver(
            self,
            selector: #selector(handleReopenSignal),
            name: Self.reopenNotification,
            object: nil
        )
        NSWorkspace.shared.notificationCenter.addObserver(
            self,
            selector: #selector(handleSystemWillSleep),
            name: NSWorkspace.willSleepNotification,
            object: nil
        )
        NotificationCenter.default.addObserver(
            self,
            selector: #selector(handleCameraTopologyChanged),
            name: AVCaptureDevice.wasConnectedNotification,
            object: nil
        )
        NotificationCenter.default.addObserver(
            self,
            selector: #selector(handleCameraTopologyChanged),
            name: AVCaptureDevice.wasDisconnectedNotification,
            object: nil
        )
        NotificationCenter.default.addObserver(
            self,
            selector: #selector(handleAppDidBecomeActive),
            name: NSApplication.didBecomeActiveNotification,
            object: nil
        )
    }

    @objc private func handleAppDidBecomeActive() {
        DispatchQueue.main.async { [weak self] in
            self?.detectIdleVoiceCapabilities()
        }
    }

    @objc private func handleReopenSignal() {
        DispatchQueue.main.async { [weak self] in self?.openPanel() }
    }

    @objc private func handleSystemWillSleep() {
        DispatchQueue.main.async { [weak self] in
            guard let self = self, self.isRunning else { return }
            BoundedLogger.shared.log("INFO", "System going to sleep — stopping camera worker cleanly.")
            self.noticeText = "Stopped automatically for Mac sleep."
            self.stopEngine()
        }
    }

    @objc private func handleCameraTopologyChanged() {
        DispatchQueue.main.async { [weak self] in
            guard let self = self else { return }
            self.detectCameras()
            self.refreshUI()
        }
    }

    private func registerGlobalHotkeys() {
        let mgr = GlobalHotkeyManager { [weak self] id in
            guard let self = self else { return }
            BoundedLogger.shared.log("INFO", "Global hotkey triggered: \(id)")
            switch id {
            case .togglePanel: self.togglePanel()
            case .toggleEngine: self.toggleEngine()
            case .captureRoom: self.captureEmptyRoom()
            case .toggleVanish: self.toggleVanish()
            }
        }
        if !mgr.failedShortcuts.isEmpty {
            noticeText = "Hotkey conflict: \(mgr.failedShortcuts.joined(separator: ", ")) already in use."
        } else {
            BoundedLogger.shared.log("INFO", "Registered all 4 global hotkeys (⌃⌥V, ⌃⌥O, ⌃⌥B, ⌃⌥D)")
        }
        hotkeys = mgr
    }

    private func detectCameras() {
        let savedID = selectedCameraUniqueID
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            // Run AVFoundation camera discovery off main thread (Continuity Camera scan can take 3-5s!)
            let discoveryTypes: [AVCaptureDevice.DeviceType] = [
                .builtInWideAngleCamera,
                .external,
                .continuityCamera,
            ]
            let videoDevices = AVCaptureDevice.DiscoverySession(
                deviceTypes: discoveryTypes,
                mediaType: .video,
                position: .unspecified
            ).devices
            let muxedDevices = AVCaptureDevice.DiscoverySession(
                deviceTypes: discoveryTypes,
                mediaType: .muxed,
                position: .unspecified
            ).devices

            var byID: [String: AVCaptureDevice] = [:]
            for dev in videoDevices + muxedDevices {
                byID[dev.uniqueID] = dev
            }
            let ordered = byID.values.sorted {
                $0.uniqueID.compare($1.uniqueID) == .orderedAscending
            }

            var list: [CameraOption] = []
            for (idx, device) in ordered.enumerated() {
                let name = device.localizedName
                if name.localizedCaseInsensitiveContains("OBS Virtual Camera") {
                    continue
                }
                list.append(CameraOption(index: idx, uniqueID: device.uniqueID, name: name))
            }
            if list.isEmpty {
                list.append(CameraOption(index: 0, uniqueID: "default", name: "Default Camera (0)"))
            }
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.cameras = list
                if let sid = savedID, let matched = list.first(where: { $0.uniqueID == sid }) {
                    self.selectedCameraIndex = matched.index
                } else {
                    self.selectedCameraIndex = list[0].index
                    self.selectedCameraUniqueID = list[0].uniqueID
                }
                self.refreshUI()
            }
        }
    }

    private func setupNativeStatusMenu() {
        let menu = NSMenu()
        menu.autoenablesItems = false
        menu.delegate = self
        statusMenu = menu
        statusItem.menu = menu
        rebuildStatusMenu()
    }

    func menuNeedsUpdate(_ menu: NSMenu) {
        rebuildStatusMenu()
    }

    private func rebuildStatusMenu() {
        guard let menu = statusMenu else { return }
        menu.removeAllItems()

        let statusLine: String
        if isStopping {
            statusLine = "VanishCam · Stopping…"
        } else if !isRunning {
            statusLine = "VanishCam · Off (0% CPU)"
        } else if engineState == "VANISHED" {
            statusLine = "VanishCam · Vanished"
        } else if vcamReady {
            statusLine = currentFPS > 1 ? String(format: "VanishCam · Live (%.0f fps)", currentFPS) : "VanishCam · Live"
        } else {
            statusLine = "VanishCam · Preview Only"
        }
        let header = NSMenuItem(title: statusLine, action: nil, keyEquivalent: "")
        header.isEnabled = false
        menu.addItem(header)
        menu.addItem(NSMenuItem.separator())

        let openItem = NSMenuItem(title: "Open VanishCam Window", action: #selector(openPanelMenuAction), keyEquivalent: "v")
        openItem.keyEquivalentModifierMask = [.control, .option]
        openItem.target = self
        menu.addItem(openItem)

        let powerItem = NSMenuItem(title: isRunning ? "Turn Off" : "Turn On", action: #selector(toggleEngine), keyEquivalent: "o")
        powerItem.keyEquivalentModifierMask = [.control, .option]
        powerItem.target = self
        powerItem.isEnabled = !isStopping
        menu.addItem(powerItem)

        let vanishTitle = (engineState == "VANISHED") ? "Re-appear" : "Vanish Now"
        let vanishItem = NSMenuItem(title: vanishTitle, action: #selector(toggleVanish), keyEquivalent: "d")
        vanishItem.keyEquivalentModifierMask = [.control, .option]
        vanishItem.target = self
        vanishItem.isEnabled = isRunning && hasBackground && (engineState == "LIVE" || engineState == "VANISHED")
        menu.addItem(vanishItem)

        menu.addItem(NSMenuItem.separator())

        // Background submenu
        let bgRoot = NSMenuItem(title: "Background", action: nil, keyEquivalent: "")
        let bgMenu = NSMenu()
        let presets: [(String, String, String)] = [
            ("Mountains", "mountains", "Mountains"),
            ("Modern Office", "office", "Modern Office"),
            ("Minimal Studio", "studio", "Minimal Studio"),
        ]
        for (title, key, expectedLabel) in presets {
            let item = NSMenuItem(title: title, action: #selector(menuSelectPreset(_:)), keyEquivalent: "")
            item.representedObject = key
            item.target = self
            item.state = (bgMode == "virtual" && virtualBgLabel == expectedLabel) ? .on : .off
            bgMenu.addItem(item)
        }
        let customItem = NSMenuItem(title: "Choose Custom Image…", action: #selector(chooseVirtualBgImage), keyEquivalent: "")
        customItem.target = self
        bgMenu.addItem(customItem)
        bgMenu.addItem(NSMenuItem.separator())
        let blurItem = NSMenuItem(title: "Studio Blur", action: #selector(menuSelectBgMode(_:)), keyEquivalent: "")
        blurItem.representedObject = "blur"
        blurItem.target = self
        blurItem.state = (bgMode == "blur") ? .on : .off
        bgMenu.addItem(blurItem)
        let roomItem = NSMenuItem(title: "Real Room", action: #selector(menuSelectBgMode(_:)), keyEquivalent: "")
        roomItem.representedObject = "real"
        roomItem.target = self
        roomItem.state = (bgMode == "real") ? .on : .off
        bgMenu.addItem(roomItem)
        let capItem = NSMenuItem(title: "Capture Empty Room (3s)", action: #selector(captureEmptyRoom), keyEquivalent: "b")
        capItem.keyEquivalentModifierMask = [.control, .option]
        capItem.target = self
        bgMenu.addItem(capItem)
        bgRoot.submenu = bgMenu
        menu.addItem(bgRoot)

        // Effect submenu
        let fxRoot = NSMenuItem(title: "Vanish Effect", action: nil, keyEquivalent: "")
        let fxMenu = NSMenu()
        for (title, id) in [("Smoke Poof", "poof"), ("Soft Mist", "mist"), ("Dust Devil", "vortex")] {
            let item = NSMenuItem(title: title, action: #selector(menuSelectEffect(_:)), keyEquivalent: "")
            item.representedObject = id
            item.target = self
            item.state = (effectStyle == id) ? .on : .off
            fxMenu.addItem(item)
        }
        fxRoot.submenu = fxMenu
        menu.addItem(fxRoot)

        // Gesture submenu
        let gestRoot = NSMenuItem(title: "Vanish Gesture", action: nil, keyEquivalent: "")
        let gestMenu = NSMenu()
        for (title, id) in [("🙏 Namaste", "namaste"), ("✌️ Peace Sign", "peace"), ("👋 Wave Goodbye", "wave")] {
            let item = NSMenuItem(title: title, action: #selector(menuSelectGestureMode(_:)), keyEquivalent: "")
            item.representedObject = id
            item.target = self
            item.state = (gestureEnabled && gestureMode == id) ? .on : .off
            gestMenu.addItem(item)
        }
        gestMenu.addItem(NSMenuItem.separator())
        let gestToggle = NSMenuItem(title: "Enable Gesture Trigger", action: #selector(menuToggleGesture), keyEquivalent: "")
        gestToggle.target = self
        gestToggle.state = gestureEnabled ? .on : .off
        gestMenu.addItem(gestToggle)
        gestRoot.submenu = gestMenu
        menu.addItem(gestRoot)

        let leaveItem = NSMenuItem(title: "Leave Call After Vanish", action: #selector(menuToggleLeaveCall), keyEquivalent: "")
        leaveItem.target = self
        leaveItem.state = leaveCallAfterVanish ? .on : .off
        menu.addItem(leaveItem)

        // Voice Studio submenu
        let voiceRoot = NSMenuItem(title: "Voice Studio", action: nil, keyEquivalent: "")
        let voiceMenu = NSMenu()
        let voiceToggle = NSMenuItem(title: voiceEnabled ? "Disable Voice Changer" : "Enable Voice Changer", action: #selector(menuToggleVoice), keyEquivalent: "")
        voiceToggle.target = self
        voiceToggle.state = voiceEnabled ? .on : .off
        voiceToggle.isEnabled = !voiceStarting
        voiceMenu.addItem(voiceToggle)
        let monitorToggle = NSMenuItem(title: voiceMonitor ? "Stop Hear Myself (Live)" : "Hear Myself (Live)", action: #selector(menuToggleVoiceMonitor), keyEquivalent: "")
        monitorToggle.target = self
        monitorToggle.state = voiceMonitor ? .on : .off
        voiceMenu.addItem(monitorToggle)
        voiceMenu.addItem(NSMenuItem.separator())
        for (title, id) in [("Normal Mic", "off"), ("Podcast Pro", "podcast"), ("Cinema Narrator", "narrator"), ("Dark Helmet", "dark_lord"), ("1940s Radio", "radio"), ("Helium", "helium"), ("Cyber Droid", "droid"), ("God Voice", "god_voice")] {
            let item = NSMenuItem(title: title, action: #selector(menuSelectVoicePreset(_:)), keyEquivalent: "")
            item.representedObject = id
            item.target = self
            item.state = (voicePreset == id) ? .on : .off
            voiceMenu.addItem(item)
        }
        voiceMenu.addItem(NSMenuItem.separator())
        for (title, id) in [("✨ Velvet Narrator (AI)", "ai:velvet_narrator"), ("✨ Movie Trailer (AI)", "ai:movie_trailer"), ("✨ British Narrator (AI)", "ai:british_narrator")] {
            let item = NSMenuItem(title: title, action: #selector(menuSelectVoicePreset(_:)), keyEquivalent: "")
            item.representedObject = id
            item.target = self
            item.state = (voicePreset == id) ? .on : .off
            voiceMenu.addItem(item)
        }
        if !voiceCustomClips.isEmpty {
            voiceMenu.addItem(NSMenuItem.separator())
            for clip in voiceCustomClips {
                let id = "custom:\(clip.slug)"
                let item = NSMenuItem(title: "AI: \(clip.label)", action: #selector(menuSelectVoicePreset(_:)), keyEquivalent: "")
                item.representedObject = id
                item.target = self
                item.state = (voicePreset == id) ? .on : .off
                voiceMenu.addItem(item)
            }
        }
        voiceRoot.submenu = voiceMenu
        menu.addItem(voiceRoot)

        menu.addItem(NSMenuItem.separator())

        let quitItem = NSMenuItem(title: "Quit VanishCam", action: #selector(quitApp), keyEquivalent: "q")
        quitItem.target = self
        menu.addItem(quitItem)
    }

    @objc private func openPanelMenuAction() {
        openPanel()
    }

    @objc private func menuSelectPreset(_ sender: NSMenuItem) {
        if let key = sender.representedObject as? String {
            selectVirtualPreset(key)
        }
    }

    @objc private func menuSelectBgMode(_ sender: NSMenuItem) {
        if let mode = sender.representedObject as? String {
            setBgMode(mode)
        }
    }

    @objc private func menuSelectEffect(_ sender: NSMenuItem) {
        if let id = sender.representedObject as? String {
            setEffectStyle(id)
        }
    }

    @objc private func menuSelectGestureMode(_ sender: NSMenuItem) {
        if let mode = sender.representedObject as? String {
            gestureEnabled = true
            if isRunning {
                sendCommand(["cmd": "set_gesture", "enabled": true])
            }
            setGestureMode(mode)
        }
    }

    @objc private func menuToggleLeaveCall() {
        setLeaveCallAfterVanish(!leaveCallAfterVanish)
    }

    @objc private func menuToggleGesture() {
        gestureEnabled.toggle()
        if isRunning {
            sendCommand(["cmd": "set_gesture", "enabled": gestureEnabled])
        } else {
            persistIdleConfig()
        }
        refreshUI()
    }

    @objc private func menuToggleVoice() {
        setVoiceEnabled(!voiceEnabled)
    }

    @objc private func menuToggleVoiceMonitor() {
        setVoiceMonitor(!voiceMonitor)
    }

    @objc private func menuSelectVoicePreset(_ sender: NSMenuItem) {
        if let id = sender.representedObject as? String {
            setVoicePreset(id)
        }
    }

    private func setMenuIcon(symbolName: String, title: String = "") {
        guard let button = statusItem.button else { return }
        if let img = NSImage(systemSymbolName: symbolName, accessibilityDescription: "VanishCam") {
            let config = NSImage.SymbolConfiguration(pointSize: 13.5, weight: .medium)
            let configured = img.withSymbolConfiguration(config) ?? img
            configured.isTemplate = true
            button.image = configured
        }
        button.title = title
        button.imagePosition = title.isEmpty ? .imageOnly : .imageLeading
    }

    private func ensurePanelController() -> ControlPanelController {
        if let existing = panelController {
            return existing
        }
        let ctrl = ControlPanelController(viewModel: panelVM, previewURL: previewURL)
        ctrl.onCloseWindow = { [weak self] in
            guard let self = self else { return }
            self.isPanelOpen = false
            if self.voiceMonitor {
                self.setVoiceMonitor(false)
            }
            self.sendCommand(["cmd": "set_preview", "enabled": false])
            self.deleteResidualPreview()
            DispatchQueue.main.async { self.refreshUI() }
        }
        panelController = ctrl
        return ctrl
    }

    private func refreshUI() {
        let active = isRunning
        let safeSecs = currentCountdown.isFinite ? max(1, Int(ceil(currentCountdown))) : 1

        if !active {
            setMenuIcon(symbolName: "wind", title: "")
        } else {
            switch engineState {
            case "STARTING":
                setMenuIcon(symbolName: "wind", title: "")
            case "CAPTURING":
                setMenuIcon(symbolName: "timer", title: " \(safeSecs)")
            case "VANISHING":
                setMenuIcon(symbolName: "sparkles", title: " Poof")
            case "VANISHED":
                setMenuIcon(symbolName: "sparkles", title: " Gone")
            case "REAPPEARING":
                setMenuIcon(symbolName: "sparkles", title: "")
            default:
                setMenuIcon(symbolName: vcamReady ? "wind.circle.fill" : "exclamationmark.triangle", title: "")
            }
        }

        // Sync SwiftUI view model
        panelVM.isRunning = active
        panelVM.isStopping = isStopping
        panelVM.engineState = active ? engineState : "OFF"
        panelVM.bgMode = bgMode
        panelVM.effectStyle = effectStyle
        panelVM.virtualBgLabel = virtualBgLabel
        panelVM.hasBackground = hasBackground
        panelVM.hasRoomBackground = hasRoomBackground
        panelVM.vcamReady = vcamReady
        panelVM.vcamDevice = vcamDevice
        panelVM.vcamError = vcamError
        panelVM.gestureEnabled = gestureEnabled
        panelVM.gestureMode = gestureMode
        panelVM.leaveCallAfterVanish = leaveCallAfterVanish
        panelVM.accessibilityTrusted = CallLeaver.isTrusted(prompt: false)
        panelVM.reappearGestureEnabled = reappearGestureEnabled
        panelVM.countdown = currentCountdown
        panelVM.namasteProgress = currentNamasteProgress
        panelVM.namasteSource = currentNamasteSource
        panelVM.handsCount = currentHandsCount
        panelVM.fps = currentFPS
        panelVM.noticeText = noticeText
        panelVM.cameras = cameras
        panelVM.selectedCameraIndex = selectedCameraIndex
        panelVM.captureQuitsAfter = captureQuitsAfter
        panelVM.obsInstalled = obsInstalled
        panelVM.voiceEnabled = voiceEnabled
        panelVM.voiceStarting = voiceStarting
        panelVM.voiceReady = voiceReady
        panelVM.voicePreset = voicePreset
        panelVM.voicePoofSfx = voicePoofSfx
        panelVM.voiceMonitor = voiceMonitor
        panelVM.voiceInputDevice = voiceInputDevice
        panelVM.voiceOutputDevice = voiceOutputDevice
        panelVM.voiceHasVirtualMic = voiceHasVirtualMic
        panelVM.voiceAiAvailable = voiceAiAvailable
        panelVM.voiceAiLoading = voiceAiLoading
        panelVM.voiceTesting = voiceTesting
        panelVM.voiceRecording = voiceRecording
        panelVM.voiceError = voiceError
        panelVM.voiceWarning = voiceWarning
        panelVM.voiceInLevel = voiceInLevel
        panelVM.voiceOutLevel = voiceOutLevel
        panelVM.voiceCustomClips = voiceCustomClips
        panelVM.voiceInputs = voiceInputs
        panelVM.voiceOutputs = voiceOutputs
        panelController?.syncPollingState()
    }

    // MARK: - Actions

    @objc private func toggleEngine() {
        if isStopping { return }
        if isRunning { stopEngine() } else { startEngineWithPermissionCheck() }
    }

    private func setEffectStyle(_ style: String) {
        effectStyle = style
        if isRunning {
            sendCommand(["cmd": "set_effect_style", "style": style])
        } else {
            persistIdleConfig()
        }
        refreshUI()
    }

    private func setGestureMode(_ mode: String) {
        guard ["namaste", "peace", "wave"].contains(mode) else { return }
        gestureMode = mode
        if isRunning {
            sendCommand(["cmd": "set_gesture_mode", "mode": mode])
        } else {
            persistIdleConfig()
        }
        refreshUI()
    }

    private func setLeaveCallAfterVanish(_ enabled: Bool) {
        leaveCallAfterVanish = enabled
        if enabled && !CallLeaver.isTrusted(prompt: true) {
            showNotice("Grant Accessibility to VanishCam in System Settings so it can leave Teams/Zoom/Meet.", autoClearSeconds: 6.0)
        }
        if isRunning {
            sendCommand(["cmd": "set_leave_call", "enabled": enabled])
        } else {
            persistIdleConfig()
        }
        refreshUI()
    }

    private func completeOnboarding() {
        onboardingDone = true
        panelVM.showOnboarding = false
        if isRunning {
            sendCommand(["cmd": "set_onboarding_done", "done": true])
        } else {
            persistIdleConfig()
        }
        refreshUI()
    }

    private func openAccessibilitySettings() {
        if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility") {
            NSWorkspace.shared.open(url)
        }
    }

    private func setBgMode(_ mode: String) {
        bgMode = mode
        if isRunning {
            sendCommand(["cmd": "set_bg_mode", "mode": mode])
        } else {
            try? FileManager.default.removeItem(at: targetThumbURL)
            hasBackground = (mode == "virtual") || hasRoomBackground
            persistIdleConfig()
            reloadTargetThumbnail()
        }
        refreshUI()
    }

    private func selectVirtualPreset(_ preset: String) {
        bgMode = "virtual"
        let file: String
        switch preset {
        case "mountains":
            virtualBgLabel = "Mountains"
            file = "bg_mountains.jpg"
        case "office":
            virtualBgLabel = "Modern Office"
            file = "bg_modern_office.jpg"
        default:
            virtualBgLabel = "Minimal Studio"
            file = "bg_minimal_studio.jpg"
        }
        if isRunning {
            sendCommand(["cmd": "set_virtual_preset", "preset": preset])
        } else if let root = projectRoot {
            try? FileManager.default.removeItem(at: targetThumbURL)
            let src = URL(fileURLWithPath: "\(root)/assets/\(file)")
            let dst = appSupportDir.appendingPathComponent("virtual_bg.jpg")
            try? FileManager.default.createDirectory(at: appSupportDir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            if let data = try? Data(contentsOf: src) {
                try? data.write(to: dst, options: .atomic)
                try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: dst.path)
            }
            persistIdleConfig()
            reloadTargetThumbnail()
        }
        refreshUI()
    }

    private func showNotice(_ text: String, autoClearSeconds: Double? = nil) {
        noticeClearWorkItem?.cancel()
        noticeClearWorkItem = nil
        noticeText = text
        if let secs = autoClearSeconds {
            let item = DispatchWorkItem { [weak self] in
                guard let self = self, self.noticeText == text else { return }
                self.noticeText = nil
                self.refreshUI()
            }
            noticeClearWorkItem = item
            DispatchQueue.main.asyncAfter(deadline: .now() + secs, execute: item)
        }
    }

    @objc private func chooseVirtualBgImage() {
        NSApp.unhide(nil)
        NSRunningApplication.current.activate(options: [.activateAllWindows])
        NSApp.activate()
        let picker = NSOpenPanel()
        picker.title = "Choose Virtual Background Image"
        picker.message = "Select your Microsoft Teams or custom background photo (PNG, JPG, WebP, or HEIC)."
        picker.allowsMultipleSelection = false
        picker.canChooseDirectories = false
        picker.allowedContentTypes = [.image]
        // Default directly to Microsoft Teams' saved Backgrounds folder when present!
        let teamsBgDir = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Containers/com.microsoft.teams2/Data/Library/Application Support/Microsoft/MSTeams/Backgrounds")
        if FileManager.default.fileExists(atPath: teamsBgDir.path) {
            picker.directoryURL = teamsBgDir
        }

        // Temporarily lower floating window level so NSOpenPanel appears crisply on top
        let prevLevel = panelController?.window?.level
        panelController?.window?.level = .normal
        let response = picker.runModal()
        if let lvl = prevLevel { panelController?.window?.level = lvl }

        guard response == .OK, let url = picker.url else { return }

        // Decode with Apple ImageIO / NSImage (natively handles HEIC, WebP, PNG, JPG, TIFF)
        // and persist immediately as a clean 0600 JPEG so OpenCV and idle restarts stay 100% in sync!
        guard let nsImage = NSImage(contentsOf: url),
              let tiff = nsImage.tiffRepresentation,
              let rep = NSBitmapImageRep(data: tiff),
              let jpegData = rep.representation(using: .jpeg, properties: [.compressionFactor: 0.92]) else {
            showNotice("Could not read that image — try a PNG, JPG, or HEIC photo.", autoClearSeconds: 5.0)
            refreshUI()
            return
        }

        let dst = appSupportDir.appendingPathComponent("virtual_bg.jpg")
        try? FileManager.default.createDirectory(at: appSupportDir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        try? jpegData.write(to: dst, options: .atomic)
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: dst.path)

        let cleanLabel = String(url.deletingPathExtension().lastPathComponent.prefix(42))
        bgMode = "virtual"
        virtualBgLabel = cleanLabel.isEmpty ? "Custom Background" : cleanLabel
        hasBackground = true
        panelVM.targetThumbnail = nsImage
        if !isRunning { try? FileManager.default.removeItem(at: targetThumbURL) }
        persistIdleConfig()

        if isRunning {
            sendCommand(["cmd": "set_virtual_bg", "path": dst.path, "label": virtualBgLabel])
        }
        refreshUI()
    }

    private func persistIdleConfig() {
        try? FileManager.default.createDirectory(at: appSupportDir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let cfgURL = appSupportDir.appendingPathComponent("config.json")
        var merged: [String: Any] = [:]
        if let existing = try? Data(contentsOf: cfgURL),
           let obj = try? JSONSerialization.jsonObject(with: existing) as? [String: Any] {
            merged = obj
        }
        merged["bg_mode"] = bgMode
        merged["effect_style"] = effectStyle
        merged["virtual_bg_label"] = virtualBgLabel
        merged["gesture_enabled"] = gestureEnabled
        merged["gesture_mode"] = gestureMode
        merged["reappear_gesture"] = reappearGestureEnabled
        merged["onboarding_done"] = onboardingDone
        merged["leave_call_after_vanish"] = leaveCallAfterVanish
        merged["voice_preset"] = voicePreset
        merged["voice_poof_sfx"] = voicePoofSfx
        if let vi = voiceInputOverride {
            merged["voice_input_device"] = vi
        } else {
            merged.removeValue(forKey: "voice_input_device")
        }
        if let vo = voiceOutputDevice { merged["voice_output_device"] = vo }
        if let data = try? JSONSerialization.data(withJSONObject: merged) {
            try? data.write(to: cfgURL, options: .atomic)
            try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: cfgURL.path)
        }
    }

    private func detectIdleVoiceCapabilities() {
        let root = projectRoot
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let obsFound = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.obsproject.obs-studio") != nil
                || FileManager.default.fileExists(atPath: "/Applications/OBS.app")
                || FileManager.default.fileExists(atPath: FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Applications/OBS.app").path)
            let vmicHints = ["blackhole", "vbcable", "vb-cable", "soundflower", "loopback"]
            let avoidInputHints = vmicHints + ["parrotaudio", "microsoft teams audio", "zoomaudiodevice", "voicemeeter", "virtual audio"]
            let audioDevices = AVCaptureDevice.DiscoverySession(
                deviceTypes: [.microphone, .external],
                mediaType: .audio,
                position: .unspecified
            ).devices
            var idleInputs: [String] = []
            var idleOutputs: [String] = []
            for dev in audioDevices {
                let name = dev.localizedName
                let low = name.lowercased()
                if vmicHints.contains(where: { low.contains($0) }) {
                    if !idleOutputs.contains(name) { idleOutputs.append(name) }
                } else if !avoidInputHints.contains(where: { low.contains($0) }) {
                    if !idleInputs.contains(name) { idleInputs.append(name) }
                }
            }
            let hasVmic = !idleOutputs.isEmpty
            var hasAI = false
            if let root = root {
                let libDir = URL(fileURLWithPath: "\(root)/.venv/lib")
                if let pyDirs = try? FileManager.default.contentsOfDirectory(at: libDir, includingPropertiesForKeys: nil) {
                    hasAI = pyDirs.contains { dir in
                        FileManager.default.fileExists(atPath: dir.appendingPathComponent("site-packages/onnxruntime").path)
                    }
                }
            }
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.obsInstalled = obsFound
                if !self.isRunning {
                    self.voiceHasVirtualMic = hasVmic
                    self.voiceAiAvailable = hasAI
                    self.voiceInputs = Array(idleInputs.prefix(8))
                    self.voiceOutputs = Array(idleOutputs.prefix(8))
                }
                self.refreshUI()
            }
        }
    }

    private func runInTerminal(_ shellCommand: String) -> Bool {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(shellCommand, forType: .string)
        let cacheDir = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Caches/VanishCam", isDirectory: true)
        do {
            try FileManager.default.createDirectory(at: cacheDir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            let scriptURL = cacheDir.appendingPathComponent("vanish_setup.command")
            let body = "#!/bin/bash\n\(shellCommand)\nrm -f \"$0\"\n"
            try body.write(to: scriptURL, atomically: true, encoding: .utf8)
            try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: scriptURL.path)
            return NSWorkspace.shared.open(scriptURL)
        } catch {
            BoundedLogger.shared.log("WARN", "Failed to launch Terminal command file: \(error.localizedDescription)")
            return false
        }
    }

    private func installBlackHole() {
        let bhDriverInstalled = FileManager.default.fileExists(atPath: "/Library/Audio/Plug-Ins/HAL/BlackHole2ch.driver")
        if bhDriverInstalled {
            let cmd = "sudo killall -9 coreaudiod && echo '\\n✅ CoreAudio reloaded — BlackHole 2ch is now live! Reopen Teams/Zoom and pick BlackHole 2ch as your Microphone.'"
            if runInTerminal(cmd) {
                showNotice("BlackHole is installed on disk — enter password in Terminal to reload CoreAudio once.", autoClearSeconds: 8.0)
            } else {
                showNotice("Copied 'sudo killall -9 coreaudiod' — run once in Terminal to activate BlackHole 2ch.", autoClearSeconds: 8.0)
            }
            refreshUI()
            return
        }
        let brewPath = ["/opt/homebrew/bin/brew", "/usr/local/bin/brew"].first { FileManager.default.isExecutableFile(atPath: $0) }
        if brewPath != nil {
            let cmd = "brew install blackhole-2ch && sudo killall -9 coreaudiod && echo '\\n✅ BlackHole 2ch installed & live! Return to VanishCam and select BlackHole 2ch as your Microphone in Teams/Zoom.'"
            if runInTerminal(cmd) {
                showNotice("Opened Terminal to install & activate BlackHole 2ch (enter Mac password once, then reopen Teams/Zoom).", autoClearSeconds: 8.0)
            } else {
                showNotice("Copied 'brew install blackhole-2ch && sudo killall -9 coreaudiod' — paste in Terminal once.", autoClearSeconds: 8.0)
            }
        } else if let url = URL(string: "https://existential.audio/blackhole/") {
            NSWorkspace.shared.open(url)
            showNotice("Opened BlackHole 2ch installer page — install the 2ch .pkg once, then reopen VanishCam & Teams.", autoClearSeconds: 8.0)
        }
        refreshUI()
    }

    private func installVoiceAI() {
        let root = projectRoot ?? "~/Vanish-cam"
        let sqRoot = root.replacingOccurrences(of: "'", with: "'\\''")
        let cmd = "cd '\(sqRoot)' && uv sync && uv run vanish-cam-setup --voice-models --speaker-encoder && echo '\\n✅ Live 200ms AI Voice models ready! Return to VanishCam.'"
        if runInTerminal(cmd) {
            showNotice("Opened Terminal to download streaming AI voice models (~98 MB core). Ready in seconds!", autoClearSeconds: 8.0)
        } else {
            showNotice("Copied AI Voice setup command — paste in Terminal once.", autoClearSeconds: 8.0)
        }
        refreshUI()
    }

    private func reloadIdleCustomVoiceClips() {
        let dir = appSupportDir.appendingPathComponent("voices", isDirectory: true)
        guard let urls = try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil) else {
            return
        }
        voiceCustomClips = urls
            .filter { $0.pathExtension.lowercased() == "wav" && !$0.lastPathComponent.hasPrefix(".") }
            .sorted { $0.lastPathComponent < $1.lastPathComponent }
            .map { u in
                let slug = u.deletingPathExtension().lastPathComponent
                let label = slug.replacingOccurrences(of: "_", with: " ").replacingOccurrences(of: "-", with: " ").capitalized
                return CustomVoiceOption(slug: slug, label: String(label.prefix(28)))
            }
    }

    private func ensureMicPermission(_ onGranted: @escaping () -> Void) {
        switch AVCaptureDevice.authorizationStatus(for: .audio) {
        case .authorized:
            onGranted()
        case .notDetermined:
            AVCaptureDevice.requestAccess(for: .audio) { [weak self] granted in
                DispatchQueue.main.async {
                    if granted {
                        onGranted()
                    } else {
                        self?.showNotice("Microphone access denied — enable VanishCam in Privacy & Security → Microphone.", autoClearSeconds: 6.0)
                        self?.refreshUI()
                    }
                }
            }
        default:
            showNotice("Microphone access denied — enable VanishCam in Privacy & Security → Microphone.", autoClearSeconds: 6.0)
            refreshUI()
        }
    }

    private func setVoiceEnabled(_ enabled: Bool) {
        if !enabled {
            voiceEnabled = false
            voiceStarting = false
            voiceReady = false
            voiceMonitor = false
            pendingVoiceEnableAfterStart = false
            pendingVoiceMonitorAfterStart = false
            sendCommand(["cmd": "set_voice_monitor", "enabled": false])
            sendCommand(["cmd": "set_voice_enabled", "enabled": false])
            refreshUI()
            return
        }
        if voiceStarting { return }
        ensureMicPermission { [weak self] in
            guard let self = self else { return }
            self.voiceStarting = true
            if self.isRunning {
                self.sendCommand(["cmd": "set_voice_enabled", "enabled": true])
            } else {
                self.pendingVoiceEnableAfterStart = true
                self.startEngineWithPermissionCheck()
            }
            self.refreshUI()
        }
    }

    private func setVoicePreset(_ preset: String) {
        voicePreset = preset
        if isRunning {
            sendCommand(["cmd": "set_voice_preset", "preset": preset])
        } else {
            persistIdleConfig()
        }
        refreshUI()
    }

    private func setVoicePoofSfx(_ enabled: Bool) {
        voicePoofSfx = enabled
        if isRunning {
            sendCommand(["cmd": "set_voice_poof_sfx", "enabled": enabled])
        } else {
            persistIdleConfig()
        }
        refreshUI()
    }

    private func setVoiceMonitor(_ enabled: Bool) {
        if !enabled {
            voiceMonitor = false
            pendingVoiceMonitorAfterStart = false
            sendCommand(["cmd": "set_voice_monitor", "enabled": false])
            refreshUI()
            return
        }
        ensureMicPermission { [weak self] in
            guard let self = self else { return }
            self.voiceMonitor = true
            if self.isRunning {
                self.sendCommand(["cmd": "set_voice_monitor", "enabled": true])
            } else {
                self.pendingVoiceMonitorAfterStart = true
                self.startEngineWithPermissionCheck()
            }
            self.refreshUI()
        }
    }

    private func setVoiceInput(_ name: String) {
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        voiceInputOverride = trimmed.isEmpty ? nil : trimmed
        voiceInputDevice = voiceInputOverride
        if isRunning {
            sendCommand(["cmd": "set_voice_input", "name": trimmed])
        } else {
            persistIdleConfig()
        }
        refreshUI()
    }

    private func setVoiceOutput(_ name: String) {
        voiceOutputDevice = name
        if isRunning {
            sendCommand(["cmd": "set_voice_output", "name": name])
        } else {
            persistIdleConfig()
        }
        refreshUI()
    }

    private func testVoice() {
        if voiceTesting || voiceRecording || pendingVoiceTestAfterStart || pendingVoiceRecordLabelAfterStart != nil {
            return
        }
        ensureMicPermission { [weak self] in
            guard let self = self else { return }
            if self.isRunning {
                self.sendCommand(["cmd": "test_voice"])
            } else {
                self.pendingVoiceTestAfterStart = true
                self.showNotice("Starting camera for 4s voice test…", autoClearSeconds: 6.0)
                self.startEngineWithPermissionCheck()
                self.refreshUI()
            }
        }
    }

    private func chooseCustomVoiceFile() {
        NSApp.unhide(nil)
        NSRunningApplication.current.activate(options: [.activateAllWindows])
        NSApp.activate()
        let picker = NSOpenPanel()
        picker.title = "Drop a 5–15 Second Voice Clip"
        picker.message = "Pick any local .wav, .mp3, or .m4a clip of someone speaking clearly. Stored privately on this Mac."
        picker.allowsMultipleSelection = false
        picker.canChooseDirectories = false
        picker.allowedContentTypes = [.audio]
        let prevLevel = panelController?.window?.level
        panelController?.window?.level = .normal
        let resp = picker.runModal()
        if let lvl = prevLevel { panelController?.window?.level = lvl }
        guard resp == .OK, let url = picker.url else { return }
        let label = String(url.deletingPathExtension().lastPathComponent.prefix(28))

        if isRunning {
            sendCommand(["cmd": "add_custom_voice", "path": url.path, "label": label])
            return
        }
        // Idle import: run off main thread so UI never stalls; normalize via ffmpeg when available
        let voicesDir = appSupportDir.appendingPathComponent("voices", isDirectory: true)
        let slug = label.lowercased().replacingOccurrences(of: "[^a-z0-9_-]+", with: "_", options: .regularExpression).trimmingCharacters(in: CharacterSet(charactersIn: "_-"))
        let safeSlug = slug.isEmpty ? "custom_voice" : String(slug.prefix(36))
        let dst = voicesDir.appendingPathComponent("\(safeSlug).wav")
        let spkCache = voicesDir.appendingPathComponent("\(safeSlug).spk.npy")
        let ffmpeg = ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"].first { FileManager.default.isExecutableFile(atPath: $0) }
        let isWav = url.pathExtension.lowercased() == "wav"
        guard ffmpeg != nil || isWav else {
            showNotice("Turn On VanishCam or install ffmpeg to import .mp3/.m4a clips.", autoClearSeconds: 5.0)
            refreshUI()
            return
        }
        showNotice("Importing '\(label)'…", autoClearSeconds: 6.0)
        refreshUI()
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard let self = self else { return }
            let fm = FileManager.default
            var importError: String? = nil
            do {
                try fm.createDirectory(at: voicesDir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
                try? fm.removeItem(at: spkCache)
                let sameFile = url.standardizedFileURL == dst.standardizedFileURL
                if let ff = ffmpeg, !sameFile {
                    let p = Process()
                    p.executableURL = URL(fileURLWithPath: ff)
                    p.arguments = ["-y", "-v", "error", "-i", url.path, "-t", "15", "-ac", "1", "-ar", "24000", dst.path]
                    try p.run()
                    p.waitUntilExit()
                    if p.terminationStatus != 0 {
                        importError = "Could not decode audio clip — try a .wav or .mp3 file."
                    }
                } else if !sameFile {
                    if fm.fileExists(atPath: dst.path) { try fm.removeItem(at: dst) }
                    try fm.copyItem(at: url, to: dst)
                }
                if importError == nil {
                    try? fm.setAttributes([.posixPermissions: 0o600], ofItemAtPath: dst.path)
                }
            } catch {
                importError = "Could not import audio clip: \(error.localizedDescription)"
            }
            DispatchQueue.main.async {
                if let err = importError {
                    self.showNotice(err, autoClearSeconds: 5.0)
                } else {
                    self.voicePreset = "custom:\(safeSlug)"
                    self.reloadIdleCustomVoiceClips()
                    self.persistIdleConfig()
                    self.showNotice("Added custom voice: \(label)", autoClearSeconds: 4.0)
                }
                self.refreshUI()
            }
        }
    }

    private func promptRecordCustomVoice() {
        if voiceRecording || voiceTesting || pendingVoiceRecordLabelAfterStart != nil || pendingVoiceTestAfterStart {
            return
        }
        ensureMicPermission { [weak self] in
            guard let self = self else { return }
            NSApp.unhide(nil)
            NSRunningApplication.current.activate(options: [.activateAllWindows])
            NSApp.activate()
            let alert = NSAlert()
            alert.messageText = "Record 8-Second Voice Sample"
            alert.informativeText = "Give this voice a name (e.g., Colleague, Narrator). Recording starts immediately for 8 seconds."
            let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 240, height: 24))
            field.stringValue = "Custom Voice \(self.voiceCustomClips.count + 1)"
            alert.accessoryView = field
            alert.addButton(withTitle: "Record 8s")
            alert.addButton(withTitle: "Cancel")
            let prevLevel = self.panelController?.window?.level
            self.panelController?.window?.level = .normal
            let resp = alert.runModal()
            if let lvl = prevLevel { self.panelController?.window?.level = lvl }
            guard resp == .alertFirstButtonReturn else { return }
            let clean = field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
            let label = clean.isEmpty ? "Custom Voice" : String(clean.prefix(28))
            if self.isRunning {
                self.sendCommand(["cmd": "record_custom_voice", "label": label, "seconds": 8.0])
            } else {
                self.pendingVoiceRecordLabelAfterStart = label
                self.showNotice("Starting camera to record 8s voice sample…", autoClearSeconds: 6.0)
                self.startEngineWithPermissionCheck()
                self.refreshUI()
            }
        }
    }

    private func deleteCustomVoice(_ slug: String) {
        if isRunning {
            sendCommand(["cmd": "delete_custom_voice", "slug": slug])
        } else {
            let file = appSupportDir.appendingPathComponent("voices/\(slug).wav")
            let spk = appSupportDir.appendingPathComponent("voices/\(slug).spk.npy")
            try? FileManager.default.removeItem(at: file)
            try? FileManager.default.removeItem(at: spk)
            if voicePreset == "custom:\(slug)" {
                voicePreset = "narrator"
                persistIdleConfig()
            }
            reloadIdleCustomVoiceClips()
            refreshUI()
        }
    }

    @objc private func captureEmptyRoom() {
        if isStopping { return }
        captureQuitsAfter = false
        if !isRunning {
            pendingCaptureAfterStart = true
            startEngineWithPermissionCheck()
            return
        }
        expectedStop = false
        noticeText = nil
        sendCommand(["cmd": "capture_bg", "delay": 3.0])
        refreshUI()
    }

    @objc private func captureAndTurnOff() {
        guard isRunning else { return }
        expectedStop = true
        captureQuitsAfter = true
        noticeText = nil
        sendCommand(["cmd": "capture_and_quit", "delay": 3.0])
        refreshUI()
    }

    @objc private func toggleVanish() {
        if !isRunning {
            openPanel()
            showNotice("Turn On camera first (or press ⌃⌥O).", autoClearSeconds: 4.0)
            refreshUI()
            return
        }
        noticeText = nil
        sendCommand(["cmd": "toggle_vanish"])
    }

    private func openPanel() {
        let panel = ensurePanelController()
        isPanelOpen = true
        reloadTargetThumbnail()
        if !isRunning { detectIdleVoiceCapabilities() }
        refreshUI()
        panel.show(recenterOnActiveScreen: true)
        if isRunning {
            sendCommand(["cmd": "set_preview", "enabled": true])
        }
    }

    @objc private func togglePanel() {
        if isPanelOpen, let win = panelController?.window, win.isVisible, !win.isMiniaturized {
            // If window is behind another app, bring it forward instead of hiding!
            if !NSApp.isActive || !win.isKeyWindow {
                openPanel()
                return
            }
            isPanelOpen = false
            if voiceMonitor { setVoiceMonitor(false) }
            panelController?.hide()
            sendCommand(["cmd": "set_preview", "enabled": false])
            deleteResidualPreview()
            refreshUI()
        } else {
            openPanel()
        }
    }

    private func findOBSAppURL() -> URL? {
        if let byBundle = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.obsproject.obs-studio") {
            return byBundle
        }
        let candidates = [
            URL(fileURLWithPath: "/Applications/OBS.app"),
            FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Applications/OBS.app"),
        ]
        return candidates.first { FileManager.default.fileExists(atPath: $0.path) }
    }

    @objc private func openCameraExtensions() {
        if #available(macOS 15.0, *) {
            // Jumps directly into Login Items & Extensions (Extensions section) on macOS 15/26
            let targets = [
                "x-apple.systempreferences:com.apple.ExtensionsPreferences?extension-points",
                "x-apple.systempreferences:com.apple.LoginItems-Settings.extension",
            ]
            for raw in targets {
                if let url = URL(string: raw), NSWorkspace.shared.open(url) {
                    return
                }
            }
        } else if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy") {
            NSWorkspace.shared.open(url)
        }
    }

    @objc private func openOBS() {
        if let obsURL = findOBSAppURL() {
            NSWorkspace.shared.openApplication(at: obsURL, configuration: NSWorkspace.OpenConfiguration())
        } else {
            NSApp.unhide(nil)
            NSRunningApplication.current.activate(options: [.activateAllWindows])
            NSApp.activate()
            let alert = NSAlert()
            alert.messageText = "OBS Studio Not Found"
            alert.informativeText = "Install OBS Studio (brew install --cask obs), open it once, then enable OBS Virtual Camera in System Settings → Login Items & Extensions → Camera Extensions."
            alert.runModal()
        }
    }

    @objc private func openLogsFolder() {
        NSWorkspace.shared.open(BoundedLogger.shared.logDir)
    }

    @objc private func quitApp() {
        expectedStop = true
        stopEngineSync()
        deleteResidualPreview()
        NSApp.terminate(nil)
    }

    private func deleteResidualPreview() {
        try? FileManager.default.removeItem(at: previewURL)
    }

    // MARK: - Security & Process Lifecycle

    /// Verifies both the venv symlink and its resolved Python executable are owned by
    /// the current user or root (supports uv, multi-user Homebrew, and Framework Pythons on any Mac)
    /// and are not world-writable.
    private func verifyOwnedExecutable(path: String) -> Bool {
        let me = getuid()
        var lst = stat()
        guard lstat(path, &lst) == 0 else { return false }
        let linkOwnerOK = (lst.st_uid == me || lst.st_uid == 0)
        guard linkOwnerOK else { return false }

        var st = stat()
        guard stat(path, &st) == 0 else { return false }
        let isRegular = (st.st_mode & S_IFMT) == S_IFREG
        let isExec = access(path, X_OK) == 0
        let targetOwnerOK = (st.st_uid == me || st.st_uid == 0)
        let notWorldWritable = (st.st_mode & 0o002) == 0
        return isRegular && isExec && targetOwnerOK && notWorldWritable
    }

    private func clearPendingStartActions() {
        pendingCaptureAfterStart = false
        pendingVoiceEnableAfterStart = false
        pendingVoiceMonitorAfterStart = false
        pendingVoiceTestAfterStart = false
        pendingVoiceRecordLabelAfterStart = nil
        voiceMonitor = false
        voiceStarting = false
    }

    private func startEngineWithPermissionCheck() {
        switch AVCaptureDevice.authorizationStatus(for: .video) {
        case .authorized:
            startEngine()
        case .notDetermined:
            AVCaptureDevice.requestAccess(for: .video) { [weak self] granted in
                DispatchQueue.main.async {
                    guard let self = self else { return }
                    if granted {
                        self.startEngine()
                    } else {
                        self.clearPendingStartActions()
                        self.noticeText = "Camera permission denied — enable VanishCam in System Settings."
                        BoundedLogger.shared.log("WARN", "Camera TCC authorization denied by user.")
                        self.refreshUI()
                    }
                }
            }
        default:
            clearPendingStartActions()
            noticeText = "Camera access denied — enable VanishCam in Privacy & Security → Camera."
            BoundedLogger.shared.log("WARN", "Camera TCC authorization status is denied/restricted.")
            refreshUI()
        }
    }

    private func beginAppNapPrevention() {
        endAppNapPrevention()
        appNapActivity = ProcessInfo.processInfo.beginActivity(
            options: [.userInitiatedAllowingIdleSystemSleep],
            reason: "VanishCam live virtual camera streaming"
        )
    }

    private func endAppNapPrevention() {
        if let token = appNapActivity {
            ProcessInfo.processInfo.endActivity(token)
            appNapActivity = nil
        }
    }

    private func startEngine() {
        guard !isRunning && !isStopping else { return }

        guard let root = projectRoot else {
            clearPendingStartActions()
            noticeText = "App bundle is missing project path — rebuild with build_app.sh."
            BoundedLogger.shared.log("ERROR", "Missing VanishCamProjectRoot in Info.plist.")
            refreshUI()
            return
        }

        let pythonPath = "\(root)/.venv/bin/python"
        guard FileManager.default.fileExists(atPath: pythonPath) else {
            clearPendingStartActions()
            showNotice("Python environment missing — run 'uv sync && uv run vanish-cam-setup' in the repo.")
            BoundedLogger.shared.log("ERROR", "Missing Python binary at \(pythonPath).")
            refreshUI()
            return
        }
        guard verifyOwnedExecutable(path: pythonPath) else {
            clearPendingStartActions()
            showNotice("Python runtime at .venv/bin/python failed security check.")
            BoundedLogger.shared.log("ERROR", "Refused Python binary at \(pythonPath).")
            refreshUI()
            return
        }

        expectedStop = false
        isStopping = false
        captureQuitsAfter = false
        workerGeneration &+= 1
        let gen = workerGeneration

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: pythonPath)
        var args = ["-s", "-u", "-m", "vanish_cam", "--camera", "\(selectedCameraIndex)"]
        if isPanelOpen {
            args.append("--preview")
        }
        proc.arguments = args

        let curEnv = ProcessInfo.processInfo.environment
        var safeEnv: [String: String] = [
            "HOME": FileManager.default.homeDirectoryForCurrentUser.path,
            "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            "PYTHONPATH": "\(root)/src",
            "VANISHCAM_MODELS_DIR": "\(root)/models",
            "PYTHONUNBUFFERED": "1",
        ]
        if let tmpdir = curEnv["TMPDIR"] { safeEnv["TMPDIR"] = tmpdir }
        if let exeDir = Bundle.main.executableURL?.deletingLastPathComponent() {
            let dylib = exeDir.appendingPathComponent("libapple_vision_seg.dylib").path
            if FileManager.default.fileExists(atPath: dylib) {
                safeEnv["VANISHCAM_APPLE_SEG_DYLIB"] = dylib
            }
        }
        proc.environment = safeEnv

        let inPipe = Pipe()
        let outPipe = Pipe()
        let errPipe = Pipe()
        proc.standardInput = inPipe
        proc.standardOutput = outPipe
        proc.standardError = errPipe

        stdoutData.removeAll(keepingCapacity: true)
        stderrData.removeAll(keepingCapacity: true)

        proc.terminationHandler = { [weak self] terminated in
            let code = terminated.terminationStatus
            DispatchQueue.main.async {
                self?.onWorkerTerminated(generation: gen, exitCode: code)
            }
        }

        do {
            try proc.run()
        } catch {
            clearPendingStartActions()
            try? inPipe.fileHandleForWriting.close()
            try? outPipe.fileHandleForReading.close()
            try? errPipe.fileHandleForReading.close()
            noticeText = "Could not start camera engine: \(error.localizedDescription)"
            BoundedLogger.shared.log("ERROR", "Failed to launch worker: \(error.localizedDescription)")
            refreshUI()
            return
        }

        workerProcess = proc
        stdinPipe = inPipe
        stdoutPipe = outPipe
        stderrPipe = errPipe
        engineState = "STARTING"
        noticeText = nil
        beginAppNapPrevention()

        BoundedLogger.shared.log("INFO", "Spawned worker pid=\(proc.processIdentifier) gen=\(gen) cam=\(selectedCameraIndex) bg=\(bgMode)")

        outPipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            if data.isEmpty {
                // Only clear handler on EOF — NEVER close FD concurrently with onWorkerTerminated!
                handle.readabilityHandler = nil
                return
            }
            DispatchQueue.main.async {
                self?.consumeStdout(data, generation: gen)
            }
        }

        errPipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            if data.isEmpty {
                handle.readabilityHandler = nil
                return
            }
            DispatchQueue.main.async {
                self?.consumeStderr(data, generation: gen)
            }
        }

        sendCommand(["cmd": "set_bg_mode", "mode": bgMode])
        sendCommand(["cmd": "set_effect_style", "style": effectStyle])
        sendCommand(["cmd": "set_gesture", "enabled": gestureEnabled])
        sendCommand(["cmd": "set_gesture_mode", "mode": gestureMode])
        sendCommand(["cmd": "set_leave_call", "enabled": leaveCallAfterVanish])
        sendCommand(["cmd": "set_onboarding_done", "done": onboardingDone])
        sendCommand(["cmd": "set_reappear_gesture", "enabled": reappearGestureEnabled])
        sendCommand(["cmd": "set_voice_preset", "preset": voicePreset])
        sendCommand(["cmd": "set_voice_poof_sfx", "enabled": voicePoofSfx])
        if pendingVoiceEnableAfterStart {
            pendingVoiceEnableAfterStart = false
            sendCommand(["cmd": "set_voice_enabled", "enabled": true])
        }
        if pendingVoiceMonitorAfterStart {
            pendingVoiceMonitorAfterStart = false
            voiceStarting = true
            sendCommand(["cmd": "set_voice_monitor", "enabled": true])
        }
        if pendingVoiceTestAfterStart {
            pendingVoiceTestAfterStart = false
            sendCommand(["cmd": "test_voice"])
        }
        if let recLabel = pendingVoiceRecordLabelAfterStart {
            pendingVoiceRecordLabelAfterStart = nil
            sendCommand(["cmd": "record_custom_voice", "label": recLabel, "seconds": 8.0])
        }
        if pendingCaptureAfterStart {
            pendingCaptureAfterStart = false
            sendCommand(["cmd": "capture_bg", "delay": 3.0])
        }
        refreshUI()
    }

    private func stopEngine() {
        guard let proc = workerProcess else { return }
        expectedStop = true
        isStopping = true
        unexpectedCrashCount = 0
        let gen = workerGeneration
        let pid = proc.processIdentifier

        sendCommand(["cmd": "quit"])
        if let fh = stdinPipe?.fileHandleForWriting {
            try? fh.close()
        }
        stdinPipe = nil
        refreshUI()

        DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) { [weak self] in
            guard let self = self, self.workerGeneration == gen, proc.isRunning else { return }
            BoundedLogger.shared.log("WARN", "Worker pid=\(pid) still alive after quit; sending SIGTERM.")
            proc.terminate()
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { [weak self] in
            guard let self = self, self.workerGeneration == gen, proc.isRunning else { return }
            BoundedLogger.shared.log("ERROR", "Worker pid=\(pid) ignored SIGTERM; escalating to SIGKILL.")
            kill(pid, SIGKILL)
        }
    }

    private func stopEngineSync() {
        expectedStop = true
        isStopping = true
        guard let proc = workerProcess else {
            endAppNapPrevention()
            return
        }
        let pid = proc.processIdentifier
        if proc.isRunning {
            sendCommand(["cmd": "quit"])
            if let fh = stdinPipe?.fileHandleForWriting {
                try? fh.close()
            }
            stdinPipe = nil

            let termDeadline = Date().addingTimeInterval(0.5)
            while proc.isRunning && Date() < termDeadline {
                Thread.sleep(forTimeInterval: 0.025)
            }
            if proc.isRunning {
                proc.terminate()
                let killDeadline = Date().addingTimeInterval(0.35)
                while proc.isRunning && Date() < killDeadline {
                    Thread.sleep(forTimeInterval: 0.025)
                }
                if proc.isRunning {
                    kill(pid, SIGKILL)
                }
            }
        }
        cleanupProcessHandles()
    }

    private func cleanupProcessHandles() {
        if let outH = stdoutPipe?.fileHandleForReading {
            outH.readabilityHandler = nil
            try? outH.close()
        }
        if let errH = stderrPipe?.fileHandleForReading {
            errH.readabilityHandler = nil
            try? errH.close()
        }
        if let inH = stdinPipe?.fileHandleForWriting {
            try? inH.close()
        }
        stdinPipe = nil
        stdoutPipe = nil
        stderrPipe = nil
        workerProcess = nil
        endAppNapPrevention()
    }

    private func onWorkerTerminated(generation: UInt64, exitCode: Int32) {
        guard generation == workerGeneration else { return }

        // Drain any remaining buffered bytes safely (try? readToEnd avoids ObjC NSFileHandleOperationException)
        if let outH = stdoutPipe?.fileHandleForReading {
            outH.readabilityHandler = nil
            if let tail = try? outH.readToEnd(), !tail.isEmpty {
                consumeStdout(tail, generation: generation)
            }
        }
        if let errH = stderrPipe?.fileHandleForReading {
            errH.readabilityHandler = nil
            if let errTail = try? errH.readToEnd(), !errTail.isEmpty {
                consumeStderr(errTail, generation: generation)
            }
        }

        // Advance generation immediately so any already-queued main-thread stdout chunks are ignored!
        workerGeneration &+= 1
        let postExitGen = workerGeneration

        BoundedLogger.shared.log("INFO", "Worker exited gen=\(generation) code=\(exitCode) expected=\(expectedStop)")

        cleanupProcessHandles()
        deleteResidualPreview()
        try? FileManager.default.removeItem(at: targetThumbURL)
        isStopping = false
        captureQuitsAfter = false
        clearPendingStartActions()
        engineState = "OFF"
        vcamReady = false
        voiceEnabled = false
        voiceStarting = false
        voiceReady = false
        voiceMonitor = false
        voiceAiLoading = false
        voiceTesting = false
        voiceRecording = false
        voiceError = nil
        voiceWarning = nil
        voiceInLevel = 0
        voiceOutLevel = 0
        currentFPS = 0
        currentCountdown = 0
        currentNamasteProgress = 0

        if !expectedStop && exitCode != 0 && unexpectedCrashCount < 3 {
            unexpectedCrashCount += 1
            showNotice("Camera engine hiccuped — recovering (\(unexpectedCrashCount)/3)…", autoClearSeconds: 4.0)
            BoundedLogger.shared.log("WARN", "Scheduling auto-recovery attempt \(unexpectedCrashCount)/3")
            refreshUI()
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) { [weak self] in
                guard let self = self, !self.expectedStop, self.workerGeneration == postExitGen else { return }
                self.startEngine()
            }
            return
        }

        if !expectedStop && exitCode != 0 && unexpectedCrashCount >= 3 {
            showNotice("Camera engine stopped (code \(exitCode)). Open Settings → Logs to inspect.")
        } else if expectedStop {
            unexpectedCrashCount = 0
        }
        reloadTargetThumbnail()
        refreshUI()
    }

    private func sendCommand(_ dict: [String: Any]) {
        guard let proc = workerProcess, proc.isRunning, let handle = stdinPipe?.fileHandleForWriting else { return }
        guard let data = try? JSONSerialization.data(withJSONObject: dict),
              var line = String(data: data, encoding: .utf8) else { return }
        line.append("\n")
        if let bytes = line.data(using: .utf8) {
            try? handle.write(contentsOf: bytes)
        }
    }

    private func consumeStdout(_ chunk: Data, generation: UInt64) {
        guard generation == workerGeneration else { return }
        stdoutData.append(chunk)
        if stdoutData.count > 65536 {
            stdoutData.removeAll(keepingCapacity: true)
            return
        }
        let nl: UInt8 = 0x0A
        let prefix = "@@VANISH@@ "
        while let idx = stdoutData.firstIndex(of: nl) {
            let lineData = stdoutData.subdata(in: stdoutData.startIndex..<idx)
            stdoutData.removeSubrange(stdoutData.startIndex...idx)
            guard let line = String(data: lineData, encoding: .utf8),
                  line.hasPrefix(prefix) else { continue }
            let jsonStr = String(line.dropFirst(prefix.count))
            guard let data = jsonStr.data(using: .utf8),
                  let evt = try? JSONDecoder().decode(EngineStatus.self, from: data) else { continue }
            handleEvent(evt)
        }
    }

    private func consumeStderr(_ chunk: Data, generation: UInt64) {
        guard generation == workerGeneration else { return }
        stderrData.append(chunk)
        if stderrData.count > 32768 {
            stderrData.removeAll(keepingCapacity: true)
            return
        }
        let nl: UInt8 = 0x0A
        while let idx = stderrData.firstIndex(of: nl) {
            let lineData = stderrData.subdata(in: stderrData.startIndex..<idx)
            stderrData.removeSubrange(stderrData.startIndex...idx)
            if let line = String(data: lineData, encoding: .utf8) {
                if line.hasPrefix("INFO: [") || line.hasPrefix("WARNING: [model_load") {
                    continue
                }
                BoundedLogger.shared.log("WORKER", line)
            }
        }
    }

    private func handleEvent(_ evt: EngineStatus) {
        switch evt.type {
        case "status":
            let prevState = engineState
            if let s = evt.state { engineState = s }
            if let m = evt.bg_mode { bgMode = m }
            if let es = evt.effect_style { effectStyle = es }
            if let gm = evt.gesture_mode { gestureMode = gm }
            if let ob = evt.onboarding_done { onboardingDone = ob }
            if let lc = evt.leave_call_after_vanish { leaveCallAfterVanish = lc }
            if let lbl = evt.virtual_bg_label { virtualBgLabel = lbl }
            if let b = evt.has_bg { hasBackground = b }
            if let rb = evt.has_room_bg { hasRoomBackground = rb }
            if let vr = evt.vcam_ready { vcamReady = vr }
            vcamDevice = evt.vcam_device
            vcamError = evt.vcam_error
            if let g = evt.gesture_enabled { gestureEnabled = g }
            if let rg = evt.reappear_gesture { reappearGestureEnabled = rg }
            if let ci = evt.camera_index { selectedCameraIndex = ci }
            if let c = evt.countdown { currentCountdown = c.isFinite ? c : 0 }
            if let np = evt.namaste_progress { currentNamasteProgress = np.isFinite ? np : 0 }
            if let ns = evt.namaste_source { currentNamasteSource = ns }
            if let hc = evt.hands_count { currentHandsCount = hc }
            if let ve = evt.voice_enabled { voiceEnabled = ve }
            if let vs = evt.voice_starting { voiceStarting = vs }
            if let vr = evt.voice_ready { voiceReady = vr }
            if let vp = evt.voice_preset { voicePreset = vp }
            if let ps = evt.voice_poof_sfx { voicePoofSfx = ps }
            if let vm = evt.voice_monitor {
                if vm || (!voiceStarting && !pendingVoiceMonitorAfterStart) {
                    voiceMonitor = vm
                }
            }
            if evt.voice_preset != nil {
                voiceInputDevice = evt.voice_input_device
                voiceOutputDevice = evt.voice_output_device
            }
            if let vh = evt.voice_has_virtual_mic { voiceHasVirtualMic = vh }
            if let va = evt.voice_ai_available { voiceAiAvailable = va }
            if let vl = evt.voice_ai_loading { voiceAiLoading = vl }
            if let vt = evt.voice_testing { voiceTesting = vt }
            if let vrec = evt.voice_recording { voiceRecording = vrec }
            voiceError = evt.voice_error
            voiceWarning = evt.voice_warning
            if let il = evt.voice_in_level { voiceInLevel = il.isFinite ? max(0, min(1, il)) : 0 }
            if let ol = evt.voice_out_level { voiceOutLevel = ol.isFinite ? max(0, min(1, ol)) : 0 }
            if let clips = evt.voice_custom_clips { voiceCustomClips = clips }
            if let ins = evt.voice_inputs { voiceInputs = ins }
            if let outs = evt.voice_outputs { voiceOutputs = outs }
            if let f = evt.fps {
                currentFPS = f.isFinite ? f : 0
                if currentFPS > 5 { unexpectedCrashCount = 0 }
            }
            if let rev = evt.bg_revision, rev != lastBgRevision {
                lastBgRevision = rev
                reloadTargetThumbnail()
            }
            // Opt-in Auto-Leave Call: fires ONLY on VANISHING -> VANISHED edge, never during onboarding!
            if prevState == "VANISHING" && engineState == "VANISHED" && leaveCallAfterVanish && !panelVM.showOnboarding {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { [weak self] in
                    guard let self = self, self.engineState == "VANISHED", self.leaveCallAfterVanish, !self.panelVM.showOnboarding else { return }
                    CallLeaver.leaveActiveCall { msg in
                        if let msg = msg {
                            DispatchQueue.main.async {
                                self.showNotice(msg, autoClearSeconds: 4.5)
                                self.refreshUI()
                            }
                        }
                    }
                }
            }
            refreshUI()
        case "notice":
            if let msg = evt.message {
                let isInfo = (evt.level ?? "info") == "info"
                showNotice(msg, autoClearSeconds: isInfo ? 4.0 : nil)
                BoundedLogger.shared.log("NOTICE", msg)
            }
            refreshUI()
        case "fatal":
            expectedStop = true
            let msg = evt.message ?? "Engine stopped"
            showNotice(msg)
            BoundedLogger.shared.log("FATAL", msg)
            refreshUI()
        default:
            break
        }
    }
}

// MARK: - Main Entry

signal(SIGPIPE, SIG_IGN)

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.run()
