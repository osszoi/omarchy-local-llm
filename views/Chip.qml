import QtQuick
import qs.Commons
import qs.Commons as Commons
import "../lib/Model.js" as Model

Rectangle {
  id: root
  property string engine: ""
  property string text: ""
  readonly property color tint: engine === "basalt" ? Model.bright(Commons.Color.accent) : Model.second(Commons.Color.warning)

  implicitWidth: label.implicitWidth + Style.space(10)
  implicitHeight: label.implicitHeight + Style.space(3)
  radius: Style.cornerRadius
  color: Util.alpha(tint, 0.08)
  border.width: 1
  border.color: Util.alpha(tint, 0.5)

  Label {
    id: label
    anchors.centerIn: parent
    text: root.text
    color: root.tint
    font.pixelSize: Style.font.caption
  }
}
