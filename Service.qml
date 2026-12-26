import QtQuick
import Quickshell
import Quickshell.Io

// one per shell. bin/local-llm does the work, this keeps the last thing it said for every bar
Item {
  id: root

  readonly property string cli: decodeURIComponent(Qt.resolvedUrl("bin/local-llm").toString().replace(/^file:\/\//, ""))

  property bool loaded: false
  property var engines: ({})
  property var models: []
  property var running: null
  property var failed: null
  property var downloads: []
  property var gpu: null
  property var ram: null
  property real disk: 0
  property bool signedIn: false
  property var shared: ({})

  // what is being done right now, by name: run, stop, save, test, add
  property var doing: ({})
  property bool panelOpen: false
  onPanelOpenChanged: tell(panelOpen ? "open" : "close")

  signal problem(string text)

  function tell(word) { if (watcher.running) watcher.write(word + "\n") }

  function take(line) {
    var s
    try { s = JSON.parse(line) } catch (e) { return }
    if (s.problem !== undefined) { console.warn("local-llm:", s.problem); return }
    engines = s.engines
    models = s.models
    running = s.running
    failed = s.failed
    downloads = s.downloads
    gpu = s.gpu
    ram = s.ram
    disk = s.disk
    signedIn = s.signed_in
    shared = s.settings
    loaded = true
  }

  function mark(name, on) {
    var next = Object.assign({}, doing)
    if (on) next[name] = true
    else delete next[name]
    doing = next
  }

  // done(data) only when it worked, the panel shows the reason otherwise
  function act(name, args, done, failedWith) {
    if (doing[name]) return
    mark(name, true)
    var job = jobMaker.createObject(root, { command: [cli, "--json"].concat(args) })
    job.finished.connect(function (reply) {
      root.mark(name, false)
      root.tell("refresh")
      if (reply.ok) { if (done) done(reply.data) }
      else if (failedWith) failedWith(reply.error)
      else root.problem(reply.error)
      job.destroy()
    })
    job.running = true
  }

  function run(id) { tell("dismiss"); act("run", ["run", id]) }
  function stop() { act("stop", ["stop"]) }
  function copy(text) { Quickshell.execDetached(["wl-copy", "--", text]) }
  function openPage(url) { Quickshell.execDetached(["xdg-open", url]) }
  function signIn() { Quickshell.execDetached(["omarchy-launch-terminal", "--", cli, "login"]) }

  Component {
    id: jobMaker
    Process {
      id: job
      signal finished(var reply)
      stdout: StdioCollector { id: out }
      onExited: {
        var reply
        try { reply = JSON.parse(out.text) } catch (e) { reply = { ok: false, error: "local-llm stopped without an answer" } }
        job.finished(reply)
      }
    }
  }

  Process {
    id: watcher
    command: [root.cli, "watch"]
    running: true
    stdinEnabled: true
    stdout: SplitParser { onRead: line => root.take(line) }
    onStarted: if (root.panelOpen) root.tell("open")
    onExited: again.start()
  }

  Timer { id: again; interval: 5000; onTriggered: watcher.running = true }
}
