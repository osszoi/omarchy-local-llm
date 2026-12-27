import QtQuick
import Quickshell
import Quickshell.Io
import "views"

// the real panel over made-up data. one picture per step, and what it asked the service to do
ShellRoot {
  id: scene
  readonly property string out: Quickshell.env("SCENE_OUT")
  readonly property var data_: JSON.parse(file.text())
  FileView { id: file; path: Quickshell.env("SCENE_DATA"); blockLoading: true }

  QtObject {
    id: svc
    property string cli: "/home/me/omarchy-local-llm/bin/local-llm"
    property bool loaded: true
    property var engines: scene.data_.engines
    property var models: scene.data_.models
    property var running: scene.data_.running
    property var failed: null
    property var downloads: scene.data_.downloads
    property var gpu: scene.data_.gpu
    property var ram: scene.data_.ram
    property real disk: 508e9
    property bool signedIn: false
    property var shared: scene.data_.settings
    property var doing: ({})
    property bool panelOpen: false
    property var calls: []
    property var names: []
    signal problem(string text)
    function act(name, args, done, failedWith) {
      calls.push(args)
      names.push(name)
      if (name.indexOf("delete ") === 0) { var d = Object.assign({}, doing); d[name] = true; doing = d; return }
      var reply = scene.data_.replies[args[0]]
      if (reply && reply.error) { if (failedWith) failedWith(reply.error); else problem(reply.error) }
      else if (done) done(reply === undefined ? null : reply)
    }
    function run(id) { act("run", ["run", id]) }
    function stop() { act("stop", ["stop"]) }
    function copy(text) { calls.push(["copy", text]) }
    function openPage(url) { calls.push(["page", url]) }
    function signIn() { calls.push(["signin"]) }
  }

  FloatingWindow {
    id: win
    implicitWidth: 1100
    implicitHeight: 720
    color: "transparent"
    Item { id: stage; anchors.fill: parent; Panel { id: panel; svc: svc } }

    function find(item, name) {
      if (item.objectName === name) return item
      for (var i = 0; i < item.children.length; i++) { var f = find(item.children[i], name); if (f) return f }
      return null
    }
    function kind(item, test, found) {
      if (test(item)) found.push(item)
      for (var i = 0; i < item.children.length; i++) kind(item.children[i], test, found)
      return found
    }
    function pane() { return kind(stage, i => i.copyAll !== undefined, [])[0] }
    function finder() { return kind(stage, i => i.download !== undefined && i.look !== undefined, [])[0] }

    readonly property var steps: [
      ["running", function () { panel.open() }],
      ["connection", function () { win.pane().claude(); if (panel.opened) throw "it stays over the new terminal"; panel.open(); win.pane().copyAll(); win.pane().test() }],
      ["changed", function () { win.pane().set("store", "ram"); win.pane().vramDraft = 1536 }],
      ["saved", function () { win.pane().save() }],
      ["more", function () { panel.pick(svc.models[0].id); win.pane().more = true }],
      ["bottom", function () { var f = win.kind(stage, i => i.contentY !== undefined && i.contentHeight > i.height, []); for (var i = 0; i < f.length; i++) f[i].contentY = f[i].contentHeight - f[i].height }],
      ["delete", function () { panel.askDelete() }],
      ["deleting", function () {
        var yes = win.kind(stage, i => i.confirmed !== undefined && i.canceled !== undefined, [])[0]
        yes.confirmed(); panel.pick(svc.models[1].id); panel.askDelete(); yes.confirmed()
        panel.askDelete()
        if (panel.asking) throw "it asks again while deleting"
        panel.close(); svc.problem("it did not work"); panel.open()
        if (panel.problem !== "it did not work") throw "an error is lost when the panel is closed"
      }],
      ["stopped", function () { panel.problem = ""; svc.doing = {}; win.pane().more = false; panel.pick(svc.models[1].id) }],
      ["results", function () { panel.page = "find"; win.finder().look("qwen <b>x</b>") }],
      ["versions", function () { win.finder().open("someone/Some-Model") }],
      ["download", function () { win.finder().download() }],
      ["general", function () { panel.page = "general" }],
      ["tools", function () { var g = win.kind(stage, i => i.flip !== undefined, [])[0]; g.flip("browser"); g.flip("desktop"); g.flip("desktop") }],
      ["failed", function () { svc.running = null; svc.failed = { id: svc.models[0].id, name: "x", error: "not enough graphics memory: needs 5200 MiB, 310 MiB free" }; panel.pick(svc.models[0].id); svc.problem("Not enough memory to start it: 5 GB of RAM are free and 6 GB are kept for other programs. Close something first.") }],
      ["loading", function () { panel.problem = ""; svc.failed = null; svc.running = scene.data_.loading }],
      ["empty", function () { svc.running = null; svc.models = []; svc.downloads = [] }],
      ["setup", function () { svc.engines = { basalt: { installed: false, port: 1 }, magnitude: { installed: false, port: 2 } } }]
    ]
    property int at: 0
    Timer {
      id: next
      interval: 260
      running: true
      onTriggered: {
        if (win.at >= win.steps.length) { console.log("CALLS " + JSON.stringify(svc.calls)); console.log("NAMES " + JSON.stringify(svc.names)); Qt.quit(); return }
        try { win.steps[win.at][1]() } catch (e) { console.log("BROKEN " + win.steps[win.at][0] + " " + e) }
        shot.start()
      }
    }
    Timer {
      id: shot
      interval: 260
      onTriggered: {
        var name = win.steps[win.at++][0]
        win.find(stage, "card").grabToImage(function (r) { r.saveToFile(scene.out + "/" + name + ".png"); next.start() })
      }
    }
  }
}
