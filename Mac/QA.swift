#if QA
import AppKit
import WebKit

/// Call once from didFinish in the isolated test build.
func runQA(web: WKWebView, window: NSWindow, folder: URL) {
    Task { @MainActor in
        let runner = DesktopQA(web: web, window: window, folder: folder)
        await runner.run()
        withExtendedLifetime(runner) {}
    }
}

@MainActor
private final class DesktopQA {
    enum Scenario: String { case sample, own, reopen, background }
    enum Failure: Error { case scenario, timeout, script, assertion, snapshot }
    private let web: WKWebView
    private let window: NSWindow
    private let folder: URL
    private let scenario = Scenario(rawValue: ProcessInfo.processInfo.environment["OI_CASE"] ?? "")
    private var prefix: String { scenario == .reopen ? "reopen-" : "" }
    private let started = ProcessInfo.processInfo.systemUptime
    private var finished = false
    private var lines: [String] = []

    init(web: WKWebView, window: NSWindow, folder: URL) {
        self.web = web
        self.window = window
        self.folder = folder
    }

    // Only fixed step names and timings are written. Never log the page, model output or native errors.
    private func log(_ step: String) {
        let elapsed = ProcessInfo.processInfo.systemUptime - started
        lines.append(String(format: "%6.1fs  ", elapsed) + step)
        try? (lines.joined(separator: "\n") + "\n")
            .write(to: folder.appendingPathComponent(prefix + "log.txt"), atomically: true, encoding: .utf8)
    }

    private func finish(_ passed: Bool) {
        guard !finished else { return }
        finished = true
        let result = passed ? "PASS" : "FAIL"
        log(result)
        try? (result + "\n").write(to: folder.appendingPathComponent(prefix + "result.txt"),
                                   atomically: true, encoding: .utf8)
        NSApp.terminate(nil)
    }

    private func evaluate(_ body: String) async throws -> Bool {
        let js = """
        (() => {
          const q = s => document.querySelector(s);
          const visible = s => {
            const e = q(s);
            return !!e && e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
          };
          \(body)
        })()
        """
        do {
            guard let answer = try await web.evaluateJavaScript(js) as? Bool else {
                throw Failure.script
            }
            return answer
        } catch {
            throw Failure.script
        }
    }

    private func waitUntil(_ name: String, _ condition: String, timeout: Double = 20) async throws {
        log("wait " + name)
        let stop = ProcessInfo.processInfo.systemUptime + timeout
        repeat {
            if try await evaluate("return Boolean(\(condition));") {
                log("ok " + name)
                return
            }
            try await Task.sleep(nanoseconds: 200_000_000)
        } while ProcessInfo.processInfo.systemUptime < stop
        throw Failure.timeout
    }

    // Callers supply only fixed selectors. The final notification opt-in is never a valid target.
    private func click(_ selector: String) async throws {
        guard try await evaluate("""
            const s = '\(selector)', b = q(s);
            if (!visible(s) || b.disabled) return false;
            if (b.id === 'guide-next' && q('#guide').dataset.step !== '1') return false;
            if (b.id === 'research-notify' || b.dataset.op === 'settings') return false;
            b.click();
            return true;
            """) else { throw Failure.assertion }
        log("click " + selector)
    }

    private func screenshot(_ number: String) async throws {
        try await Task.sleep(nanoseconds: 320_000_000)
        window.displayIfNeeded()
        let config = WKSnapshotConfiguration()
        config.rect = web.bounds
        config.afterScreenUpdates = true
        let image = try await web.takeSnapshot(configuration: config)
        guard let tiff = image.tiffRepresentation,
              let bitmap = NSBitmapImageRep(data: tiff),
              let png = bitmap.representation(using: .png, properties: [:])
        else { throw Failure.snapshot }
        try png.write(to: folder.appendingPathComponent(number + ".png"), options: .atomic)
        log("snapshot " + number)
    }

    private func checkPersonalOnly() async throws {
        guard try await evaluate("""
            const oldControls = '[data-space="demo"], [data-op="guide-sample"], [data-op="guide-own"], ' +
                '#guide-paths, #guide-simulation, #guide-suggestions, .suggestions, [data-op="suggestion"]';
            const oldLabels = /示例研究|示例问题|推荐案例|先看一次排队模拟|也可以试试/;
            const chrome = Array.from(document.querySelectorAll('header, aside, dialog[open]'));
            return !Array.from(document.querySelectorAll(oldControls)).some(e => e.getClientRects().length > 0)
                && !chrome.some(e => oldLabels.test(e.innerText));
            """) else { throw Failure.assertion }
        log("no demo workspace or suggested cases")
    }

    private func welcome() async throws {
        try await waitUntil("welcome", """
            visible('#guide[open][data-step="1"]') && visible('#guide-question') &&
            !q('#guide-question').value && visible('#guide-next') && visible('#guide-skip')
            """)
        try await checkPersonalOnly()
    }

    private func workbench() async throws {
        try await waitUntil("research workspace", """
            !busy && !q('#guide').open && visible('#content .topic-head h1') &&
            visible('#research-tab[aria-pressed="true"]') && visible('#help') &&
            !q('#jobs').disabled && !visible('#connection')
            """)
        try await checkPersonalOnly()
    }

    private enum Question: String {
        case first = "为什么同一段路，去程常常感觉比回程更长？"
        case followUp = "为什么课堂上听懂了一道题，换一种问法就不会做了？"
    }

    private func startQuestion(_ question: Question, capture: Bool) async throws {
        try await welcome()
        if capture { try await screenshot("01") }
        guard try await evaluate("""
            const field = q('#guide-question');
            field.focus();
            field.value = '\(question.rawValue)';
            field.dispatchEvent(new Event('input', { bubbles: true }));
            return field.value.length > 0;
            """) else { throw Failure.assertion }
        log("entered personal question")
        if capture { try await screenshot("02") }
        try await click("#guide-next")
        try await waitUntil("notification choice", """
            visible('#guide[open][data-step="2"]') && visible('#guide-later') &&
            visible('#guide-next') && visible('#guide-back') && !visible('#guide-question') &&
            q('#guide-summary strong')?.textContent === '\(question.rawValue)'
            """)
        try await checkPersonalOnly()
        if capture { try await screenshot("03") }
        try await click("#guide-later")
        try await workbench()
        try await waitUntil("onboarding saved without alerts", """
            typeof state !== 'undefined' && state?.desktop?.onboarded === true &&
            state.research.notify === false && q('#research-notify').getAttribute('aria-checked') === 'false'
            """)
        try await waitUntil("one personal question selected and started", """
            !busy && current()?.kind === 'question' && current().question_id != null &&
            state.questions.filter(item => item.text === '\(question.rawValue)').length === 1 &&
            state.questions.some(item => item.id === current().question_id &&
              item.text === '\(question.rawValue)') &&
            state.research.threads.filter(t => t.question_id === current().question_id).length === 1 &&
            visible('#content .dispatch') &&
            (state.research.busy || current().posts.some(p => p.kind === 'hypothesis' && p.result?.trim()))
            """)
        if capture { try await screenshot("04") }
    }

    private func own() async throws {
        try await startQuestion(.followUp, capture: false)
        let deadline = ProcessInfo.processInfo.systemUptime + 140
        try await waitUntil("model result displayed", """
            current()?.kind === 'question' && visible('#content .dispatch .result') && !busy &&
            visible('#reply-text') && !q('#reply-submit').disabled &&
            current().posts.some(p => p.kind === 'hypothesis' && p.result?.trim() &&
              q('#content .dispatch .result').textContent === p.result)
            """, timeout: deadline - ProcessInfo.processInfo.systemUptime)
        guard try await evaluate("""
            const field = q('#reply-text');
            field.focus();
            field.value = '如果只能改一个条件，怎样检验刚才的解释？';
            field.dispatchEvent(new Event('input', { bubbles: true }));
            return field.value.length > 0;
            """) else { throw Failure.assertion }
        try await click("#reply-submit")
        try await waitUntil("follow-up reply displayed", """
            current()?.kind === 'question' && visible('#content .dispatch .result') &&
            current().posts[0]?.kind === 'reply' && current().posts[0].result?.trim() &&
            !!current().posts[0].input_hash &&
            current().posts[0].result === q('#content .dispatch .result').textContent &&
            current().posts.some(p => p.kind === 'user' &&
              p.result === '如果只能改一个条件，怎样检验刚才的解释？')
            """, timeout: deadline - ProcessInfo.processInfo.systemUptime)
    }

    private func reopen() async throws {
        try await workbench()
        guard try await evaluate("return state?.desktop?.onboarded === true && !q('#guide').open;")
        else { throw Failure.assertion }
        log("previous onboarding retained")
        try await click("#help")
        try await welcome()
        try await click("#guide-skip")
        try await workbench()
        try await click("#quick")
        try await waitUntil("empty quick question", "visible('#modal[open] #text') && !q('#text').value")
        try await checkPersonalOnly()
        try await click("#modal [data-op=\"cancel\"]")
        try await waitUntil("quick question closed", "!q('#modal').open")
    }

    func run() async {
        do {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            guard let scenario = scenario
            else { throw Failure.scenario }
            log("start " + scenario.rawValue)
            // Also bound hangs in WebKit snapshot or script completion handlers.
            DispatchQueue.main.asyncAfter(deadline: .now() + 245) { [weak self] in
                guard let self = self, !self.finished else { return }
                self.log("watchdog timeout")
                self.finish(false)
            }
            if !window.isVisible { window.makeKeyAndOrderFront(nil) }
            switch scenario {
            case .background:
                try await welcome()
                try await click("#guide-skip")
                try await workbench()
                try await waitUntil("first automatic result without input", """
                    state.desktop.onboarded && state.research.enabled && !state.research.notify &&
                    state.questions.length === 0 &&
                    state.research.threads.find(t => t.kind === 'simulation')?.posts
                        .filter(p => p.kind === 'simulation' && p.result?.trim()).length === 1
                    """, timeout: 45)
                guard let app = NSApp.delegate as? DesktopApp, app.statusItem.menu != nil,
                      !app.panel.isVisible
                else { throw Failure.assertion }
                window.performClose(nil)
                guard !window.isVisible else { throw Failure.assertion }
                log("main window closed, no manual advance")
                try await Task.sleep(nanoseconds: 98_000_000_000)
                guard !window.isVisible else { throw Failure.assertion }
                app.present()
                try await waitUntil("second scheduled result after closing", """
                    state.research.threads.some(t => t.kind === 'simulation' &&
                        t.posts.filter(p => p.kind === 'simulation' && p.result?.trim()).length === 2 &&
                        new Set(t.posts.filter(p => p.kind === 'simulation').map(p => p.key)).size === 2)
                    """,timeout:30)
                try await checkPersonalOnly()
                try await screenshot("05")
                app.quickQuestion()
                guard app.panel.isVisible else { throw Failure.assertion }
                app.panel.orderOut(nil)
                log("native question panel shown and dismissed")
            case .sample: try await startQuestion(.first, capture: true)
            case .own: try await own()
            case .reopen: try await reopen()
            }
            finish(true)
        } catch let reason as Failure {
            log("failed " + String(describing: reason))
            finish(false)
        } catch {
            log("failed capture or file operation")
            finish(false)
        }
    }
}
#endif
