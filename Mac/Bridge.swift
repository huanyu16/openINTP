import AppKit
import WebKit
import UserNotifications
import UniformTypeIdentifiers

extension DesktopApp: WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandlerWithReply {
    func webView(_ webView:WKWebView, decidePolicyFor navigationAction:WKNavigationAction,
                 decisionHandler:@escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url else { decisionHandler(.cancel); return }
        if url.isFileURL && url.standardizedFileURL.path == index.standardizedFileURL.path &&
              navigationAction.targetFrame?.isMainFrame == true {
            decisionHandler(.allow)
            return
        }
        if navigationAction.navigationType == .linkActivated && url.scheme == "https" && url.host != nil {
            NSWorkspace.shared.open(url)
        }
        decisionHandler(.cancel)
    }
    func webView(_ webView:WKWebView, didFinish navigation:WKNavigation!) {
        loaded = true
        if let command=pendingScript { pendingScript=nil; runScript(command) }
        #if QA
        runQA(web: webView, window: window, folder: folder)
        #endif
    }
    func webViewWebContentProcessDidTerminate(_ webView:WKWebView) {
        loaded=false
        webView.loadFileURL(index,allowingReadAccessTo:index.deletingLastPathComponent())
    }

    func userContentController(_ controller:WKUserContentController,didReceive message:WKScriptMessage,
                               replyHandler reply:@escaping (Any?,String?) -> Void) {
        guard message.frameInfo.isMainFrame, message.webView === web,
              let url=message.frameInfo.request.url, url.isFileURL,
              url.standardizedFileURL.path == index.standardizedFileURL.path,
              let req=message.body as? Dict, let op=req["op"] as? String else {
            reply(["error":"只接受应用主窗口的操作。"],nil); return
        }
        switch op {
        case "state":
            core.send(req) { data in
                var response = data
                var prefs = data["desktop"] as? Dict ?? [:]
                prefs["notifications"]=self.permission
                response["desktop"]=prefs
                reply(response,nil)
            }
        case "action", "onboarded":
            core.send(req) { data in reply(data,nil); self.poll() }
        case "export":
            core.send(req) { data in
                if data["error"] != nil { reply(data,nil); return }
                let panel=NSSavePanel()
                panel.allowedContentTypes=[.json]
                panel.nameFieldStringValue = "openINTP-我的研究.json"
                panel.beginSheetModal(for:self.window) { status in
                    guard status == .OK, let file=panel.url else { reply(["ok":false],nil); return }
                    do {
                        let json=try JSONSerialization.data(withJSONObject:data,options:[.prettyPrinted,.sortedKeys,.withoutEscapingSlashes])
                        try json.write(to:file,options:.atomic)
                        reply(["ok":true,"message":"研究记录已导出。"],nil)
                    } catch { reply(["error":"无法写入，请选择其他保存位置。"],nil) }
                }
            }
        case "notify":
            guard let enabled=req["enabled"] as? Bool else { reply(["error":"开关值无效"],nil); return }
            setNotifications(enabled) { reply($0,nil) }
        case "settings":
            let url=URL(string:"x-apple.systempreferences:com.apple.Notifications-Settings.extension?id=ai.openintp.desktop")!
            openingNotifications = NSWorkspace.shared.open(url)
            reply(["ok": openingNotifications],nil)
        default: reply(["error":"无法识别的操作"],nil)
        }
    }
}

extension DesktopApp: UNUserNotificationCenterDelegate {
    func refreshPermission(_ done:(() -> Void)?=nil) {
        notifications.getNotificationSettings { settings in
            let status:String
            switch settings.authorizationStatus {
            case .authorized, .provisional: status="authorized"
            case .notDetermined: status="notDetermined"
            default: status="denied"
            }
            DispatchQueue.main.async {
                let previous=self.permission
                self.permission=status
                if self.openingNotifications && NSApp.isActive {
                    self.openingNotifications=false
                    if status=="authorized" {
                        self.core.send(["op":"setNotify","enabled":true]) { _ in
                            self.web.evaluateJavaScript("void window.openINTPRefresh?.()")
                            self.poll()
                        }
                    }
                }
                if previous != status && self.loaded { self.web.evaluateJavaScript("void window.openINTPRefresh?.()") }
                done?()
            }
        }
    }
    func setNotifications(_ enabled:Bool,done:@escaping Answer) {
        func update() {
            let value=enabled && self.permission=="authorized"
            self.core.send(["op":"setNotify","enabled":value]) { result in
                if result["error"] != nil { done(result); return }
                if !value { self.notifications.removeAllPendingNotificationRequests() }
                done(["ok":true,"enabled":value,"notifications":self.permission])
                self.poll()
            }
        }
        if enabled {
            notifications.requestAuthorization(options:[.alert,.badge]) { _,_ in
                DispatchQueue.main.async { self.refreshPermission { update() } }
            }
        } else { update() }
    }
    func poll() {
        guard statusItem != nil, !core.quitting else { return }
        core.send(["op":"summary"]) { result in
            guard let enabled=result["enabled"] as? Bool else { return }
            self.researchEnabled=enabled
            self.pauseItem.title=enabled ? "暂停自主研究" : "继续自主研究"
            self.active=result["active"] as? Int
            self.latest=result["latest"] as? Int
            let count=result["unread"] as? Int ?? 0
            let topic=result["topic"] as? String ?? ""
            self.topicItem.title = !enabled ? "自主研究已暂停" : topic.isEmpty ? "等待新线索" : "研究中 · " + String(topic.prefix(25))
            self.unreadItem.title = count>0 ? "查看新发现（\(count)）" : "我的研究"
            NSApp.dockTile.badgeLabel = count>0 && self.permission=="authorized" && result["notify"] as? Bool == true ? String(count) : nil
            guard !self.pendingNotice, self.permission=="authorized", let candidate=result["candidate"] as? Dict,
                  let thread=candidate["thread"] as? Int, let post=candidate["post"] as? Dict,
                  let id=post["id"] as? Int, let title=post["title"] as? String else { return }
            self.pendingNotice=true
            let body=UNMutableNotificationContent()
            body.title="有个发现，想和你聊聊"
            body.body=String(title.prefix(80))
            body.userInfo=["thread":thread]
            body.threadIdentifier="openintp.\(thread)"
            self.core.send(["op":"reserve","id":id]) { reservation in
                guard reservation["selected"] as? Int == id else { self.pendingNotice=false; return }
                let req=UNNotificationRequest(identifier:"discovery.\(id)",content:body,trigger:nil)
                self.notifications.add(req) { error in
                    DispatchQueue.main.async {
                        if error != nil {
                            self.core.send(["op":"release","id":id]) { _ in self.pendingNotice=false }
                        } else { self.pendingNotice=false }
                    }
                }
            }
        }
    }
    func userNotificationCenter(_ center:UNUserNotificationCenter,willPresent notification:UNNotification,
                                withCompletionHandler done:@escaping (UNNotificationPresentationOptions) -> Void) {
        done([.banner,.list])
    }
    func userNotificationCenter(_ center:UNUserNotificationCenter,didReceive response:UNNotificationResponse,
                                withCompletionHandler done:@escaping () -> Void) {
        let thread=response.notification.request.content.userInfo["thread"] as? Int
        DispatchQueue.main.async {
            if let thread { self.showThread(thread) } else { self.present() }
            done()
        }
    }
}
