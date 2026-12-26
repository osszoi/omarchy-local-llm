import QtQuick
import qs.Commons
import qs.Commons as Commons

// parts: [{ value: 0..1, color }], left to right
Item {
  id: root
  property var parts: []
  implicitHeight: Style.space(5)

  Rectangle {
    anchors.fill: parent
    radius: height / 2
    color: Util.alpha(Commons.Color.popups.text, 0.12)
  }
  Row {
    anchors.fill: parent
    Repeater {
      model: root.parts
      Rectangle {
        required property var modelData
        width: Math.round(root.width * Math.max(0, Math.min(1, modelData.value)))
        height: root.height
        radius: height / 2
        color: modelData.color
      }
    }
  }
}
