import QtQuick
import qs.Commons
import qs.Commons as Commons

// a plain card in place of the shell's window, so tests put nothing on the screen
Rectangle {
  id: root
  property Item anchorItem: null
  property QtObject bar: null
  property var owner: null
  property bool open: false
  property bool popoutSwitching: false
  property bool popoutSwitchClosing: false
  property Item focusTarget: null
  property int padding: Style.spacing.popupPadding
  property int contentWidth: 100
  property int contentHeight: 100
  default property alias contentItem: holder.children

  function fittedContentWidth(w) { return Math.round(w) }
  function fittedContentHeight(h) { return Math.round(h + padding * 2) }
  function cappedContentHeight(h) { return Math.round(h) }

  objectName: "card"
  width: contentWidth
  height: contentHeight
  visible: open
  color: Commons.Color.popups.background
  border.width: 2
  border.color: Commons.Color.popups.border
  Item { id: holder; anchors { fill: parent; margins: root.padding + 2 } }
}
