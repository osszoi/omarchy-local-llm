import QtQuick
import qs.Commons
import qs.Commons as Commons

Text {
  property bool quiet: false

  textFormat: Text.PlainText
  color: quiet ? Util.alpha(Commons.Color.popups.text, 0.6) : Commons.Color.popups.text
  font.family: Style.font.family
  font.pixelSize: quiet ? Style.font.bodySmall : Style.font.body
  elide: Text.ElideRight
}
