import Foundation

/// Talks to the teleprompter server (see server/server.py).
/// Untested on a device: written against the server's HTTP contract, not yet built in Xcode.
struct PrompterState: Decodable {
    struct Video: Decodable { let index: Int; let of: Int; let title: String }
    struct Section: Decodable { let index: Int; let of: Int; let kind: String; let label: String; let text: String }
    /// The display page of the section the cursor is on. The server cuts the pages; `next` and
    /// `back` turn them before changing section (docs/protocol.md).
    struct Page: Decodable { let index: Int; let of: Int; let lines: [String] }
    let client: String
    let video: Video
    let section: Section
    let page: Page
    let repeats: Int
    let atEnd: Bool

    enum CodingKeys: String, CodingKey {
        case client, video, section, page, repeats
        case atEnd = "at_end"
    }
}

enum PrompterCommand: String {
    case next, back, `repeat`, first
    case nextVideo = "next_video"
    case prevVideo = "prev_video"
}

struct PrompterClient {
    let baseURL: URL
    let token: String  // read from the Keychain in the real app, never hard-coded

    func send(_ command: PrompterCommand) async throws -> PrompterState {
        var request = URLRequest(url: baseURL.appendingPathComponent("cmd/\(command.rawValue)"))
        request.httpMethod = "POST"
        return try await run(request)
    }

    func state() async throws -> PrompterState {
        try await run(URLRequest(url: baseURL.appendingPathComponent("state")))
    }

    private func run(_ request: URLRequest) async throws -> PrompterState {
        var request = request
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.timeoutInterval = 5
        let (data, response) = try await URLSession.shared.data(for: request)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw URLError(.badServerResponse) }
        return try JSONDecoder().decode(PrompterState.self, from: data)
    }
}
