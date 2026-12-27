import QtQuick
import qs.Commons
import qs.Commons as Commons
import "../lib/Model.js" as Model

Rectangle {
  id: root
  property var model: ({})
  property var texts: null
  property bool selected: false
  property bool leaving: false
  readonly property bool alive: ["ready", "loading", "sleeping"].indexOf(model.state) >= 0
  signal picked()

  implicitHeight: column.implicitHeight + Style.space(16)
  color: selected ? Util.alpha(Commons.Color.accent, 0.28) : area.containsMouse ? Util.alpha(Commons.Color.popups.text, 0.05) : "transparent"

  Rectangle {
    visible: root.selected
    width: Style.space(3)
    height: parent.height
    color: Model.bright(Commons.Color.accent)
  }

  Column {
    id: column
    anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: Style.space(16); rightMargin: Style.space(16) }
    spacing: Style.space(4)

    Row {
      width: parent.width
      spacing: Style.space(7)
      Rectangle {
        id: dot
        visible: root.alive
        anchors.verticalCenter: parent.verticalCenter
        width: Style.space(7)
        height: width
        radius: width / 2
        color: Model.second(Commons.Color.warning)
        opacity: root.model.state === "ready" ? 1 : 0.5
      }
      Label {
        width: parent.width - (dot.visible ? dot.width + parent.spacing : 0)
        text: root.model.name || ""
        font.bold: true
      }
    }
    Row {
      spacing: Style.space(8)
      Chip { id: chip; engine: root.model.engine || ""; text: root.texts.t("engine." + root.model.engine) }
      Label {
        quiet: true
        anchors.verticalCenter: chip.verticalCenter
        text: root.leaving ? root.texts.t("model.deleting") : root.texts.t("list.size").arg(Commons.I18n.formatNumber(Model.gigabytes(root.model.size))) + (root.model.variant ? " · " + root.model.variant : "")
        width: Math.min(implicitWidth, column.width - chip.width - Style.space(8))
      }
    }
  }

  MouseArea {
    id: area
    anchors.fill: parent
    hoverEnabled: true
    cursorShape: Qt.PointingHandCursor
    onClicked: root.picked()
  }
}
