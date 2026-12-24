import Foundation
import Darwin

typealias Dict = [String: Any]
typealias Answer = (Dict) -> Void

/// A single owner on the main thread. Only byte I/O happens off the main thread.
final class CoreClient {
    private let writes = DispatchQueue(label: "ai.openintp.write")
    private var process: Process?
    private var input: FileHandle?
    private var sequence = 0
    private var pending: [Int: Answer] = [:]
    var onFailure: ((String) -> Void)?
    private(set) var quitting = false

    func start(data: URL) throws {
        signal(SIGPIPE, SIG_IGN)
        let resources = Bundle.main.resourceURL!
        let core = resources.appendingPathComponent("Core")
        let child = Process()
        child.executableURL = resources.appendingPathComponent("runtime/bin/python3")
        child.arguments = ["-I", "-B", "-u", core.appendingPathComponent("desktop.py").path, "--data", data.path]
        child.environment = [
            "PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8",
            "HOME": NSHomeDirectory(), "USER": NSUserName(),
            "TMPDIR": NSTemporaryDirectory()
        ]
        child.currentDirectoryURL = core
        let stdin = Pipe(), stdout = Pipe()
        child.standardInput = stdin
        child.standardOutput = stdout
        child.standardError = FileHandle.standardError
        let read = stdout.fileHandleForReading
        child.terminationHandler = { [weak self] task in
            DispatchQueue.main.async {
                guard let self = self, self.process === task else { return }
                self.process = nil
                self.input = nil
                let callbacks = self.pending.values
                self.pending.removeAll()
                let message = task.terminationStatus == 73
                    ? "另一个 openINTP 正在使用这个资料库。请先退出另一个窗口所属的应用。"
                    : "研究进程已中断。已保存的记录仍在这台 Mac 上。"
                callbacks.forEach { $0(["error": message]) }
                if !self.quitting { self.onFailure?(message) }
            }
        }
        try child.run()
        process = child
        input = stdin.fileHandleForWriting
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            var buffer = Data()
            while true {
                let chunk = read.availableData
                if chunk.isEmpty { break }
                buffer.append(chunk)
                while let end = buffer.firstIndex(of: 10) {
                    let data = buffer[..<end]
                    buffer.removeSubrange(...end)
                    guard let packet = try? JSONSerialization.jsonObject(with: data) as? Dict,
                          let id = packet["rid"] as? Int,
                          let result = packet["result"] as? Dict else { continue }
                    DispatchQueue.main.async { [weak self] in self?.pending.removeValue(forKey: id)?(result) }
                }
            }
        }
    }

    func send(_ request: Dict, _ done: @escaping Answer = { _ in }) {
        guard let pipe = input, !quitting else { done(["error": "正在连接本机研究进程。"]); return }
        sequence += 1
        let id = sequence
        var req = request
        req["rid"] = id
        guard var packet = try? JSONSerialization.data(withJSONObject: req) else {
            done(["error": "无法识别输入的内容"]); return
        }
        packet.append(10)
        pending[id] = done
        writes.async { [weak self, packet] in
            do { try pipe.write(contentsOf: packet) }
            catch {
                DispatchQueue.main.async { [weak self] in
                    self?.pending.removeValue(forKey: id)?(["error":"无法写入，研究进程已中断。"])
                }
            }
        }
    }

    func stop() {
        quitting = true
        if let pipe = input {
            writes.sync { try? pipe.close() }
        }
        input = nil
    }
}
