import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "lib/Model.js" as Model

BarWidget {
  id: root
  moduleName: "eduardo.local-llm"

  property var svc: bar && bar.shell ? bar.shell.serviceFor("eduardo.local-llm") : null
  property var running: svc ? svc.running : null
  readonly property string label: Model.barLabel(running)
  readonly property bool shown: !!running || root.setting("showWhenIdle", true)

  readonly property bool opened: panelLoader.item ? panelLoader.item.opened === true : false
  readonly property bool popoutSwitchClosing: panelLoader.item ? panelLoader.item.popoutSwitchClosing === true : false
  function open() { if (panelLoader.item) panelLoader.item.open() }
  function close() { if (panelLoader.item) panelLoader.item.close() }
  function toggle() { if (panelLoader.item) panelLoader.item.toggle() }
  function closeForPopoutSwitch() { if (panelLoader.item) panelLoader.item.closeForPopoutSwitch() }

  function injectPanel() {
    var p = panelLoader.item
    if (!p) return
    p.bar = root.bar
    p.settings = root.settings
    p.anchorItem = root
    p.hostWidget = root
    p.svc = root.svc
  }
  onSvcChanged: injectPanel()
  onSettingsChanged: injectPanel()
  onBarChanged: injectPanel()

  visible: shown
  implicitWidth: shown ? button.implicitWidth : 0
  implicitHeight: button.implicitHeight

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  Loader {
    id: panelLoader
    source: Qt.resolvedUrl("Panel.qml")
    visible: false
    onLoaded: { root.injectPanel(); Qt.callLater(root.injectPanel) }
  }

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: "\u{F09D1}" + (root.label ? " " + root.label : "")
    dimmed: !root.running || root.running.phase === "sleeping"
    tooltipText: {
      var r = root.running
      if (!r) return strings.t("bar.idle")
      var name = Model.plain(r.name)
      var line = r.phase === "loading" ? strings.t("bar.loading").arg(name)
        : r.phase === "sleeping" ? strings.t("bar.sleeping").arg(name)
        : r.busy && r.speed > 0 ? strings.t("bar.speed").arg(name).arg(Commons.I18n.formatNumber(r.speed, 0))
        : strings.t("bar.ready").arg(name)
      return line + "\n" + strings.t("bar.stop")
    }
    onPressed: function (mouseButton) {
      if (mouseButton === Qt.RightButton) { if (root.svc && root.running) root.svc.stop() }
      else root.toggle()
    }
  }
}
