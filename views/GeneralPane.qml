import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "../lib/Model.js" as Model

Column {
  id: root
  property var svc: null
  property var texts: null
  readonly property var shared: svc ? svc.shared : ({})
  property real ramDraft: -1
  property var servers: []
  readonly property real ram: ramDraft >= 0 ? ramDraft : shared.ram_reserve_mib || 6144

  signal logAsked()

  function set(key, value) {
    var change = {}
    change[key] = value
    svc.act("set-" + key, ["set", JSON.stringify(change)])
  }
  onSharedChanged: if (ramDraft === shared.ram_reserve_mib) ramDraft = -1

  onVisibleChanged: if (visible && svc) svc.act("mcp", ["mcp"], function (r) { root.servers = r })
  function flip(name) {
    servers = servers.map(s => s.name === name ? { name: name, on: !s.on } : s)
    set("claude_mcp", servers.filter(s => s.on).map(s => s.name))
  }

  spacing: Style.space(18)

  Column {
    width: parent.width
    spacing: Style.space(3)
    Label { text: root.texts.t("general.title"); font.bold: true; font.pixelSize: Math.round(Style.font.body * 1.35) }
    Label { width: parent.width; quiet: true; text: root.texts.t("general.reload") }
  }
  PanelSeparator { width: parent.width; foreground: Commons.Color.popups.text }

  Setting {
    id: ramSetting
    width: parent.width
    under: true
    title: root.texts.t("general.ram")
    help: root.texts.t("general.ramHelp")
    value: root.texts.t("list.size").arg(Commons.I18n.formatNumber(root.ram / 1024, 0))
    PanelSlider {
      x: -knobSize / 2
      width: ramSetting.width + knobSize
      height: Style.space(16)
      fillColor: Model.bright(Commons.Color.accent)
      knobColor: Commons.Color.popups.text
      trackColor: Util.alpha(Commons.Color.popups.text, 0.12)
      integer: true
      step: 1
      minimum: 2
      maximum: root.svc && root.svc.ram ? Math.max(8, Math.floor(root.svc.ram.total / 2048)) : 32
      value: root.ram / 1024
      onMoved: v => root.ramDraft = Math.round(v) * 1024
      onReleased: v => { root.ramDraft = Math.round(v) * 1024; root.set("ram_reserve_mib", root.ramDraft) }
    }
  }
  Setting {
    width: parent.width
    title: root.texts.t("general.idle")
    help: root.texts.t("general.idleHelp")
    ButtonGroup {
      focusable: false
      options: [15, 60, 240, 0].map(m => ({ value: String(m), label: m === 0 ? root.texts.t("idle.never") : m < 60 ? root.texts.t("idle.minutes").arg(m) : root.texts.t("idle.hours").arg(m / 60) }))
      value: String(root.shared.idle_minutes)
      onChanged: v => root.set("idle_minutes", Number(v))
    }
  }
  Repeater {
    model: [["auto_free", "autoFree"], ["autostart", "autostart"], ["notify", "notify"]]
    Setting {
      id: flag
      required property var modelData
      width: root.width
      title: root.texts.t("general." + modelData[1])
      help: root.texts.t("general." + modelData[1] + "Help")
      ToggleSwitch { checked: !!root.shared[flag.modelData[0]]; onToggled: root.set(flag.modelData[0], !root.shared[flag.modelData[0]]) }
    }
  }
  Setting {
    id: tools
    visible: root.servers.length > 0
    width: parent.width
    under: true
    title: root.texts.t("general.mcp")
    help: root.texts.t("general.mcpHelp")
    Flow {
      width: tools.width
      spacing: Style.space(8)
      Repeater {
        model: root.servers
        Button {
          required property var modelData
          bordered: true
          text: modelData.name
          selected: modelData.on
          enabled: !root.svc.doing["set-claude_mcp"]
          onClicked: root.flip(modelData.name)
        }
      }
    }
  }
  Setting {
    width: parent.width
    title: root.texts.t("general.hub")
    help: root.texts.t(root.svc && root.svc.signedIn ? "general.hubIn" : "general.hubOut")
    Button { visible: !!root.svc && !root.svc.signedIn; bordered: true; text: root.texts.t("general.signIn"); onClicked: root.svc.signIn() }
  }
  Setting {
    width: parent.width
    title: root.texts.t("general.engines")
    help: ["basalt", "magnitude"].map(function (name) {
      var e = root.svc && root.svc.engines[name]
      return root.texts.t("engine." + name) + ": " + (e && e.installed ? root.texts.t("general.engineReady").arg(e.port) : root.texts.t("general.engineMissing"))
    }).join("\n")
    Button { bordered: true; text: root.texts.t("model.log"); onClicked: root.logAsked() }
  }
}
