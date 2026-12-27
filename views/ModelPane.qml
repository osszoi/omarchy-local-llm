import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "../lib/Model.js" as Model

Column {
  id: root
  property var svc: null
  property var texts: null
  property var model: null
  property string failure: ""

  readonly property var live: svc && svc.running && model && svc.running.id === model.id ? svc.running : null
  readonly property bool isBasalt: !!model && model.engine === "basalt"
  readonly property var conf: model ? model.settings : ({})
  readonly property var now: Object.assign({}, conf, draft)
  readonly property var changed: Model.changes(conf, draft)
  readonly property real vram: vramDraft >= 0 ? vramDraft : svc && svc.shared.vram_reserve_mib !== undefined ? svc.shared.vram_reserve_mib : 3072
  readonly property bool vramEdited: vramDraft >= 0 && !!svc && vramDraft !== svc.shared.vram_reserve_mib
  readonly property bool dirty: !Model.isEmpty(changed) || vramEdited
  readonly property bool editing: aliasField.activeFocus || extraField.activeFocus

  property var draft: ({})
  property real vramDraft: -1
  property bool more: false
  property var connection: null
  property string copied: ""
  property var result: null

  signal deleteAsked()
  readonly property bool leaving: !!model && !!svc && svc.doing["delete " + model.id] === true
  signal logAsked()
  signal editDone()
  signal leaveAsked()

  readonly property string modelId: model ? model.id : ""
  onModelIdChanged: { draft = {}; vramDraft = -1; connection = null; result = null }
  onLiveChanged: if (!live) { connection = null; result = null }

  function set(key, value) {
    var next = Object.assign({}, draft)
    next[key] = value
    draft = next
  }

  function save() {
    if (!dirty || !model) return
    var id = model.id, restart = !!live, change = changed, shared = vramEdited ? { vram_reserve_mib: vramDraft } : null
    function last() { root.draft = {}; root.vramDraft = -1; if (restart) root.svc.run(id) }
    function second() { if (shared) root.svc.act("save", ["set", JSON.stringify(shared)], last); else last() }
    if (Model.isEmpty(change)) second()
    else svc.act("save", ["save", id, JSON.stringify(change)], second)
  }

  function toggleRun() {
    if (!model || model.broken) return
    if (live) svc.stop()
    else svc.run(model.id)
  }

  function copyAll() {
    if (!live) return
    svc.act("copy", ["connection"], function (c) {
      root.connection = c
      root.copyOne("all", Model.connectionText(c))
    })
  }
  function copyOne(key, text) {
    svc.copy(text)
    copied = key
    copiedTimer.restart()
  }
  function test() { if (live && live.phase === "ready") svc.act("test", ["test"], function (r) { root.result = r }) }
  function claude() { if (live) svc.act("claude", ["open-claude"], function () { root.leaveAsked() }) }

  Timer { id: copiedTimer; interval: 1600; onTriggered: root.copied = "" }

  spacing: Style.space(18)

  Item {
    width: parent.width
    implicitHeight: Math.max(heading.implicitHeight, actions.implicitHeight)

    Column {
      id: heading
      anchors { left: parent.left; right: actions.left; rightMargin: Style.space(14) }
      spacing: Style.space(3)
      Label {
        width: parent.width
        text: root.model ? root.model.name : ""
        font.pixelSize: Math.round(Style.font.body * 1.35)
        font.bold: true
        wrapMode: Text.WordWrap
        maximumLineCount: 2
      }
      Label {
        width: parent.width
        quiet: true
        wrapMode: Text.WordWrap
        text: {
          if (!root.model) return ""
          var n = function (x) { return Commons.I18n.formatNumber(x, x < 10 ? 1 : 0) }
          var bits = [], r = root.live, t = root.texts
          if (!r) bits.push(t.t("phase.stopped"))
          else if (r.phase === "loading") bits.push(r.stage && r.stage !== "Loading" ? r.stage + ", " + r.percent + "%" : r.percent > 0 ? t.t("phase.loadingPercent").arg(r.percent) : t.t("phase.loading"))
          else bits.push(t.t("phase." + r.phase))
          if (r && r.busy && r.speed > 0) bits.push(t.t("phase.speed").arg(n(r.speed)))
          else if (r && r.last > 0) bits.push(t.t("phase.lastSpeed").arg(n(r.last)))
          else if (root.model.tested > 0) bits.push(t.t("phase.tested").arg(n(root.model.tested)))
          else if (root.model.estimate > 0) bits.push(t.t("phase.estimate").arg(n(root.model.estimate)))
          if (root.model.vision) bits.push(t.t("phase.images"))
          return bits.join(" · ")
        }
      }
    }

    Row {
      id: actions
      anchors.right: parent.right
      spacing: Style.space(10)
      Button {
        enabled: !!root.model && !root.model.broken && !root.leaving && !(root.svc.doing.run || root.svc.doing.stop)
        bordered: true
        iconText: root.live ? "\u{F04DB}" : "\u{F040A}"
        text: root.svc && root.svc.doing.run ? root.texts.t("model.starting")
          : root.svc && root.svc.doing.stop ? root.texts.t("model.stopping")
          : root.texts.t(root.live ? "model.stop" : "model.run")
        onClicked: root.toggleRun()
      }
      Button {
        bordered: true
        visible: !!root.model && root.model.deletable
        foreground: Commons.Color.urgent
        iconText: "\u{F0A7A}"
        enabled: !root.leaving
        text: root.texts.t(root.leaving ? "model.deleting" : "model.delete")
        onClicked: root.deleteAsked()
      }
    }
  }

  Meter {
    visible: !!root.live && root.live.phase === "loading"
    width: parent.width
    parts: [{ value: root.live ? Math.max(0.01, root.live.percent / 100) : 0, color: Model.bright(Commons.Color.accent) }]
  }

  Column {
    visible: root.failure !== "" || (!!root.model && root.model.broken)
    width: parent.width
    spacing: Style.space(6)
    Label {
      width: parent.width
      wrapMode: Text.WordWrap
      color: Commons.Color.urgent
      text: root.model && root.model.broken ? root.texts.t("model.unsupported") : root.texts.t("model.failed").arg(root.failure)
    }
    Button { visible: root.failure !== ""; bordered: true; text: root.texts.t("model.log"); onClicked: root.logAsked() }
  }

  Flow {
    visible: !!root.live && root.live.phase !== "loading"
    width: parent.width
    spacing: Style.space(10)
    Button {
      bordered: true
      iconText: root.copied === "all" ? "\u{F012C}" : "\u{F018F}"
      text: root.texts.t(root.copied === "all" ? "model.copied" : "model.copy")
      onClicked: root.copyAll()
    }
    Button { bordered: true; iconText: "\u{F018D}"; text: root.texts.t("model.claude"); onClicked: root.claude() }
    Button {
      bordered: true
      enabled: !!root.live && root.live.phase === "ready" && !root.svc.doing.test
      iconText: "\u{F04C5}"
      text: root.texts.t(root.svc && root.svc.doing.test ? "model.testing" : "model.test")
      onClicked: root.test()
    }
    Label {
      visible: !!root.result
      height: Style.space(28)
      verticalAlignment: Text.AlignVCenter
      color: Model.bright(Commons.Color.accent)
      text: root.result ? root.texts.t("model.testResult").arg(Commons.I18n.formatNumber(root.result.speed)).arg(Commons.I18n.formatNumber(root.result.first_word)) : ""
    }
  }

  Column {
    visible: !!root.connection
    width: parent.width
    spacing: Style.space(2)
    Repeater {
      model: root.connection ? ["openai", "anthropic", "model", "key", "context"] : []
      Item {
        id: line
        required property string modelData
        readonly property string what: root.connection ? String(root.connection[modelData]) : ""
        width: parent.width
        implicitHeight: copyButton.implicitHeight
        Label { id: name; quiet: true; width: Style.space(130); anchors.verticalCenter: parent.verticalCenter; text: root.texts.t("connection." + line.modelData) }
        Label { anchors { left: name.right; right: copyButton.left; verticalCenter: parent.verticalCenter } elide: Text.ElideMiddle; text: line.what }
        Button {
          id: copyButton
          anchors.right: parent.right
          iconText: root.copied === line.modelData ? "\u{F012C}" : "\u{F018F}"
          horizontalPadding: Style.space(6)
          verticalPadding: Style.space(3)
          onClicked: root.copyOne(line.modelData, line.what)
        }
      }
    }
  }

  PanelSeparator { width: parent.width; foreground: Commons.Color.popups.text }

  Setting {
    id: contextSetting
    readonly property var stops: root.model ? Model.rungs(root.model) : [0]
    width: parent.width
    under: true
    title: root.texts.t("context.title")
    help: root.texts.t("context.help")
    value: root.now.context > 0 ? Model.tokens(root.now.context)
      : root.texts.t("context.auto") + (root.model && root.model.context ? " · " + Model.tokens(root.model.context) : "")
    PanelSlider {
      x: -knobSize / 2
      width: contextSetting.width + knobSize
      height: Style.space(16)
      fillColor: Model.bright(Commons.Color.accent)
      knobColor: Commons.Color.popups.text
      trackColor: Util.alpha(Commons.Color.popups.text, 0.12)
      integer: true
      step: 1
      minimum: 0
      maximum: Math.max(1, contextSetting.stops.length - 1)
      value: Math.max(0, contextSetting.stops.indexOf(root.now.context))
      onMoved: v => root.set("context", contextSetting.stops[Math.round(v)])
    }
  }

  Setting {
    visible: root.isBasalt && root.model.caps.ram
    width: parent.width
    title: root.texts.t("store.title")
    help: root.texts.t("store.help")
    ButtonGroup {
      focusable: false
      options: ["gpu", "ram"].concat(root.isBasalt && root.model.caps.ssd ? ["ssd"] : []).map(k => ({ value: k, label: root.texts.t("store." + k) }))
      value: root.now.store || "gpu"
      onChanged: v => root.set("store", v)
    }
  }

  Setting {
    visible: root.isBasalt
    width: parent.width
    title: root.texts.t("effort.title")
    help: root.texts.t("effort.help")
    ButtonGroup {
      focusable: false
      options: [["", "default"], ["none", "none"], ["low", "low"], ["high", "high"], ["max", "max"]].map(p => ({ value: p[0], label: root.texts.t("effort." + p[1]) }))
      value: root.now.effort || ""
      onChanged: v => root.set("effort", v)
    }
  }

  Setting {
    id: vramSetting
    width: parent.width
    under: true
    title: root.texts.t("vram.title")
    help: root.texts.t("vram.help")
    value: root.texts.t("list.size").arg(Commons.I18n.formatNumber(root.vram / 1024, 1))
    PanelSlider {
      x: -knobSize / 2
      width: vramSetting.width + knobSize
      height: Style.space(16)
      fillColor: Model.bright(Commons.Color.accent)
      knobColor: Commons.Color.popups.text
      trackColor: Util.alpha(Commons.Color.popups.text, 0.12)
      integer: true
      step: 1
      minimum: 0
      maximum: root.svc && root.svc.gpu ? Math.floor(root.svc.gpu.total / 1024) : 16
      value: root.vram / 512
      onMoved: v => root.vramDraft = Math.round(v) * 512
    }
  }

  Button {
    visible: root.isBasalt || (!!root.model && !!root.model.caps.drafter)
    iconText: root.more ? "\u{F0143}" : "\u{F0140}"
    text: root.texts.t(root.more ? "more.hide" : "more.show")
    horizontalPadding: Style.space(4)
    onClicked: root.more = !root.more
  }

  Setting {
    visible: root.more && root.isBasalt && root.model.vision
    width: parent.width
    title: root.texts.t("images.title")
    help: root.texts.t("images.help")
    ToggleSwitch { checked: !!root.now.vision; onToggled: root.set("vision", !root.now.vision) }
  }
  Setting {
    visible: root.more && root.isBasalt && root.model.caps.kv.length > 0
    width: parent.width
    title: root.texts.t("kv.title")
    help: root.texts.t(root.now.store === "ssd" ? "kv.ssd" : "kv.help")
    ButtonGroup {
      focusable: false
      enabled: root.now.store !== "ssd"
      opacity: enabled ? 1 : 0.5
      options: (root.isBasalt ? root.model.caps.kv : []).map(k => ({ value: k, label: root.texts.t("kv." + k) }))
      value: root.now.store === "ssd" ? "int8" : root.now.kv || "int8"
      onChanged: v => root.set("kv", v)
    }
  }
  Setting {
    visible: root.more && !root.isBasalt && !!root.model && !!root.model.caps.drafter
    width: parent.width
    title: root.texts.t("drafter.title")
    help: root.texts.t("drafter.help")
    ToggleSwitch { checked: !!root.now.drafter; onToggled: root.set("drafter", !root.now.drafter) }
  }
  Setting {
    visible: root.more && root.isBasalt
    width: parent.width
    title: root.texts.t("alias.title")
    help: root.texts.t("alias.help")
    TextField {
      id: aliasField
      width: Style.space(220)
      foreground: Commons.Color.popups.text
      text: root.now.alias || ""
      maximumLength: 80
      onTextEdited: root.set("alias", text)
      onAccepted: root.editDone()
      Keys.onEscapePressed: root.editDone()
    }
  }
  Setting {
    id: extraSetting
    visible: root.more && root.isBasalt
    width: parent.width
    under: true
    title: root.texts.t("extra.title")
    help: root.texts.t("extra.help")
    Rectangle {
      width: extraSetting.width
      height: Math.max(Style.space(60), extraField.implicitHeight + Style.space(14))
      radius: Style.cornerRadius
      color: Util.alpha(Commons.Color.popups.text, 0.04)
      border.width: 1
      border.color: Util.alpha(Commons.Color.popups.text, extraField.activeFocus ? 0.8 : 0.4)
      TextEdit {
        id: extraField
        anchors { fill: parent; margins: Style.space(7) }
        textFormat: TextEdit.PlainText
        color: Commons.Color.popups.text
        selectionColor: Util.alpha(Commons.Color.accent, 0.5)
        font.family: Style.font.family
        font.pixelSize: Style.font.body
        wrapMode: TextEdit.Wrap
        clip: true
        Keys.onEscapePressed: root.editDone()
        onTextChanged: if (activeFocus) root.set("extra", text)
        // bound by hand: typing would break a plain binding
        Connections {
          target: root
          function onModelIdChanged() { extraField.text = root.conf.extra || "" }
          function onDraftChanged() { if (root.draft.extra === undefined && !extraField.activeFocus) extraField.text = root.conf.extra || "" }
        }
        Component.onCompleted: text = root.conf.extra || ""
      }
      MouseArea { anchors.fill: parent; cursorShape: Qt.IBeamCursor; enabled: !extraField.activeFocus; onClicked: extraField.forceActiveFocus() }
    }
  }
}
