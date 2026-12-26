import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "../lib/Model.js" as Model

// search results, and the versions of the one picked
Column {
  id: root
  property var svc: null
  property var texts: null
  property string words: ""
  property string engine: "all"
  property var results: null
  property var repo: null
  property string picked: ""
  property string trouble: ""
  // answers can come back after the person moved on
  property int turn: 0
  readonly property bool busy: !!svc && (svc.doing.search === true || svc.doing.versions === true)
  readonly property var version: repo ? repo.versions.find(v => v.file === picked) || null : null
  readonly property bool have: !!version && Model.haveVersion(svc.models, version)

  signal added()

  function look(text) {
    words = text.trim()
    trouble = ""
    repo = null
    if (Model.isLink(words)) { open(words); return }
    if (words.length < 2) { results = null; return }
    var mine = ++turn
    if (svc.doing.search) { waiting = true; return }
    svc.act("search", ["search", "--engine", engine, "--", words], function (r) {
      if (root.next()) return
      if (mine !== root.turn) return
      if (r.link) root.open(r.file ? r.repo + ":" + r.file : r.repo)
      else root.results = r.results
    }, function (why) { if (!root.next() && mine === root.turn) root.trouble = why })
  }
  property bool waiting: false
  function next() {
    if (!waiting) return false
    waiting = false
    Qt.callLater(root.look, root.words)
    return true
  }

  function open(link) {
    var mine = ++turn
    trouble = ""
    svc.act("versions", ["versions", "--", link], function (r) {
      if (mine !== root.turn) return
      root.repo = r
      root.picked = r.pick
    }, function (why) { if (mine === root.turn) root.trouble = why })
  }

  function back() {
    turn++
    trouble = ""
    if (!repo || results === null) return false
    repo = null
    return true
  }

  function download() {
    if (!version || have || version.fit === "no") return
    trouble = ""
    svc.act("add", ["add", "--rev", repo.rev, "--", repo.repo, version.file], function () { root.added() }, function (why) { root.trouble = why })
  }

  spacing: Style.space(14)

  Item {
    visible: !root.repo
    width: parent.width
    implicitHeight: filter.implicitHeight
    Label { anchors.verticalCenter: parent.verticalCenter; text: root.texts.t("search.title"); font.bold: true; font.pixelSize: Math.round(Style.font.body * 1.35) }
    ButtonGroup {
      id: filter
      anchors.right: parent.right
      focusable: false
      options: [{ value: "all", label: root.texts.t("search.all") }, { value: "basalt", label: root.texts.t("engine.basalt") }, { value: "magnitude", label: root.texts.t("engine.magnitude") }]
      value: root.engine
      onChanged: v => { root.engine = v; root.look(root.words) }
    }
  }

  Label { visible: root.busy; quiet: true; text: root.texts.t(root.svc && root.svc.doing.versions ? "find.busy" : "search.busy") }
  Label { visible: root.trouble !== ""; width: parent.width; wrapMode: Text.WordWrap; color: Commons.Color.urgent; text: root.trouble }
  Label { visible: !root.busy && !root.repo && !root.trouble && !!root.results && root.results.length === 0; quiet: true; text: root.texts.t("search.none") }

  Column {
    visible: !root.repo && !!root.results
    width: parent.width
    opacity: root.busy ? 0.5 : 1
    Repeater {
      model: root.repo ? [] : root.results || []
      Rectangle {
        id: hit
        required property var modelData
        width: parent.width
        height: hitWords.implicitHeight + Style.space(14)
        color: hitArea.containsMouse ? Util.alpha(Commons.Color.popups.text, 0.07) : "transparent"
        Column {
          id: hitWords
          anchors { left: parent.left; right: hitChip.left; verticalCenter: parent.verticalCenter; leftMargin: Style.space(8); rightMargin: Style.space(10) }
          spacing: Style.space(2)
          Label { width: parent.width; text: hit.modelData.name; font.bold: true }
          Label { width: parent.width; quiet: true; text: root.texts.t("search.meta").arg(hit.modelData.author).arg(Model.compact(hit.modelData.downloads)).arg(hit.modelData.updated) }
        }
        Chip { id: hitChip; anchors { right: parent.right; rightMargin: Style.space(8); verticalCenter: parent.verticalCenter } engine: hit.modelData.engine; text: root.texts.t("engine." + hit.modelData.engine) }
        MouseArea { id: hitArea; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: root.open(hit.modelData.repo) }
      }
    }
  }

  Column {
    visible: !!root.repo
    width: parent.width
    spacing: Style.space(14)

    Button {
      visible: root.results !== null
      iconText: "\u{F0141}"
      text: root.texts.t("find.back")
      horizontalPadding: Style.space(4)
      onClicked: root.back()
    }
    Item {
      width: parent.width
      implicitHeight: Math.max(repoWords.implicitHeight, page.implicitHeight)
      Column {
        id: repoWords
        anchors { left: parent.left; right: page.left; rightMargin: Style.space(12) }
        spacing: Style.space(3)
        Label { width: parent.width; text: root.repo ? root.repo.name : ""; font.bold: true; font.pixelSize: Math.round(Style.font.body * 1.35); wrapMode: Text.WordWrap; maximumLineCount: 2 }
        Label {
          width: parent.width
          quiet: true
          text: root.repo ? root.texts.t("find.meta").arg(root.repo.author).arg(Model.compact(root.repo.downloads)).arg(Model.compact(root.repo.likes)).arg(root.repo.updated) : ""
        }
      }
      Button { id: page; anchors.right: parent.right; bordered: true; iconText: "\u{F03CC}"; text: root.texts.t("find.page"); onClicked: root.svc.openPage(root.repo.url) }
    }
    Label { visible: !!root.repo && root.repo.gated; width: parent.width; wrapMode: Text.WordWrap; color: Commons.Color.urgent; text: root.texts.t("find.gated") }
    PanelSeparator { width: parent.width; foreground: Commons.Color.popups.text }
    Column {
      width: parent.width
      spacing: Style.space(2)
      Label { text: root.texts.t("find.versions"); font.bold: true }
      Label { width: parent.width; quiet: true; wrapMode: Text.WordWrap; text: root.texts.t("find.help") }
      Label { visible: text !== ""; width: parent.width; quiet: true; wrapMode: Text.WordWrap; text: root.repo ? root.repo.note : "" }
    }
    Column {
      width: parent.width
      Repeater {
        model: root.repo ? root.repo.versions : []
        Rectangle {
          id: row
          required property var modelData
          readonly property bool on: modelData.file === root.picked
          width: parent.width
          height: Style.space(30)
          color: on ? Util.alpha(Commons.Color.accent, 0.28) : rowArea.containsMouse ? Util.alpha(Commons.Color.popups.text, 0.07) : "transparent"
          Rectangle { visible: row.on; width: Style.space(3); height: parent.height; color: Model.bright(Commons.Color.accent) }
          Row {
            anchors { fill: parent; leftMargin: Style.space(12); rightMargin: Style.space(8) }
            Label { width: parent.width * 0.32; height: parent.height; verticalAlignment: Text.AlignVCenter; text: row.modelData.label; font.bold: row.on }
            Label { width: parent.width * 0.16; height: parent.height; verticalAlignment: Text.AlignVCenter; text: root.texts.t("list.size").arg(Commons.I18n.formatNumber(Model.gigabytes(row.modelData.size))) }
            Label {
              width: parent.width * 0.52
              height: parent.height
              verticalAlignment: Text.AlignVCenter
              horizontalAlignment: Text.AlignRight
              quiet: true
              color: row.modelData.fit === "fits" ? Model.second(Commons.Color.warning) : row.modelData.fit === "tight" ? Util.alpha(Commons.Color.popups.text, 0.7) : Commons.Color.urgent
              text: {
                if (Model.haveVersion(root.svc.models, row.modelData)) return root.texts.t("find.have")
                if (row.modelData.fit === "fits" && row.modelData.tps > 0) return root.texts.t("find.speed").arg(Commons.I18n.formatNumber(row.modelData.tps))
                return root.texts.t(row.modelData.fit === "fits" && row.modelData.engine === "basalt" ? "fit.fitsGuess" : "fit." + row.modelData.fit)
              }
            }
          }
          MouseArea { id: rowArea; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: root.picked = row.modelData.file }
        }
      }
    }
    Item {
      width: parent.width
      implicitHeight: get.implicitHeight
      Label { quiet: true; anchors.verticalCenter: parent.verticalCenter; text: root.svc ? root.texts.t("find.disk").arg(Commons.I18n.formatNumber(Model.gigabytes(root.svc.disk))) : "" }
      Button {
        id: get
        anchors.right: parent.right
        enabled: !!root.version && !root.have && root.version.fit !== "no" && !root.svc.doing.add
        opacity: enabled ? 1 : 0.5
        background: Commons.Color.accent
        iconText: "\u{F01DA}"
        text: root.have ? root.texts.t("find.have") : root.svc && root.svc.doing.add ? root.texts.t("find.adding")
          : root.texts.t("find.download").arg(Commons.I18n.formatNumber(Model.gigabytes(root.version ? root.version.size : 0)))
        onClicked: root.download()
      }
    }
  }
}
