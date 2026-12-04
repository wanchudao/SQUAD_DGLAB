import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

ApplicationWindow {
    id: logWindow
    objectName: "logWindow"
    title: "SQUAD DG-LAB · 日志"
    flags: Qt.Window | Qt.WindowTitleHint | Qt.WindowSystemMenuHint
           | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint
    color: "#111315"
    palette.window: "#111315"
    palette.base: "#111315"
    palette.button: "#24282b"
    palette.buttonText: "#c5c9cd"
    palette.text: "#c5c9cd"
    palette.highlight: "#e88a25"
    palette.mid: "#2b2e30"
    visible: bridge.ui.logsVisible === true
    width: Math.min(bridge.ui.logWidth || 900, Screen.desktopAvailableWidth)
    height: Math.min(bridge.ui.logHeight || 540, Screen.desktopAvailableHeight)
    minimumWidth: Math.min(480, Screen.desktopAvailableWidth)
    minimumHeight: Math.min(320, Screen.desktopAvailableHeight)
    x: bridge.ui.logX === undefined ? Screen.virtualX + Math.max(0, (Screen.width - width) / 2) : bridge.ui.logX
    y: bridge.ui.logY === undefined ? Screen.virtualY + Math.max(0, (Screen.height - height) / 2) : bridge.ui.logY
    property bool following: true
    property bool componentReady: false
    property bool entered: false
    property bool updatingText: false
    property var logRows: bridge.logs
    property string locateMessage: ""

    function restoreGeometry() {
        var screens = Qt.application.screens
        if (!screens.length)
            return
        var chosen = screens[0]
        var savedX = bridge.ui.logX
        var savedY = bridge.ui.logY
        if (savedX !== undefined && savedY !== undefined) {
            for (var i = 0; i < screens.length; ++i) {
                var candidate = screens[i]
                if (savedX >= candidate.virtualX && savedX < candidate.virtualX + candidate.width
                        && savedY >= candidate.virtualY && savedY < candidate.virtualY + candidate.height) {
                    chosen = candidate
                    break
                }
            }
        }
        screen = chosen
        width = Math.min(bridge.ui.logWidth || 900, chosen.desktopAvailableWidth)
        height = Math.min(bridge.ui.logHeight || 540, chosen.desktopAvailableHeight)
        x = Math.max(chosen.virtualX, Math.min(savedX === undefined ? chosen.virtualX + (chosen.width - width) / 2 : savedX,
                                             chosen.virtualX + chosen.width - width))
        y = Math.max(chosen.virtualY, Math.min(savedY === undefined ? chosen.virtualY + (chosen.height - height) / 2 : savedY,
                                             chosen.virtualY + chosen.desktopAvailableHeight - height))
    }

    function saveGeometry() {
        if (!componentReady || !visible || visibility !== Window.Windowed)
            return
        bridge.setPreference("logWidth", Math.round(width))
        bridge.setPreference("logHeight", Math.round(height))
        bridge.setPreference("logX", Math.round(x))
        bridge.setPreference("logY", Math.round(y))
    }
    function lineText(row) {
        return "[" + String(row.seq) + "] " + String(row.text)
    }
    function followBottom() {
        flick.contentY = Math.max(0, flick.contentHeight - flick.height)
    }
    function updateText() {
        var previousY = flick.contentY
        var lines = []
        for (var i = 0; i < logRows.length; ++i)
            lines.push(lineText(logRows[i]))
        updatingText = true
        logText.text = lines.join("\n")
        Qt.callLater(function() {
            if (logWindow.following)
                logWindow.followBottom()
            else
                flick.contentY = Math.max(0, Math.min(previousY, flick.contentHeight - flick.height))
            logWindow.updatingText = false
        })
    }
    function locateError() {
        var lastError = -1
        for (var i = logRows.length - 1; i >= 0; --i) {
            var level = String(logRows[i].level || "").toUpperCase()
            if (level === "ERROR" || level === "CRITICAL" || level === "FATAL") {
                lastError = i
                break
            }
        }
        if (lastError < 0) {
            locateMessage = "当前显示范围内没有错误"
            return
        }
        following = false
        locateMessage = "已定位最近一条错误"
        var offset = 0
        for (var j = 0; j < lastError; ++j)
            offset += lineText(logRows[j]).length + 1
        logText.select(offset, offset + lineText(logRows[lastError]).length)
        var rect = logText.positionToRectangle(offset)
        flick.contentY = Math.max(0, Math.min(rect.y - 24, flick.contentHeight - flick.height))
    }
    onLogRowsChanged: updateText()
    onWidthChanged: geometrySave.restart()
    onHeightChanged: geometrySave.restart()
    onXChanged: geometrySave.restart()
    onYChanged: geometrySave.restart()
    onVisibleChanged: {
        entered = false
        if (visible)
            Qt.callLater(function() { logWindow.entered = true })
    }
    onClosing: function(close) {
        saveGeometry()
        bridge.setPreference("logsVisible", false)
        close.accepted = false
    }
    Component.onCompleted: {
        restoreGeometry()
        componentReady = true
        updateText()
    }
    Timer { id: geometrySave; interval: 400; onTriggered: logWindow.saveGeometry() }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0
        opacity: logWindow.entered ? 1 : 0
        Behavior on opacity { NumberAnimation { duration: bridge.ui.motion === "off" ? 0 : bridge.ui.motion === "reduced" ? 100 : 180 } }
        transform: Translate {
            y: logWindow.entered || bridge.ui.motion !== "full" ? 0 : 8
            Behavior on y { NumberAnimation { duration: bridge.ui.motion === "full" ? 180 : 0; easing.type: Easing.OutCubic } }
        }
        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: logWindow.width < 720 ? 112 : 64
            color: "#17191b"
            GridLayout {
                anchors.fill: parent
                anchors.margins: 14
                columns: logWindow.width < 720 ? 1 : 2
                columnSpacing: 8
                rowSpacing: 8
                Column {
                    Layout.fillWidth: true
                    spacing: 3
                    Text { text: "运行日志"; color: "#e5e6e7"; font.pixelSize: Theme.fontSection; font.weight: Font.DemiBold }
                    Text { text: logWindow.following ? "跟随最新记录" : "回看中 · 已暂停跟随"; color: "#92989d"; font.pixelSize: Theme.fontMicro }
                }
                RowLayout {
                    Layout.fillWidth: logWindow.width < 720
                    spacing: 8
                    Button {
                        text: "恢复跟随"
                        enabled: !logWindow.following
                        onClicked: { logWindow.following = true; logWindow.locateMessage = ""; logWindow.followBottom() }
                    }
                    Button { text: "定位错误"; onClicked: logWindow.locateError() }
                    Button { text: "导出"; onClicked: bridge.action("export_logs") }
                    Button { text: "清空显示"; onClicked: bridge.action("clear_log_view") }
                }
            }
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: "#2b2e30" }
        Flickable {
            id: flick
            objectName: "logFlickable"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            contentWidth: width
            onMovementStarted: logWindow.following = false
            TextArea.flickable: TextArea {
                id: logText
                objectName: "logText"
                readOnly: true
                selectByMouse: true
                persistentSelection: true
                wrapMode: TextEdit.WrapAnywhere
                color: "#c5c9cd"
                selectionColor: "#35546a"
                selectedTextColor: "#ffffff"
                font.family: "Consolas, Microsoft YaHei UI"
                font.pixelSize: Theme.fontSmall
                leftPadding: 16
                rightPadding: 16
                topPadding: 12
                bottomPadding: 18
                background: null
            }
            WheelHandler {
                onWheel: function(event) {
                    if (event.angleDelta.y > 0 || event.pixelDelta.y > 0)
                        logWindow.following = false
                    event.accepted = false
                }
            }
            ScrollBar.vertical: ScrollBar {
                onPressedChanged: if (pressed) logWindow.following = false
            }
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: "#2b2e30" }
        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 30
            color: "#17191b"
            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 14
                anchors.rightMargin: 14
                Text {
                    Layout.fillWidth: true
                    text: logWindow.locateMessage || "仅显示近期记录；清空显示不会删除轮换文件。可选中文字后按 Ctrl+C。"
                    color: "#7f878e"
                    elide: Text.ElideRight
                    font.pixelSize: Theme.fontMicro
                }
                Text { text: logWindow.logRows.length + " 条"; color: "#7f878e"; font.pixelSize: Theme.fontMicro }
            }
        }
    }
}
