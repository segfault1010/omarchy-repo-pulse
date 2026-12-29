import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "RepoModel.js" as RepoModel

BarWidget {
  id: root
  moduleName: "dharmendra.repo-pulse"
  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  readonly property string ctlScriptPath: decodeURIComponent(String(Qt.resolvedUrl("repo-ctl.py")).replace(/^file:\/\//, ""))

  property bool popupOpen: false
  property bool dirtyOnly: false
  property bool addRowOpen: false
  property string filterQuery: ""
  property string addPathText: ""
  property var repos: []
  property bool scanning: false
  property string scanError: ""
  property string statusMessage: ""
  property bool statusIsError: false

  readonly property int dirtyCount: RepoModel.countDirtyRepos(root.repos)
  readonly property var visibleRepos: RepoModel.filterRepos(root.repos, root.filterQuery, root.dirtyOnly)

  function close() {
    popupOpen = false
    addRowOpen = false
  }

  function setStatus(msg, isError) {
    statusIsError = !!isError
    statusMessage = RepoModel.clampString(msg, 120)
    statusResetTimer.restart()
  }

  function refreshRepos() {
    if (scanProcess.running) return
    scanning = true
    scanError = ""
    scanProcess.buffer = ""
    scanProcess.command = ["python3", root.ctlScriptPath, "scan"]
    scanProcess.running = true
  }

  function addRepo(rawPath) {
    var trimmed = String(rawPath || "").trim()
    if (!trimmed || actionProcess.running) return
    actionProcess.actionKind = "add"
    actionProcess.buffer = ""
    actionProcess.command = ["python3", root.ctlScriptPath, "add", trimmed]
    actionProcess.running = true
  }

  function removeRepo(repoPath) {
    if (!repoPath || actionProcess.running) return
    actionProcess.actionKind = "remove"
    actionProcess.buffer = ""
    actionProcess.command = ["python3", root.ctlScriptPath, "remove", repoPath]
    actionProcess.running = true
  }

  function openInTerminal(repoPath) {
    if (!repoPath || actionProcess.running) return
    actionProcess.actionKind = "open-terminal"
    actionProcess.buffer = ""
    actionProcess.command = ["python3", root.ctlScriptPath, "open-terminal", repoPath]
    actionProcess.running = true
  }

  function openFolder(repoPath) {
    if (!repoPath || actionProcess.running) return
    actionProcess.actionKind = "open-dir"
    actionProcess.buffer = ""
    actionProcess.command = ["python3", root.ctlScriptPath, "open-dir", repoPath]
    actionProcess.running = true
  }

  function formatStatusChips(repo) {
    var parts = []
    if (repo.staged > 0) parts.push(strings.t("panel.state.staged").arg(Commons.I18n.formatNumber(repo.staged)))
    if (repo.modified > 0) parts.push(strings.t("panel.state.modified").arg(Commons.I18n.formatNumber(repo.modified)))
    if (repo.untracked > 0) parts.push(strings.t("panel.state.untracked").arg(Commons.I18n.formatNumber(repo.untracked)))
    if (repo.ahead > 0) parts.push("\u2191" + Commons.I18n.formatNumber(repo.ahead))
    if (repo.behind > 0) parts.push("\u2193" + Commons.I18n.formatNumber(repo.behind))
    if (repo.stashes > 0) {
      parts.push(strings.tn("panel.state.stash", repo.stashes).arg(Commons.I18n.formatNumber(repo.stashes)))
    }
    if (parts.length === 0) return strings.t("panel.state.clean")
    return parts.join(" \u00B7 ")
  }

  Translations {
    id: strings
    directory: Qt.resolvedUrl("i18n")
  }

  component PlainText: Text {
    textFormat: Text.PlainText
    font.family: Style.font.family
    color: Commons.Color.popups.text
  }

  Component.onCompleted: {
    if (root.repos.length === 0) {
      refreshRepos()
    }
  }

  onPopupOpenChanged: {
    if (popupOpen) {
      refreshRepos()
    } else {
      addRowOpen = false
    }
  }

  // Only poll while the popup is open — idle widget runs zero timers.
  Timer {
    id: liveRefreshTimer
    interval: 5000
    repeat: true
    running: root.popupOpen
    onTriggered: root.refreshRepos()
  }

  Timer {
    id: statusResetTimer
    interval: 3000
    repeat: false
    running: false
    onTriggered: {
      root.statusMessage = ""
      root.statusIsError = false
    }
  }

  Process {
    id: scanProcess
    property string buffer: ""
    stdout: SplitParser {
      splitMarker: ""
      onRead: function(chunk) {
        if (scanProcess.buffer.length < 131072) {
          scanProcess.buffer += chunk
        }
      }
    }
    onStarted: scanProcess.buffer = ""
    onExited: function(exitCode) {
      if (exitCode !== 0) {
        root.scanning = false
        root.scanError = strings.t("panel.status.error")
        return
      }
      var parsed = null
      try {
        parsed = JSON.parse(scanProcess.buffer)
      } catch (err) {
        root.scanning = false
        root.scanError = strings.t("panel.status.error")
        return
      }
      if (!parsed || parsed.ok !== true || !Array.isArray(parsed.repos)) {
        root.scanning = false
        root.scanError = strings.t("panel.status.error")
        return
      }
      root.repos = RepoModel.normalizeRepos(parsed.repos)
      root.scanning = false
    }
  }

  Process {
    id: actionProcess
    property string actionKind: ""
    property string buffer: ""
    stdout: SplitParser {
      splitMarker: ""
      onRead: function(chunk) {
        if (actionProcess.buffer.length < 8192) {
          actionProcess.buffer += chunk
        }
      }
    }
    onStarted: actionProcess.buffer = ""
    onExited: function(exitCode) {
      var res = null
      try {
        res = JSON.parse(actionProcess.buffer)
      } catch (err) {
        res = null
      }
      var reason = res && typeof res.reason === "string" ? res.reason : ""
      var repoName = res && typeof res.name === "string" ? res.name : ""

      if (actionProcess.actionKind === "add") {
        if (exitCode === 0 && res && res.ok) {
          root.addPathText = ""
          root.addRowOpen = false
          root.setStatus(strings.t("panel.status.added").arg(repoName), false)
          root.refreshRepos()
        } else if (reason === "already_watched") {
          root.setStatus(strings.t("panel.status.alreadyWatched"), true)
        } else {
          root.setStatus(strings.t("panel.status.notARepo"), true)
        }
      } else if (actionProcess.actionKind === "remove") {
        if (exitCode === 0 && res && res.ok) {
          root.setStatus(strings.t("panel.status.removed").arg(repoName), false)
          root.refreshRepos()
        }
      } else if (actionProcess.actionKind === "open-terminal") {
        if (exitCode === 0 && res && res.ok) {
          root.setStatus(strings.t("panel.status.openedTerminal").arg(repoName), false)
        } else {
          root.setStatus(strings.t("panel.status.notARepo"), true)
        }
      } else if (actionProcess.actionKind === "open-dir") {
        if (exitCode === 0 && res && res.ok) {
          root.setStatus(strings.t("panel.status.openedFolder").arg(repoName), false)
        } else {
          root.setStatus(strings.t("panel.status.notARepo"), true)
        }
      }
    }
  }

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: root.dirtyCount > 0
      ? "\u{F062C} " + Commons.I18n.formatNumber(root.dirtyCount)
      : "\u{F062C}"
    tooltipText: RepoModel.stripMarkup(
      root.dirtyCount > 0
        ? strings.tn("widget.tooltip.dirty", root.dirtyCount).arg(Commons.I18n.formatNumber(root.dirtyCount))
        : strings.t("widget.tooltip.clean")
    )
    onPressed: function(mouseButton) {
      if (mouseButton === Qt.RightButton) {
        root.refreshRepos()
      } else {
        root.popupOpen = !root.popupOpen
      }
    }
  }

  PopupCard {
    id: popup
    anchorItem: root
    bar: root.bar
    owner: root
    open: root.popupOpen
    contentWidth: popup.fittedContentWidth(Style.space(400))
    contentHeight: popup.fittedContentHeight(contentColumn.implicitHeight, Style.space(500))

    Column {
      id: contentColumn
      width: parent.width
      spacing: Style.space(10)

      // Header row
      Item {
        width: parent.width
        height: Math.max(titleRow.implicitHeight, headerActions.implicitHeight)

        Row {
          id: titleRow
          anchors.left: parent.left
          anchors.verticalCenter: parent.verticalCenter
          spacing: Style.space(8)

          PlainText {
            text: "\u{F062C}"
            font.pixelSize: Style.font.subtitle
            color: root.dirtyCount > 0 ? Commons.Color.accent : Commons.Color.muted
            anchors.verticalCenter: parent.verticalCenter
          }

          Column {
            spacing: Style.space(1)
            PlainText {
              text: strings.t("panel.title")
              font.pixelSize: Style.font.subtitle
              font.bold: true
            }
            PlainText {
              text: strings.tn("panel.subtitle", root.visibleRepos.length)
                .arg(Commons.I18n.formatNumber(root.visibleRepos.length))
              font.pixelSize: Style.font.caption
              color: Commons.Color.muted
            }
          }
        }

        Row {
          id: headerActions
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          spacing: Style.space(6)

          // Dirty / All toggle pill
          Rectangle {
            height: Style.space(26)
            width: scopeLabel.implicitWidth + Style.space(16)
            radius: Style.cornerRadius
            color: root.dirtyOnly ? Commons.Color.accent : Style.normalFill
            border.width: 1
            border.color: root.dirtyOnly ? Commons.Color.accent : Style.normalBorderColor

            PlainText {
              id: scopeLabel
              anchors.centerIn: parent
              text: root.dirtyOnly ? strings.t("panel.filter.dirty") : strings.t("panel.filter.all")
              font.pixelSize: Style.font.caption
              font.bold: true
              color: root.dirtyOnly ? Commons.Color.background : Commons.Color.popups.text
            }

            MouseArea {
              anchors.fill: parent
              cursorShape: Qt.PointingHandCursor
              onClicked: root.dirtyOnly = !root.dirtyOnly
            }
          }

          // Add repo toggle button
          Rectangle {
            width: Style.space(26)
            height: Style.space(26)
            radius: Style.cornerRadius
            color: root.addRowOpen
              ? Commons.Color.accent
              : (addBtnHover.hovered ? Style.hoverFill : Style.normalFill)
            border.width: 1
            border.color: root.addRowOpen
              ? Commons.Color.accent
              : (addBtnHover.hovered ? Style.hoverBorderColor : Style.normalBorderColor)

            PlainText {
              anchors.centerIn: parent
              text: "\u{F0415}"
              font.pixelSize: Style.font.body
              color: root.addRowOpen ? Commons.Color.background : Commons.Color.popups.text
            }

            HoverHandler { id: addBtnHover }
            MouseArea {
              anchors.fill: parent
              cursorShape: Qt.PointingHandCursor
              onClicked: root.addRowOpen = !root.addRowOpen
            }
          }

          // Refresh button
          Rectangle {
            width: Style.space(26)
            height: Style.space(26)
            radius: Style.cornerRadius
            color: refreshHover.hovered ? Style.hoverFill : Style.normalFill
            border.width: 1
            border.color: refreshHover.hovered ? Style.hoverBorderColor : Style.normalBorderColor

            PlainText {
              anchors.centerIn: parent
              text: "\u{F0450}"
              font.pixelSize: Style.font.body
              color: root.scanning ? Commons.Color.accent : Commons.Color.popups.text
              RotationAnimation on rotation {
                from: 0
                to: 360
                duration: 800
                loops: Animation.Infinite
                running: root.scanning
              }
            }

            HoverHandler { id: refreshHover }
            MouseArea {
              anchors.fill: parent
              cursorShape: Qt.PointingHandCursor
              onClicked: root.refreshRepos()
            }
          }
        }
      }

      // Add repository path row (shown when + is active)
      Row {
        width: parent.width
        spacing: Style.space(6)
        visible: root.addRowOpen

        Rectangle {
          width: parent.width - addConfirmBtn.width - Style.space(6)
          height: Style.space(32)
          radius: Style.cornerRadius
          color: Style.normalFill
          border.width: 1
          border.color: addInput.activeFocus ? Commons.Color.accent : Style.normalBorderColor

          TextInput {
            id: addInput
            anchors.fill: parent
            anchors.leftMargin: Style.space(10)
            anchors.rightMargin: Style.space(10)
            verticalAlignment: TextInput.AlignVCenter
            color: Commons.Color.popups.text
            font.family: Style.font.family
            font.pixelSize: Style.font.caption
            clip: true
            text: root.addPathText
            onTextChanged: root.addPathText = text
            Keys.onReturnPressed: root.addRepo(root.addPathText)

            PlainText {
              anchors.fill: parent
              verticalAlignment: Text.AlignVCenter
              text: strings.t("panel.add.placeholder")
              font.pixelSize: Style.font.caption
              color: Commons.Color.muted
              visible: !addInput.text
            }
          }
        }

        Rectangle {
          id: addConfirmBtn
          width: addConfirmLabel.implicitWidth + Style.space(18)
          height: Style.space(32)
          radius: Style.cornerRadius
          color: Commons.Color.accent

          PlainText {
            id: addConfirmLabel
            anchors.centerIn: parent
            text: strings.t("panel.add.confirm")
            font.pixelSize: Style.font.caption
            font.bold: true
            color: Commons.Color.background
          }

          MouseArea {
            anchors.fill: parent
            cursorShape: Qt.PointingHandCursor
            onClicked: root.addRepo(root.addPathText)
          }
        }
      }

      // Search filter input
      Rectangle {
        width: parent.width
        height: Style.space(32)
        radius: Style.cornerRadius
        color: Style.normalFill
        border.width: 1
        border.color: filterInput.activeFocus ? Commons.Color.accent : Style.normalBorderColor

        TextInput {
          id: filterInput
          anchors.fill: parent
          anchors.leftMargin: Style.space(10)
          anchors.rightMargin: Style.space(10)
          verticalAlignment: TextInput.AlignVCenter
          color: Commons.Color.popups.text
          font.family: Style.font.family
          font.pixelSize: Style.font.caption
          clip: true
          text: root.filterQuery
          onTextChanged: root.filterQuery = text

          PlainText {
            anchors.fill: parent
            verticalAlignment: Text.AlignVCenter
            text: strings.t("panel.filter.placeholder")
            font.pixelSize: Style.font.caption
            color: Commons.Color.muted
            visible: !filterInput.text
          }
        }
      }

      // Repository list
      Flickable {
        width: parent.width
        height: Math.min(listColumn.implicitHeight, Style.space(290))
        contentWidth: width
        contentHeight: listColumn.implicitHeight
        clip: true
        visible: root.visibleRepos.length > 0

        Column {
          id: listColumn
          width: parent.width
          spacing: Style.space(6)

          Repeater {
            model: root.visibleRepos

            delegate: Rectangle {
              id: repoCard
              required property var modelData

              width: listColumn.width
              height: repoInner.implicitHeight + Style.space(14)
              radius: Style.cornerRadius
              color: rowHover.hovered ? Style.hoverFill : Style.normalFill
              border.width: 1
              border.color: rowHover.hovered ? Style.hoverBorderColor : Style.normalBorderColor

              Behavior on color {
                ColorAnimation { duration: Style.duration(120); easing.type: Easing.OutCubic }
              }

              HoverHandler { id: rowHover }

              Item {
                id: repoInner
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                anchors.leftMargin: Style.space(10)
                anchors.rightMargin: Style.space(8)
                implicitHeight: Math.max(infoCol.implicitHeight, actionRow.implicitHeight)

                Column {
                  id: infoCol
                  anchors.left: parent.left
                  anchors.right: actionRow.left
                  anchors.rightMargin: Style.space(8)
                  anchors.verticalCenter: parent.verticalCenter
                  spacing: Style.space(3)

                  Row {
                    width: parent.width
                    spacing: Style.space(6)

                    PlainText {
                      text: modelData.name
                      font.pixelSize: Style.font.body
                      font.bold: true
                      elide: Text.ElideRight
                      width: Math.min(implicitWidth, Math.max(40, infoCol.width - branchPill.width - Style.space(8)))
                    }

                    Rectangle {
                      id: branchPill
                      anchors.verticalCenter: parent.verticalCenter
                      height: Style.space(18)
                      width: Math.min(branchLabel.implicitWidth + Style.space(10), Style.space(115))
                      radius: Style.cornerRadius
                      color: modelData.dirty ? Style.selectedFill : Style.normalFill
                      border.width: 1
                      border.color: modelData.dirty ? Commons.Color.accent : Style.normalBorderColor

                      PlainText {
                        id: branchLabel
                        anchors.centerIn: parent
                        width: Math.min(implicitWidth, parent.width - Style.space(8))
                        elide: Text.ElideRight
                        text: modelData.branch
                        font.pixelSize: Math.max(9, Style.font.caption - 1)
                        font.bold: modelData.dirty
                        color: modelData.dirty ? Commons.Color.accent : Commons.Color.muted
                      }
                    }
                  }

                  PlainText {
                    width: parent.width
                    elide: Text.ElideRight
                    font.pixelSize: Style.font.caption
                    color: modelData.dirty ? Commons.Color.accent : Commons.Color.muted
                    text: root.formatStatusChips(modelData)
                  }
                }

                Row {
                  id: actionRow
                  anchors.right: parent.right
                  anchors.verticalCenter: parent.verticalCenter
                  spacing: Style.space(4)

                  // Open in terminal
                  Rectangle {
                    width: Style.space(26)
                    height: Style.space(26)
                    radius: Style.cornerRadius
                    color: termHover.hovered ? Style.selectedFill : "transparent"

                    PlainText {
                      anchors.centerIn: parent
                      text: "\u{F018D}"
                      font.pixelSize: Style.font.body
                    }

                    HoverHandler { id: termHover }
                    MouseArea {
                      anchors.fill: parent
                      cursorShape: Qt.PointingHandCursor
                      onClicked: root.openInTerminal(modelData.path)
                    }
                  }

                  // Open folder
                  Rectangle {
                    width: Style.space(26)
                    height: Style.space(26)
                    radius: Style.cornerRadius
                    color: dirHover.hovered ? Style.selectedFill : "transparent"

                    PlainText {
                      anchors.centerIn: parent
                      text: "\u{F0770}"
                      font.pixelSize: Style.font.body
                    }

                    HoverHandler { id: dirHover }
                    MouseArea {
                      anchors.fill: parent
                      cursorShape: Qt.PointingHandCursor
                      onClicked: root.openFolder(modelData.path)
                    }
                  }

                  // Remove from watch list
                  Rectangle {
                    width: Style.space(26)
                    height: Style.space(26)
                    radius: Style.cornerRadius
                    color: rmHover.hovered ? Style.selectedFill : "transparent"

                    PlainText {
                      anchors.centerIn: parent
                      text: "\u{F0156}"
                      font.pixelSize: Style.font.body
                      color: Commons.Color.muted
                    }

                    HoverHandler { id: rmHover }
                    MouseArea {
                      anchors.fill: parent
                      cursorShape: Qt.PointingHandCursor
                      onClicked: root.removeRepo(modelData.path)
                    }
                  }
                }
              }
            }
          }
        }
      }

      // Empty state
      Column {
        width: parent.width
        spacing: Style.space(4)
        visible: root.visibleRepos.length === 0
        topPadding: Style.space(14)
        bottomPadding: Style.space(14)

        PlainText {
          anchors.horizontalCenter: parent.horizontalCenter
          text: root.scanError
            ? root.scanError
            : (root.dirtyOnly ? strings.t("panel.empty.dirty") : strings.t("panel.empty.all"))
          font.pixelSize: Style.font.body
          color: root.scanError ? Commons.Color.urgent : Commons.Color.muted
        }

        PlainText {
          anchors.horizontalCenter: parent.horizontalCenter
          visible: !root.dirtyOnly && !root.scanError
          text: strings.t("panel.empty.hint")
          font.pixelSize: Style.font.caption
          color: Commons.Color.muted
        }
      }

      // Status footer
      PlainText {
        width: parent.width
        visible: root.statusMessage !== ""
        text: root.statusMessage
        font.pixelSize: Style.font.caption
        color: root.statusIsError ? Commons.Color.urgent : Commons.Color.accent
        elide: Text.ElideRight
      }
    }
  }
}
