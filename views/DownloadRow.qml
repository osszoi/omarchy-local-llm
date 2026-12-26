import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "../lib/Model.js" as Model

Column {
  id: root
  property var download: ({})
  property var texts: null
  readonly property bool going: download.status === "downloading" || download.status === "verifying"
  signal asked(string what)

  spacing: Style.space(4)

  Row {
    width: parent.width
    spacing: Style.space(4)
    Label {
      width: parent.width - percent.implicitWidth - buttons.width - parent.spacing * 2
      anchors.verticalCenter: parent.verticalCenter
      text: root.download.name + (root.download.variant ? " " + root.download.variant : "")
    }
    Label {
      id: percent
      anchors.verticalCenter: parent.verticalCenter
      text: root.download.percent + "%"
      color: Model.bright(Commons.Color.accent)
    }
    Row {
      id: buttons
      Button {
        visible: root.download.status !== "verifying" && root.download.engine === "basalt"
        iconText: root.going ? "\u{F03E4}" : "\u{F040A}"
        tooltipText: root.texts.t(root.going ? "downloads.pause" : "downloads.resume")
        horizontalPadding: Style.space(5)
        verticalPadding: Style.space(2)
        onClicked: root.asked(root.going ? "pause" : "resume")
      }
      Button {
        iconText: "\u{F0156}"
        tooltipText: root.texts.t("downloads.cancel")
        horizontalPadding: Style.space(5)
        verticalPadding: Style.space(2)
        onClicked: root.asked("cancel")
      }
    }
  }
  Meter {
    width: parent.width
    parts: [{ value: root.download.percent / 100, color: root.going ? Model.bright(Commons.Color.accent) : Util.alpha(Commons.Color.popups.text, 0.4) }]
  }
  Label {
    quiet: true
    width: parent.width
    wrapMode: Text.WordWrap
    maximumLineCount: 3
    color: root.download.status === "error" ? Commons.Color.urgent : Util.alpha(Commons.Color.popups.text, 0.6)
    text: {
      var d = root.download
      if (d.status === "error") return d.error
      if (d.status === "verifying") return root.texts.t("downloads.verifying")
      if (d.status === "paused") return root.texts.t("downloads.paused")
      if (!d.bps) return root.texts.t("downloads.starting")
      var left = Model.timeLeft(d.size - d.done, d.bps)
      var speed = root.texts.t("downloads.speed").arg(Commons.I18n.formatNumber(d.bps / 1e6, 0))
      return left ? speed + " · " + root.texts.tn("left." + left.unit, left.count).arg(Commons.I18n.formatNumber(left.count)) : speed
    }
  }
}
