import AppKit
import Carbon

private let shortcutCallback: EventHandlerUPP = { _, event, _ in
    var value = EventHotKeyID()
    guard let event = event, GetEventParameter(event, EventParamName(kEventParamDirectObject),
        EventParamType(typeEventHotKeyID), nil, MemoryLayout<EventHotKeyID>.size, nil, &value) == noErr,
          value.signature == 0x4F494E54 else { return OSStatus(eventNotHandledErr) }
    DispatchQueue.main.async {
        (NSApp.delegate as? DesktopApp)?.quickQuestion()
    }
    return noErr
}

final class Shortcut {
    private var reference: EventHotKeyRef?
    private var handler: EventHandlerRef?
    func register() -> Bool {
        var spec = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        guard InstallEventHandler(GetApplicationEventTarget(), shortcutCallback, 1, &spec, nil, &handler) == noErr
        else { return false }
        return RegisterEventHotKey(UInt32(kVK_Space), UInt32(controlKey | optionKey),
                                   EventHotKeyID(signature: 0x4F494E54, id: 1),
                                   GetApplicationEventTarget(), 0, &reference) == noErr
    }
    deinit {
        if let reference { UnregisterEventHotKey(reference) }
        if let handler { RemoveEventHandler(handler) }
    }
}

final class QuestionPanel: NSPanel {
    private let input = NSTextField()
    private let hint = NSTextField(labelWithString: "")
    private let submit = NSButton(title: "开始研究", target: nil, action: nil)
    var onQuestion: ((String, @escaping (String?) -> Void) -> Void)?
    private let tip = "只保存在这台 Mac 上。按回车开始，按 Esc 收起。"
    override var canBecomeKey: Bool { true }
    override func cancelOperation(_ sender: Any?) { orderOut(nil) }
    func present() {
        if !isVisible { center() }
        NSApp.activate(ignoringOtherApps: true)
        makeKeyAndOrderFront(nil)
        makeFirstResponder(input)
    }
    init() {
        super.init(contentRect: NSRect(x:0,y:0,width:588,height:184),
                   styleMask: [.titled,.closable,.fullSizeContentView], backing:.buffered, defer:false)
        titleVisibility = .hidden
        titlebarAppearsTransparent = true
        isFloatingPanel = true
        level = .floating
        isReleasedWhenClosed = false
        isMovableByWindowBackground = true
        collectionBehavior = [.moveToActiveSpace,.fullScreenAuxiliary]
        let title = NSTextField(labelWithString: "有什么问题值得一直追下去？")
        title.font = .systemFont(ofSize: 19, weight: .semibold)
        title.frame = NSRect(x:28,y:120,width:525,height:31)
        input.frame = NSRect(x:28,y:73,width:532,height:34)
        input.controlSize = .large
        input.font = .systemFont(ofSize: 16)
        input.placeholderString = "写下一个问题或一个反常的现象…"
        input.bezelStyle = .roundedBezel
        input.target = self
        input.action = #selector(save)
        input.maximumNumberOfLines = 1
        input.lineBreakMode = .byTruncatingTail
        hint.frame = NSRect(x:28,y:22,width:412,height:26)
        hint.stringValue = tip
        hint.font = .systemFont(ofSize:12)
        hint.textColor = .secondaryLabelColor
        submit.frame = NSRect(x:444,y:19,width:122,height:38)
        submit.controlSize = .large
        submit.bezelStyle = .rounded
        submit.keyEquivalent = "\r"
        submit.target = self
        submit.action = #selector(save)
        [title,input,hint,submit].forEach { contentView?.addSubview($0) }
    }
    @objc private func save() {
        let text = input.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, text.unicodeScalars.count <= 1500 else {
            hint.stringValue = "请输入 1 到 1500 个字。"; return
        }
        guard submit.isEnabled else { return }
        submit.isEnabled = false
        input.isEditable = false
        onQuestion?(text) { [weak self] error in
            guard let self else { return }
            self.submit.isEnabled = true
            self.input.isEditable = true
            if let error { self.hint.stringValue = error; return }
            self.input.stringValue = ""
            self.hint.stringValue = self.tip
            self.orderOut(nil)
        }
    }
}
