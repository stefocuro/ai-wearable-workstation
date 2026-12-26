import SwiftUI

/// One screen, usable without looking: the whole face is "next",
/// Double Tap triggers the primary action, the crown changes video.
/// Untested on a device.
struct ContentView: View {
    let client: PrompterClient
    @State private var state: PrompterState?
    @State private var failed = false
    @State private var crown = 0.0
    /// The last request started. Each new one waits for it, so requests reach the server in the
    /// order they were made and answers are applied in that same order: a slow answer (or the
    /// first load) can never overwrite the result of a later tap.
    @State private var last: Task<Void, Never>?

    var body: some View {
        VStack(spacing: 6) {
            Text(state?.section.label ?? "—").font(.title2).bold()
            Text(state.map { "\($0.video.index)/\($0.video.of) · \($0.video.title)" } ?? "")
                .font(.footnote).lineLimit(1)
            if let page = state?.page, page.of > 1 {
                Text("page \(page.index)/\(page.of)").font(.footnote)
            }
            if failed { Text("No connection").font(.footnote).foregroundStyle(.red) }
            HStack {
                Button("Back") { run(.back) }
                Button("Repeat") { run(.repeat) }
            }
            Button("Next") { run(.next) }
                .handGestureShortcut(.primaryAction)  // Double Tap, watchOS 11+
        }
        .focusable()
        .digitalCrownRotation($crown, from: -1, through: 1, by: 1, sensitivity: .low)
        .onChange(of: crown) { _, value in
            if value >= 1 { run(.nextVideo) } else if value <= -1 { run(.prevVideo) }
            crown = 0
        }
        .onAppear { enqueue { try await client.state() } }
    }

    private func run(_ command: PrompterCommand) {
        enqueue { try await client.send(command) }
    }

    private func enqueue(_ call: @escaping () async throws -> PrompterState) {
        let previous = last
        last = Task {
            await previous?.value
            do { state = try await call(); failed = false } catch { failed = true }
        }
    }
}
