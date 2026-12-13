import AppKit
import Carbon.HIToolbox
import ServiceManagement

func showError(_ message: String, _ details: String = "") {
  NSApp.activate(ignoringOtherApps: true)
  let alert = NSAlert()
  alert.alertStyle = .warning
  alert.messageText = message
  alert.informativeText = details
  alert.runModal()
}
struct Profile: Codable {
  let id, title, name, email, login, color, key: String
  let owners: [String]
  let isolated: Bool
  var label: String { color + " " + title }
}
struct Account: Codable {
  let login: String
  let valid, isolated: Bool
}
struct Binding: Codable {
  let id, path: String
  let local: Bool
}
struct Store: Codable {
  var profiles = [Profile]()
  var bindings = [Binding]()
}
struct Location: Codable { let id, root: String }
struct Key: Codable { let path, pub: String }
struct Failure: LocalizedError {
  let message: String
  var errorDescription: String? { message }
}
func call(_ args: [String], _ input: Data? = nil) throws -> Data {
  let proc = Process()
  let out = Pipe()
  let err = Pipe()
  let pipe = Pipe()
  proc.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
  proc.arguments = ["-I", "-B", Bundle.main.path(forResource: "engine", ofType: "py")!] + args
  proc.standardOutput = out
  proc.standardError = err
  proc.standardInput = pipe
  proc.environment = ProcessInfo.processInfo.environment.filter { !$0.key.hasPrefix("GIT_") }
  try proc.run()
  if let input { pipe.fileHandleForWriting.write(input) }
  pipe.fileHandleForWriting.closeFile()
  let data = out.fileHandleForReading.readDataToEndOfFile()
  let error = err.fileHandleForReading.readDataToEndOfFile()
  proc.waitUntilExit()
  if proc.terminationStatus != 0 { throw Failure(message: String(decoding: error, as: UTF8.self)) }
  return data
}
func decode<T: Decodable>(_ type: T.Type, _ args: [String]) throws -> T {
  try JSONDecoder().decode(type, from: call(args))
}
func dialog(_ title: String, _ text: String, _ button: String, _ view: NSView? = nil) -> Bool {
  NSApp.activate(ignoringOtherApps: true)
  let a = NSAlert()
  a.messageText = title
  a.informativeText = text
  a.accessoryView = view
  a.addButton(withTitle: button)
  a.addButton(withTitle: "Скасувати")
  return a.runModal() == .alertFirstButtonReturn
}
func choose(_ title: String, _ file: Bool = false) -> String? {
  NSApp.activate(ignoringOtherApps: true)
  let panel = NSOpenPanel()
  panel.title = title
  panel.canChooseDirectories = !file
  panel.canChooseFiles = file
  panel.showsHiddenFiles = file
  panel.canCreateDirectories = !file
  return panel.runModal() == .OK ? panel.url?.path : nil
}
final class Switcher: NSObject, NSApplicationDelegate, NSMenuDelegate {
  let statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
  var profiles = [Profile](), bindings = [Binding](), hotKeys = [EventHotKeyRef]()
  var path = UserDefaults.standard.string(forKey: "folder") ?? "" {
    didSet { UserDefaults.standard.set(path, forKey: "folder") }
  }
  var current = Location(id: "", root: "")
  var busy = false
  var editorKey = NSTextField()
  var active: Profile? { profiles.first { $0.id == current.id } }
  func applicationDidFinishLaunching(_ notification: Notification) {
    statusItem.button?.image = NSImage(
      systemSymbolName: "point.3.connected.trianglepath.dotted",
      accessibilityDescription: "Git Switcher")
    statusItem.button?.imagePosition = .imageLeading
    let menu = NSMenu()
    menu.delegate = self
    statusItem.menu = menu
    NSApp.servicesProvider = self
    installHotKeyHandler()
    reload()
    NSWorkspace.shared.notificationCenter.addObserver(
      forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: .main
    ) { [weak self] _ in
      self?.detect()
    }
  }
  func reload() {
    do {
      let db = try decode(Store.self, ["list"])
      profiles = db.profiles
      bindings = db.bindings
      if !FileManager.default.fileExists(atPath: path) { path = "" }
      current =
        path.isEmpty ? Location(id: "", root: "") : try decode(Location.self, ["resolve", path])
      registerHotKeys()
      statusItem.button?.title = busy ? " Git …" : " Git" + (active.map { " · " + $0.title } ?? "")
    } catch {
      statusItem.button?.title = " Git ⚠"
      showError(error.localizedDescription)
    }
  }
  func performTask(_ args: [String], _ data: Data? = nil, done: @escaping (Data) -> Void = { _ in })
  {
    guard !busy else { return }
    busy = true
    statusItem.button?.title = " Git …"
    DispatchQueue.global().async {
      let result = Result { try call(args, data) }
      DispatchQueue.main.async {
        self.busy = false
        self.reload()
        do { done(try result.get()) } catch { showError(error.localizedDescription) }
      }
    }
  }
  func menuNeedsUpdate(_ menu: NSMenu) {
    menu.removeAllItems()
    if busy {
      menu.addItem(withTitle: "Перевіряю GitHub…", action: nil, keyEquivalent: "")
      return
    }
    reload()
    let header = menu.addItem(
      withTitle: path.isEmpty
        ? "Папку не вибрано" : "📂 " + (path as NSString).abbreviatingWithTildeInPath, action: nil,
      keyEquivalent: "")
    header.toolTip = path
    if let p = active {
      menu.addItem(withTitle: "@" + p.login + "  ·  " + p.email, action: nil, keyEquivalent: "")
    }
    add(menu, "Вибрати папку…", #selector(folder))
    add(menu, "Визначити активну папку", #selector(detectNow))
    add(menu, "Стежити за активним застосунком", #selector(toggleAuto)).state =
      UserDefaults.standard.bool(forKey: "auto") ? .on : .off
    menu.addItem(.separator())
    for (index, p) in profiles.enumerated() {
      let item = add(menu, p.label, #selector(pickProfile(_:)))
      item.keyEquivalent = index < 9 ? String(index + 1) : ""
      item.keyEquivalentModifierMask = [.control, .option, .shift]
      item.representedObject = p.id
      item.state = current.id == p.id ? .on : .off
      item.toolTip = "@" + p.login + " • " + (p.key.isEmpty ? "HTTPS" : "SSH")
    }
    add(menu, "Додати профіль…", #selector(create))
    add(menu, "Імпортувати з GitHub CLI…", #selector(accounts))
    add(menu, "Увійти через GitHub…", #selector(login))
    if !profiles.isEmpty {
      let edit = NSMenu()
      add(menu, "Редагувати профілі", #selector(create)).submenu = edit
      for p in profiles { add(edit, p.label, #selector(edit(_:))).representedObject = p.id }
      menu.addItem(.separator())
      add(menu, "Клонувати з профілем…", #selector(clone))
    }
    if active != nil && !current.root.isEmpty {
      add(menu, "Перевірити доступ до origin", #selector(check))
    }
    if !bindings.isEmpty {
      let sub = NSMenu()
      add(menu, "Керувати прив’язками", #selector(folder)).submenu = sub
      for (i, b) in bindings.enumerated() {
        let title = profiles.first { $0.id == b.id }?.label ?? "?"
        add(sub, title + "  →  " + (b.local ? "📌 " : "📂 ") + b.path, #selector(removeBinding(_:)))
          .tag = i
      }
    }
    menu.addItem(.separator())
    add(menu, "Захист комітів і push…", #selector(info))
    add(menu, "Запускати при вході в систему", #selector(toggleLoginItem)).state =
      SMAppService.mainApp.status == .enabled ? .on : .off
    add(menu, "Вийти з Git Switcher", #selector(quit))
  }
  @discardableResult
  private func add(_ menu: NSMenu, _ title: String, _ action: Selector) -> NSMenuItem {
    let item = NSMenuItem(title: title, action: action, keyEquivalent: "")
    item.target = self
    menu.addItem(item)
    return item
  }

  @objc private func toggleLoginItem() {
    do {
      if SMAppService.mainApp.status == .enabled {
        try SMAppService.mainApp.unregister()
      } else {
        try SMAppService.mainApp.register()
      }
    } catch {
      showError("Не вдалося змінити автозапуск", error.localizedDescription)
    }
  }

  @objc private func quit() {
    NSApp.terminate(nil)
  }
  @objc func folder() {
    if let dir = choose("Виберіть папку або репозиторій") {
      path = dir
      reload()
    }
  }
  @objc func selectFolder(
    _ board: NSPasteboard, userData: String, error: AutoreleasingUnsafeMutablePointer<NSString?>
  ) {
    if let url =
      (board.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true])
      as? [URL])?.first
    {
      path = url.hasDirectoryPath ? url.path : url.deletingLastPathComponent().path
      reload()
      statusItem.button?.performClick(nil)
    }
  }
  @objc func toggleAuto() {
    let d = UserDefaults.standard
    d.set(!d.bool(forKey: "auto"), forKey: "auto")
    detect()
  }
  @objc func detectNow() { detect(true) }
  func detect(_ manual: Bool = false) {
    guard !busy, manual || UserDefaults.standard.bool(forKey: "auto"),
      let app = NSWorkspace.shared.frontmostApplication
    else { return }
    let script: String
    switch app.bundleIdentifier {
    case "com.apple.finder":
      script = "tell application \"Finder\" to get POSIX path of (target of front window as alias)"
    case "com.googlecode.iterm2":
      script =
        "tell application \"iTerm2\" to tell current session of current window to get variable named \"session.path\""
    case "com.apple.Terminal":
      script = "tell application \"Terminal\" to get tty of selected tab of front window"
    case "com.microsoft.VSCode", "com.todesktop.230313mzl4w4u92":
      script =
        "tell application \"System Events\" to get value of attribute \"AXDocument\" of front window of first application process whose frontmost is true"
    default:
      if manual { showError("Виберіть папку вручну або через Finder.") }
      return
    }
    var err: NSDictionary?
    var s = NSAppleScript(source: script)?.executeAndReturnError(&err).stringValue ?? ""
    if s.hasPrefix("/dev/tty") {
      let proc = Process()
      let out = Pipe()
      proc.executableURL = URL(fileURLWithPath: "/bin/sh")
      proc.arguments = [
        "-c",
        "pid=$(/bin/ps -t \"$1\" -o pid= | /usr/bin/head -1 | /usr/bin/tr -d ' '); [ -n \"$pid\" ] && /usr/sbin/lsof -a -p \"$pid\" -d cwd -Fn | /usr/bin/sed -n 's/^n//p'",
        "sh", String(s.dropFirst(5)),
      ]
      proc.standardOutput = out
      try? proc.run()
      s = String(decoding: out.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
        .trimmingCharacters(in: .newlines)
    }
    if s.hasPrefix("file://"), let url = URL(string: s) { s = url.path }
    var dir: ObjCBool = false
    if s.hasPrefix("/") && FileManager.default.fileExists(atPath: s, isDirectory: &dir) {
      path = dir.boolValue ? s : (s as NSString).deletingLastPathComponent
      reload()
    } else if manual {
      showError(
        "Не вдалося визначити папку", "Перевірте дозволи автоматизації або виберіть папку вручну.")
    }
  }
  @objc func info() {
    if dialog(
      "Захист у прив’язаних папках",
      "Git перевіряє ім’я, email і дозволених власників GitHub. Для push перевіряється акаунт. Локальні hooks можна обійти. Для вимкнення зніміть прив’язку. Резервні копії та налаштування зберігаються в ~/.git-switcher.",
      "Відкрити налаштування")
    {
      NSWorkspace.shared.open(
        FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".git-switcher"))
    }
  }
  @objc func check() {
    if let p = active {
      performTask(["check", p.id, current.root]) { data in
        let name = (try? JSONDecoder().decode(String.self, from: data)) ?? ""
        let a = NSAlert()
        a.messageText = "Доступ на читання підтверджено"
        a.informativeText = name + " • @" + p.login + "\nPush не виконувався."
        a.runModal()
      }
    }
  }
  @objc func clone() {
    let view = NSView(frame: NSRect(x: 0, y: 0, width: 380, height: 66))
    let box = NSPopUpButton(frame: NSRect(x: 0, y: 36, width: 380, height: 26))
    box.addItems(withTitles: profiles.map(\.label))
    let url = NSTextField(frame: NSRect(x: 0, y: 0, width: 380, height: 25))
    url.placeholderString = "https://github.com/owner/repo.git"
    view.addSubview(box)
    view.addSubview(url)
    guard
      dialog(
        "Клонувати з профілем", "Новий репозиторій отримає локальну прив’язку.", "Вибрати папку…",
        view), let dir = choose("Куди клонувати?")
    else { return }
    performTask(["clone", profiles[box.indexOfSelectedItem].id, url.stringValue, dir]) { data in
      if let dest = try? JSONDecoder().decode(String.self, from: data) {
        self.path = dest
        self.reload()
      }
    }
  }
  @objc func removeBinding(_ item: NSMenuItem) {
    let b = bindings[item.tag]
    if dialog("Зняти прив’язку?", b.path + "\nВідновляться успадковані налаштування.", "Зняти") {
      performTask(["unbind", b.path, b.local ? "1" : "0"])
    }
  }
  @objc func pickProfile(_ item: NSMenuItem) {
    if let p = profiles.first(where: { $0.id == item.representedObject as? String }) { switchTo(p) }
  }
  func switchTo(_ p: Profile) {
    if busy { return }
    if path.isEmpty { folder() }
    guard !path.isEmpty else { return }
    let dir = path
    let root = current.root
    let box = NSPopUpButton(frame: NSRect(x: 0, y: 0, width: 440, height: 26))
    if !root.isEmpty {
      box.addItem(withTitle: "Тільки репозиторій • " + (root as NSString).lastPathComponent)
    }
    box.addItem(withTitle: "Папка та всі вкладені репозиторії")
    let message =
      "@" + p.login + " • " + p.email + "\n" + dir
      + (root.isEmpty || root == dir ? "" : "\nКорінь репозиторію: " + root)
      + "\n\nДля репозиторію додасться умовний include у спільний Git-конфіг тільки для цього дерева. Для папки — умовне підключення через ~/.gitconfig. Глобальні ім’я та email залишаться без змін. Інші Git-сервери через SSH у цій області блокуються."
    if dialog("Прив’язати " + p.label + "?", message, "Прив’язати", box) {
      let local = !root.isEmpty && box.indexOfSelectedItem == 0
      performTask(["bind", p.id, local ? root : dir, local ? "1" : "0"]) { data in
        if let issues = try? JSONDecoder().decode([String].self, from: data), !issues.isEmpty {
          showError(
            "Папку прив’язано. Є локальні налаштування",
            "Вони можуть мати вищий пріоритет. Перевірте доступ або прив’яжіть окремо потрібні репозиторії.\n"
              + issues.prefix(12).joined(separator: ", "))
        }
      }
    }
  }
  @objc func login() {
    if dialog(
      "Вхід через GitHub",
      "У Terminal відкриється авторизація GitHub CLI з окремою папкою налаштувань. Після входу виберіть «Імпортувати з GitHub CLI».",
      "Продовжити")
    {
      performTask(["login"]) { data in
        if let s = try? JSONDecoder().decode(String.self, from: data) {
          NSWorkspace.shared.open(URL(fileURLWithPath: s))
        }
      }
    }
  }
  @objc func accounts() {
    performTask(["accounts"]) { data in
      guard let users = try? JSONDecoder().decode([Account].self, from: data), !users.isEmpty else {
        showError("Не знайдено акаунтів GitHub CLI")
        return
      }
      let box = NSPopUpButton(frame: NSRect(x: 0, y: 0, width: 330, height: 26))
      box.autoenablesItems = false
      for user in users {
        box.menu?.addItem(
          withTitle: "@" + user.login + (user.isolated ? " • Git Switcher" : " • gh")
            + (user.valid ? "" : " • токен недійсний"), action: nil, keyEquivalent: ""
        ).isEnabled = user.valid
      }
      guard let first = users.firstIndex(where: { $0.valid }) else {
        showError("Немає чинних акаунтів.")
        return
      }
      box.selectItem(at: first)
      if dialog("Імпорт GitHub", "Активний акаунт gh не зміниться.", "Далі", box) {
        self.editor(nil, users[box.indexOfSelectedItem])
      }
    }
  }
  @objc func create() { editor(nil, nil) }
  @objc func edit(_ item: NSMenuItem) {
    editor(profiles.first { $0.id == item.representedObject as? String }, nil)
  }
  @objc func browse() {
    if let key = choose("Виберіть приватний SSH-ключ", true) { editorKey.stringValue = key }
  }
  @objc func generate() {
    guard
      dialog(
        "Створити ключ Ed25519?",
        "Приватний ключ без пароля збережеться в ~/.git-switcher з доступом лише для вас. Публічний ключ буде скопійовано. Додайте його до потрібного акаунта GitHub.",
        "Створити")
    else { return }
    do {
      let k = try decode(Key.self, ["key"])
      editorKey.stringValue = k.path
      NSPasteboard.general.clearContents()
      NSPasteboard.general.setString(k.pub, forType: .string)
      NSWorkspace.shared.open(URL(string: "https://github.com/settings/ssh/new")!)
    } catch { showError(error.localizedDescription) }
  }
  func editor(_ old: Profile?, _ account: Account?) {
    let view = NSView(frame: NSRect(x: 0, y: 0, width: 446, height: 271))
    let login = old?.login ?? account?.login ?? ""
    var fields = [NSTextField]()
    let defaults = [
      old?.title ?? login, login, old?.name ?? NSFullUserName(), old?.email ?? "",
      old?.owners.joined(separator: ", ") ?? login, old?.key ?? "",
    ]
    for (i, label) in ["Назва", "GitHub логін", "Git name", "Git email", "Власники", "SSH-ключ"]
      .enumerated()
    {
      let y = 237 - i * 34
      let l = NSTextField(labelWithString: label)
      l.frame = NSRect(x: 0, y: y + 4, width: 105, height: 20)
      view.addSubview(l)
      let f = NSTextField(frame: NSRect(x: 106, y: y, width: 338, height: 25))
      f.stringValue = defaults[i]
      f.placeholderString =
        [
          "Робота", "username", "Ім’я та прізвище", "email або GitHub noreply",
          "організація, username", "Порожньо для HTTPS через gh",
        ][i]
      fields.last?.nextKeyView = f
      fields.append(f)
      view.addSubview(f)
    }
    editorKey = fields[5]
    let colors = NSPopUpButton(frame: NSRect(x: 0, y: 16, width: 85, height: 26))
    colors.addItems(withTitles: ["🟢", "🔵", "🟣", "🔴", "🟡", "🟠", "⚪️", "⚫️"])
    colors.selectItem(withTitle: old?.color ?? "🟢")
    view.addSubview(colors)
    for (i, title) in ["Вибрати ключ…", "Новий SSH-ключ…"].enumerated() {
      let b = NSButton(
        title: title, target: self, action: i == 0 ? #selector(browse) : #selector(generate))
      b.frame = NSRect(x: 103 + i * 160, y: 14, width: 165, height: 30)
      view.addSubview(b)
    }
    let a = NSAlert()
    a.messageText = old == nil ? "Новий Git-профіль" : "Редагувати профіль"
    a.informativeText =
      "Вкажіть усіх дозволених власників GitHub через кому. Зміни діятимуть у всіх прив’язках цього профілю."
    a.accessoryView = view
    a.addButton(withTitle: "Перевірити й зберегти")
    a.addButton(withTitle: "Скасувати")
    if old != nil { a.addButton(withTitle: "Видалити…") }
    NSApp.activate(ignoringOtherApps: true)
    a.window.initialFirstResponder = fields[0]
    let result = a.runModal()
    if result == .alertThirdButtonReturn, let old,
      dialog("Видалити профіль?", old.label, "Видалити")
    {
      performTask(["delete", old.id])
      return
    }
    guard result == .alertFirstButtonReturn else { return }
    var dict = [String: Any]()
    for (i, k) in ["title", "login", "name", "email", "owners", "key"].enumerated() {
      dict[k] = fields[i].stringValue
    }
    dict["color"] = colors.titleOfSelectedItem
    dict["id"] = old?.id ?? ""
    dict["isolated"] = old?.isolated ?? account?.isolated ?? false
    if let data = try? JSONSerialization.data(withJSONObject: dict) { performTask(["save"], data) }
  }
  private func installHotKeyHandler() {
    var spec = EventTypeSpec(
      eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
    InstallEventHandler(
      GetApplicationEventTarget(),
      { _, event, context in
        var key = EventHotKeyID()
        GetEventParameter(
          event, EventParamName(kEventParamDirectObject), EventParamType(typeEventHotKeyID),
          nil, MemoryLayout<EventHotKeyID>.size, nil, &key)
        let switcher = Unmanaged<Switcher>.fromOpaque(context!).takeUnretainedValue()
        let index = Int(key.id)
        DispatchQueue.main.async {
          if switcher.profiles.indices.contains(index) {
            switcher.switchTo(switcher.profiles[index])
          }
        }
        return noErr
      }, 1, &spec, Unmanaged.passUnretained(self).toOpaque(), nil)
  }

  private func registerHotKeys() {
    hotKeys.forEach { UnregisterEventHotKey($0) }
    hotKeys = []
    let digits = [
      kVK_ANSI_1, kVK_ANSI_2, kVK_ANSI_3, kVK_ANSI_4, kVK_ANSI_5,
      kVK_ANSI_6, kVK_ANSI_7, kVK_ANSI_8, kVK_ANSI_9,
    ]
    for (index, code) in digits.prefix(profiles.count).enumerated() {
      var ref: EventHotKeyRef?
      let id = EventHotKeyID(signature: OSType(0x4754_5357), id: UInt32(index))
      RegisterEventHotKey(
        UInt32(code), UInt32(controlKey | optionKey | shiftKey), id,
        GetApplicationEventTarget(), 0, &ref)
      if let ref { hotKeys.append(ref) }
    }
  }
}
let app = NSApplication.shared
let switcher = Switcher()
app.delegate = switcher
app.setActivationPolicy(.accessory)
if CommandLine.arguments.contains("--smoke-test") {
  let menu = NSMenu()
  switcher.menuNeedsUpdate(menu)
  guard menu.items.contains(where: { $0.title == "Імпортувати з GitHub CLI…" }),
    menu.items.contains(where: { $0.title == "Вибрати папку…" }) else { exit(1) }
  print("Menu OK: \(menu.items.count) items")
  exit(0)
}
app.run()
