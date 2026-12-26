import QtQuick
import qs.Commons
import qs.Commons as Commons
import "../lib/Model.js" as Model

// title and help on the left, the control on the right, or under them when it's wide
Item {
  id: root
  property string title: ""
  property string help: ""
  property string value: ""
  property bool under: false
  default property alias control: holder.data

  implicitHeight: under ? words.implicitHeight + Style.space(7) + holder.childrenRect.height : Math.max(words.implicitHeight, holder.childrenRect.height)

  Column {
    id: words
    anchors { left: parent.left; right: root.under ? parent.right : holder.left; rightMargin: root.under ? 0 : Style.space(12) }
    y: root.under ? 0 : (root.height - height) / 2
    spacing: Style.space(2)
    Label { width: parent.width - (root.under ? valueText.width + Style.space(12) : 0); text: root.title; font.bold: true }
    Label { width: parent.width; text: root.help; quiet: true; wrapMode: Text.WordWrap; visible: text !== "" }
  }
  Label {
    id: valueText
    anchors.right: parent.right
    text: root.value
    color: Model.bright(Commons.Color.accent)
    font.bold: true
  }
  Item {
    id: holder
    x: root.under ? 0 : root.width - width
    y: root.under ? words.height + Style.space(7) : (root.height - height) / 2
    width: root.under ? root.width : childrenRect.width
    height: childrenRect.height
  }
}
