import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "lib/Model.js" as Model
import "views" as Views

Panel {
  id: root
  moduleName: "eduardo.local-llm"
  manageIpc: false

  property var anchorItem: null
  property var hostWidget: null
  property var svc: null

  readonly property color fg: Commons.Color.popups.text
  property string selected: ""
  // model, find, general or log
  property string page: "model"
  property string problem: ""
  // went wrong while closed, said on the next open
  property string missed: ""
  property string log: ""
  readonly property var model: svc ? Model.byId(svc.models, selected) : null
  readonly property bool noEngine: !!svc && svc.loaded && !svc.engines.basalt.installed && !svc.engines.magnitude.installed
  property var asking: null

  onOpenedChanged: {
    if (svc) svc.panelOpen = opened
    if (!opened) { asking = null; return }
    problem = missed
    missed = ""
    if (svc && svc.running) { selected = svc.running.id; page = "model" }
    Qt.callLater(root.focusKeys)
  }

  function focusKeys() { keys.forceActiveFocus() }
  function switchPanel(direction) {
    if (root.bar && typeof root.bar.switchPanelFrom === "function") return root.bar.switchPanelFrom(root.hostWidget || root, direction)
    return false
  }
  function pick(id) { selected = id; page = "model"; scroll.contentY = 0; focusKeys() }
  function openLog() { page = "log"; svc.act("log", ["log"], function (r) { root.log = r.text }) }

  function askDelete() {
    if (!model || !model.deletable || svc.doing["delete " + model.id]) return
    var where = model.files.length ? model.files.join("\n") : model.id
    asking = {
      text: strings.t("delete.confirm").arg(model.name + (model.variant ? " " + model.variant : "")).arg(Commons.I18n.formatNumber(Model.gigabytes(model.size))).arg(where),
      yes: strings.t("model.delete"), job: "delete " + model.id, args: ["delete", "--yes", "--", model.id]
    }
  }
  function askCancel(d) {
    asking = { text: strings.t("cancel.confirm").arg(Commons.I18n.formatNumber(Model.gigabytes(d.done))), yes: strings.t("model.delete"), job: "cancel " + d.key, args: ["download", "cancel", d.key] }
  }

  function goBack() {
    if (page === "find" && find.back()) return
    if (page !== "model") { page = "model"; search.text = ""; return }
    root.close()
  }

  Connections {
    target: root.svc
    function onProblem(text) { if (root.opened) root.problem = text; else root.missed = text }
    function onModelsChanged() { root.selected = Model.keepSelection(root.svc.models, root.selected, root.svc.running) }
  }

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  KeyboardPanel {
    id: panel
    anchorItem: root.anchorItem
    bar: root.bar
    owner: root.hostWidget || root
    open: root.opened
    popoutSwitching: root.popoutSwitching
    popoutSwitchClosing: root.popoutSwitchClosing
    focusTarget: keys
    padding: 0
    contentWidth: panel.fittedContentWidth(Style.space(800))
    contentHeight: panel.cappedContentHeight(Style.space(520))

    PanelKeyCatcher {
      id: keys
      anchors.fill: parent
      blocked: search.activeFocus || pane.editing || confirm.opened
      onMoveRequested: (dx, dy) => { if (dy && root.svc) root.pick(Model.step(root.svc.models, root.selected, dy)) }
      onReturnRequested: if (root.page === "model" && !pane.live) pane.toggleRun()
      onDeleteRequested: if (root.page === "model") root.askDelete()
      onCloseRequested: root.goBack()
      onTabRequested: direction => root.switchPanel(direction)
      onTextKey: text => {
        var k = text.toLowerCase()
        if (k === "/") search.forceActiveFocus()
        else if (k === "g") root.page = root.page === "general" ? "model" : "general"
        else if (root.page !== "model") return
        else if (k === "s") { if (pane.live) root.svc.stop() }
        else if (k === "c") pane.copyAll()
        else if (k === "o") pane.claude()
        else if (k === "t") pane.test()
      }

      Item {
        id: side
        width: Style.space(236)
        height: parent.height

        Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: Util.alpha(root.fg, 0.15) }

        TextField {
          id: search
          anchors { left: parent.left; right: parent.right; top: parent.top; margins: Style.space(12) }
          foreground: root.fg
          placeholderText: strings.t("search.placeholder")
          maximumLength: 300
          onTextEdited: { root.page = text.trim() ? "find" : "model"; typing.restart() }
          onAccepted: { typing.stop(); root.page = "find"; find.look(text) }
          Keys.onEscapePressed: { text = ""; root.page = "model"; root.focusKeys() }
          Keys.onDownPressed: root.focusKeys()
        }
        Timer { id: typing; interval: 500; onTriggered: if (search.text.trim()) find.look(search.text) }

        Flickable {
          id: list
          anchors { left: parent.left; right: parent.right; top: search.bottom; bottom: memory.top; topMargin: Style.space(12) }
          contentHeight: listColumn.implicitHeight
          clip: true
          boundsBehavior: Flickable.StopAtBounds
          WheelScroll { flickable: list }

          Column {
            id: listColumn
            width: list.width - 1

            PanelSectionHeader { x: Style.space(16); foreground: root.fg; text: strings.t("list.title"); bottomPadding: Style.space(6) }
            Views.Label {
              visible: !!root.svc && root.svc.loaded && root.svc.models.length === 0
              x: Style.space(16)
              width: parent.width - Style.space(32)
              quiet: true
              wrapMode: Text.WordWrap
              text: strings.t("list.empty")
            }
            Repeater {
              // by number, so a new answer every second doesn't rebuild rows under the mouse
              model: root.svc ? root.svc.models.length : 0
              Views.ModelRow {
                required property int index
                readonly property var modelData: root.svc.models[index] || ({})
                width: listColumn.width
                model: modelData
                texts: strings
                leaving: root.svc.doing["delete " + modelData.id] === true
                selected: root.page === "model" && root.selected === modelData.id
                onPicked: root.pick(modelData.id)
              }
            }
            Item { width: 1; height: Style.space(14); visible: downloads.visible }
            Column {
              id: downloads
              visible: !!root.svc && root.svc.downloads.length > 0
              x: Style.space(16)
              width: parent.width - Style.space(32)
              spacing: Style.space(10)
              PanelSectionHeader { foreground: root.fg; text: strings.t("downloads.title") }
              Repeater {
                model: root.svc ? root.svc.downloads.length : 0
                Views.DownloadRow {
                  required property int index
                  readonly property var modelData: root.svc.downloads[index] || ({ name: "", percent: 0, status: "" })
                  width: downloads.width
                  download: modelData
                  texts: strings
                  onAsked: what => what === "cancel" ? root.askCancel(modelData) : root.svc.act("download", ["download", what, modelData.key])
                }
              }
              Item { width: 1; height: Style.space(6) }
            }
          }
        }

        Item {
          id: memory
          anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
          height: memoryColumn.implicitHeight + Style.space(22)

          Rectangle { width: parent.width; height: 1; color: Util.alpha(root.fg, 0.15) }

          Column {
            id: memoryColumn
            anchors { left: parent.left; right: gear.left; verticalCenter: parent.verticalCenter; leftMargin: Style.space(16); rightMargin: Style.space(8) }
            spacing: Style.space(8)
            Repeater {
              model: ["gpu", "ram"]
              Column {
                id: pool
                required property string modelData
                readonly property var info: root.svc ? root.svc[modelData] : null
                readonly property real mine: root.svc && root.svc.running ? root.svc.running[modelData === "gpu" ? "vram" : "ram"] : 0
                visible: !!info
                width: memoryColumn.width
                spacing: Style.space(4)
                Item {
                  width: parent.width
                  implicitHeight: poolName.implicitHeight
                  Views.Label { id: poolName; quiet: true; text: strings.t(pool.modelData + ".title") }
                  Views.Label { anchors.right: parent.right; quiet: true; text: pool.info ? strings.t("memory.free").arg(Commons.I18n.formatNumber(Model.gibibytes(pool.info.free))) : "" }
                }
                Views.Meter {
                  width: parent.width
                  parts: pool.info ? [
                    { value: Math.max(0, pool.info.used - pool.mine) / pool.info.total, color: Util.alpha(root.fg, 0.4) },
                    { value: pool.mine / pool.info.total, color: Model.bright(Commons.Color.accent) }
                  ] : []
                }
              }
            }
          }
          Button {
            id: gear
            anchors { right: parent.right; rightMargin: Style.space(10); verticalCenter: parent.verticalCenter }
            iconText: "\u{F0493}"
            selected: root.page === "general"
            tooltipText: strings.t("general.open")
            horizontalPadding: Style.space(7)
            onClicked: { root.page = root.page === "general" ? "model" : "general"; root.focusKeys() }
          }
        }
      }

      Rectangle {
        id: strip
        anchors { left: side.right; right: parent.right; top: parent.top }
        height: visible ? stripText.implicitHeight + Style.space(16) : 0
        visible: root.problem !== ""
        color: Util.alpha(Commons.Color.urgent, 0.18)
        Views.Label {
          id: stripText
          anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: Style.space(24); rightMargin: Style.space(24) }
          wrapMode: Text.WordWrap
          maximumLineCount: 5
          text: root.problem
        }
        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.problem = "" }
      }

      Flickable {
        id: scroll
        anchors { left: side.right; right: parent.right; top: strip.bottom; bottom: hint.top }
        contentHeight: body.implicitHeight + Style.space(40)
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        WheelScroll { flickable: scroll }

        Item {
          id: body
          x: Style.space(24)
          y: Style.space(20)
          width: scroll.width - Style.space(48)
          implicitHeight: root.noEngine ? setup.implicitHeight : root.page === "find" ? find.implicitHeight : root.page === "general" ? general.implicitHeight
            : root.page === "log" ? logPage.implicitHeight : pane.implicitHeight

          Column {
            id: setup
            visible: root.noEngine
            width: parent.width
            spacing: Style.space(10)
            Views.Label { text: strings.t("setup.title"); font.bold: true; font.pixelSize: Math.round(Style.font.body * 1.35) }
            Views.Label { width: parent.width; wrapMode: Text.WordWrap; text: strings.t("setup.text") }
            Views.Label { width: parent.width; wrapMode: Text.WrapAnywhere; color: Model.bright(Commons.Color.accent); text: root.svc ? root.svc.cli + " setup --basalt ~/basalt" : "" }
          }
          Views.ModelPane {
            id: pane
            visible: !root.noEngine && root.page === "model" && !!root.model
            width: parent.width
            svc: root.svc
            texts: strings
            model: root.model
            failure: root.svc && root.svc.failed && root.svc.failed.id === root.selected ? root.svc.failed.error : ""
            onDeleteAsked: root.askDelete()
            onLogAsked: root.openLog()
            onEditDone: root.focusKeys()
            onLeaveAsked: root.close()
          }
          Views.Label {
            visible: !root.noEngine && root.page === "model" && !root.model && !!root.svc && root.svc.loaded
            width: parent.width
            quiet: true
            wrapMode: Text.WordWrap
            text: strings.t("model.nothing")
          }
          Views.FindPane {
            id: find
            visible: !root.noEngine && root.page === "find"
            width: parent.width
            svc: root.svc
            texts: strings
            onRepoChanged: scroll.contentY = 0
            onAdded: { search.text = ""; root.page = "model"; root.focusKeys() }
          }
          Views.GeneralPane {
            id: general
            visible: !root.noEngine && root.page === "general"
            width: parent.width
            svc: root.svc
            texts: strings
            onLogAsked: root.openLog()
          }
          Column {
            id: logPage
            visible: !root.noEngine && root.page === "log"
            width: parent.width
            spacing: Style.space(12)
            Button { iconText: "\u{F0141}"; text: strings.t("model.back"); horizontalPadding: Style.space(4); onClicked: root.page = "model" }
            Views.Label { text: strings.t("log.title"); font.bold: true }
            Views.Label { width: parent.width; quiet: true; wrapMode: Text.WrapAnywhere; elide: Text.ElideNone; text: root.log }
          }
        }
      }

      Item {
        id: hint
        readonly property bool saving: pane.visible && (pane.dirty || root.svc.doing.save === true)
        anchors { left: side.right; right: parent.right; bottom: parent.bottom }
        height: saving ? saveButton.implicitHeight + Style.space(20) : hintText.implicitHeight + Style.space(14)
        Rectangle { visible: hint.saving; width: parent.width; height: 1; color: Util.alpha(root.fg, 0.15) }
        Views.Label {
          id: hintText
          visible: !hint.saving
          anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: Style.space(24); rightMargin: Style.space(24) }
          quiet: true
          opacity: 0.75
          font.pixelSize: Style.font.caption
          text: strings.t("keys")
        }
        Views.Label {
          visible: hint.saving
          anchors { left: parent.left; right: saveButton.left; verticalCenter: parent.verticalCenter; leftMargin: Style.space(24); rightMargin: Style.space(12) }
          color: Commons.Color.urgent
          text: strings.t(pane.live ? "save.note" : "save.later")
        }
        Button {
          id: saveButton
          visible: hint.saving
          enabled: pane.dirty && root.svc.doing.save !== true
          anchors { right: parent.right; rightMargin: Style.space(24); verticalCenter: parent.verticalCenter }
          background: Commons.Color.accent
          iconText: "\u{F012C}"
          text: strings.t(root.svc && root.svc.doing.save ? "save.saving" : pane.live ? "save.reload" : "save.save")
          onClicked: { pane.save(); root.focusKeys() }
        }
      }

      ConfirmDialog {
        id: confirm
        anchors.fill: parent
        opened: !!root.asking
        background: Commons.Color.popups.background
        foreground: root.fg
        message: root.asking ? root.asking.text : ""
        cancelText: strings.t("keep")
        confirmText: root.asking ? root.asking.yes : ""
        onOpenedChanged: { selectedIndex = 0; if (opened) answer.forceActiveFocus(); else root.focusKeys() }
        onCanceled: root.asking = null
        onConfirmed: { var a = root.asking; root.asking = null; root.svc.act(a.job, a.args) }
        Item { id: answer; Keys.onPressed: event => { event.accepted = confirm.handleKey(event) } }
      }
    }
  }
}
