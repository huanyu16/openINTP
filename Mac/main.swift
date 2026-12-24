import AppKit
import WebKit
import UserNotifications

final class DesktopApp: NSObject, NSApplicationDelegate, NSWindowDelegate {
    let core = CoreClient()
    let notifications = UNUserNotificationCenter.current()
    let index = Bundle.main.resourceURL!.appendingPathComponent("Core/static/index.html")
    let shortcut = Shortcut()
    var window: NSWindow!
    var web: WKWebView!
    var panel: QuestionPanel!
    var statusItem: NSStatusItem!
    let topicItem = NSMenuItem()
    let unreadItem = NSMenuItem()
    let pauseItem = NSMenuItem()
    var permission = "notDetermined"
    var timer: Timer?
    var loaded = false
    var pendingScript: String?
    var pendingNotice = false
    var openingNotifications = false
    var latest: Int?
    var active: Int?
    var researchEnabled = true
    var folder: URL {
        #if QA
        return URL(fileURLWithPath: ProcessInfo.processInfo.environment["OI_FOLDER"]!,isDirectory: true)
        #else
        return FileManager.default.urls(for:.applicationSupportDirectory,in:.userDomainMask)[0].appendingPathComponent("openINTP", isDirectory:true)
        #endif
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        notifications.delegate = self
        installMenus()
        setupWindow()
        panel = QuestionPanel()
        panel.onQuestion = { [weak self] text, finish in
            self?.core.send(["op":"action","body":["action":"quick","space":"personal","text":text]]) { answer in
                guard let id = answer["id"] as? Int else {
                    finish(answer["error"] as? String ?? "未能保存，请重试。")
                    return
                }
                finish(nil)
                self?.showThread(id)
            }
        }
        core.onFailure = { [weak self] message in self?.failed(message) }
        refreshPermission()
        startCore()
        timer = Timer.scheduledTimer(withTimeInterval: 12, repeats: true) { [weak self] _ in self?.poll() }
        timer?.tolerance = 3
        present()
    }

    func startCore() {
        do {
            try FileManager.default.createDirectory(at: folder,withIntermediateDirectories:true,attributes:[.posixPermissions:0o700])
            try core.start(data:folder)
            web.loadFileURL(index,allowingReadAccessTo:index.deletingLastPathComponent())
            poll()
        } catch {
            DispatchQueue.main.async { self.failed("无法打开研究资料库或内置环境。请检查磁盘空间与应用包完整性。") }
        }
    }
    func failed(_ message:String) {
        let alert = NSAlert()
        alert.messageText = "openINTP 需要重新连接"
        alert.informativeText = message
        alert.addButton(withTitle:"重新连接")
        alert.addButton(withTitle:"退出")
        present()
        if alert.runModal() == .alertFirstButtonReturn { startCore() }
        else { NSApp.terminate(nil) }
    }

    func setupWindow() {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        config.userContentController.addScriptMessageHandler(self,contentWorld:.page,name:"app")
        web = WKWebView(frame: .zero, configuration:config)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.appearance = NSAppearance(named:.aqua)
        let screen = NSScreen.main?.visibleFrame.size ?? NSSize(width:1260,height:860)
        let size = NSSize(width:min(screen.width-38,1190),height:min(screen.height-58,785))
        window = NSWindow(contentRect: NSRect(origin:.zero,size:size),
                          styleMask:[.titled,.closable,.miniaturizable,.resizable],
                          backing:.buffered,defer:false)
        window.title = "openINTP"
        window.minSize = NSSize(width:940,height:620)
        window.isReleasedWhenClosed = false
        window.delegate = self
        window.contentView = web
        window.center()
        #if !QA
        window.setFrameAutosaveName("ResearchWindow")
        #endif
    }
    func applicationDidBecomeActive(_ notification: Notification) {
        refreshPermission()
        if loaded { poll() }
    }
    func applicationShouldHandleReopen(_ sender:NSApplication,hasVisibleWindows flag:Bool) -> Bool {
        present()
        return true
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender:NSApplication) -> Bool { false }
    func applicationWillTerminate(_ notification:Notification) {
        timer?.invalidate()
        core.stop()
    }
    func application(_ application:NSApplication,open urls:[URL]) {
        for url in urls where url.scheme=="openintp" && url.host=="thread" {
            if let id=Int(url.lastPathComponent), id>0 { showThread(id); break }
        }
    }
    @objc func present() {
        guard let window else { return }
        NSApp.activate(ignoringOtherApps:true)
        if window.isMiniaturized { window.deminiaturize(nil) }
        window.makeKeyAndOrderFront(nil)
        if loaded { web.evaluateJavaScript("void window.openINTPRefresh?.()") }
    }
    func runScript(_ value:String) {
        present()
        if loaded { web.evaluateJavaScript("void " + value) }
        else { pendingScript = value }
    }
    @objc func quickQuestion() { panel?.present() }
    @objc func newRecord() { runScript("window.openINTPNew()") }
    @objc func home() { runScript("window.openINTPHome()") }
    @objc func guide() { runScript("window.openINTPGuide()") }
    @objc func showLatest() { if let id = latest { showThread(id) } else { home() } }
    @objc func showTopic() { if let id = active { showThread(id) } else { home() } }
    func showThread(_ id:Int) { runScript("window.openINTPThread(\(id))") }
    @objc func toggleResearch() {
        let body:Dict=["space":"personal","action":"research","command":"enabled","value":!researchEnabled]
        core.send(["op":"action","body":body]) { _ in
            self.poll()
            self.web.evaluateJavaScript("void window.openINTPRefresh?.()")
        }
    }

    func installMenus() {
        let bar=NSMenu()
        func menu(_ title:String) -> NSMenu {
            let sub=NSMenu(title:title)
            let item=NSMenuItem()
            item.submenu=sub
            bar.addItem(item)
            return sub
        }
        @discardableResult
        func item(_ menu:NSMenu,_ title:String,_ selector:Selector,_ key:String="", target:AnyObject?=nil) -> NSMenuItem {
            let i=menu.addItem(withTitle:title,action:selector,keyEquivalent:key)
            i.target=target
            return i
        }
        let app=menu("openINTP")
        item(app,"关于 openINTP",#selector(NSApplication.orderFrontStandardAboutPanel(_:)))
        item(app,"使用引导",#selector(guide),target:self)
        app.addItem(.separator())
        item(app,"隐藏 openINTP",#selector(NSApplication.hide(_:)),"h")
        item(app,"隐藏其他应用",#selector(NSApplication.hideOtherApplications(_:)),"h").keyEquivalentModifierMask=[.option,.command]
        item(app,"显示全部",#selector(NSApplication.unhideAllApplications(_:)))
        app.addItem(.separator())
        item(app,"退出 openINTP",#selector(NSApplication.terminate(_:)),"q")
        let file=menu("研究")
        item(file,"快速提问…",#selector(quickQuestion),"n",target:self)
        item(file,"新记录…",#selector(newRecord),"n",target:self).keyEquivalentModifierMask=[.shift,.command]
        item(file,"回到我的研究",#selector(home),"1",target:self)
        file.addItem(.separator())
        item(file,"关闭窗口",#selector(NSWindow.performClose(_:)),"w")
        let edit=menu("编辑")
        item(edit,"撤销",Selector(("undo:")),"z")
        item(edit,"重做",Selector(("redo:")),"z").keyEquivalentModifierMask=[.shift,.command]
        edit.addItem(.separator())
        item(edit,"剪切",#selector(NSText.cut(_:)),"x")
        item(edit,"复制",#selector(NSText.copy(_:)),"c")
        item(edit,"粘贴",#selector(NSText.paste(_:)),"v")
        item(edit,"全选",#selector(NSText.selectAll(_:)),"a")
        let windows=menu("窗口")
        item(windows,"显示 openINTP",#selector(present),"0",target:self)
        item(windows,"最小化",#selector(NSWindow.performMiniaturize(_:)),"m")
        item(windows,"缩放",#selector(NSWindow.performZoom(_:)))
        NSApp.windowsMenu=windows
        let help=menu("帮助")
        item(help,"再次查看使用引导",#selector(guide),target:self)
        NSApp.helpMenu=help
        NSApp.mainMenu=bar

        statusItem=NSStatusBar.system.statusItem(withLength:NSStatusItem.squareLength)
        statusItem.button?.image=NSImage(systemSymbolName:"atom",accessibilityDescription:"openINTP")
        statusItem.button?.toolTip="openINTP"
        let extra=NSMenu()
        topicItem.title="正在读取研究进度…"
        topicItem.target=self
        topicItem.action = #selector(showTopic)
        unreadItem.title="我的研究"
        unreadItem.target=self
        unreadItem.action = #selector(showLatest)
        extra.addItem(topicItem)
        extra.addItem(unreadItem)
        extra.addItem(.separator())
        let global = shortcut.register()
        item(extra,global ? "快速提问…    ⌃⌥空格" : "快速提问…",#selector(quickQuestion),target:self)
        item(extra,"打开 openINTP",#selector(present),target:self)
        pauseItem.title="暂停自主研究"
        pauseItem.target=self
        pauseItem.action = #selector(toggleResearch)
        extra.addItem(pauseItem)
        extra.addItem(.separator())
        item(extra,"使用引导",#selector(guide),target:self)
        item(extra,"退出 openINTP",#selector(NSApplication.terminate(_:)),"q")
        statusItem.menu=extra
    }
}

let application=NSApplication.shared
let desktop=DesktopApp()
application.delegate=desktop
application.run()
