import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: page
    objectName: "logsPage"
    property var view: bridge.view || ({})
    property bool active: false
    property string levelFilter: "all"
    property bool following: true
    property bool paused: false
    property bool expanded: true
    property var snapshot: []
    property var filteredRows: []
    property int seenSequence: 0
    property int pendingCount: 0
    property string notice: ""
    spacing: 20

    function matches(row) {
        var level = String(row.level || "INFO").toUpperCase()
        return levelFilter === "all" || (levelFilter === "error" && (level === "ERROR" || level === "CRITICAL")) || (levelFilter === "warning" && (level === "WARNING" || level === "WARN")) || (levelFilter === "info" && (level === "INFO" || level === "DEBUG"))
    }
    function rebuild() {
        var result = []
        for (var i = 0; i < snapshot.length; ++i) if (matches(snapshot[i])) result.push(snapshot[i])
        filteredRows = result
        if (following && !paused) Qt.callLater(function() { logList.positionViewAtEnd() })
    }
    function incoming() {
        if (!active) return
        var rows = bridge.logs || []
        var latest = rows.length ? Number(rows[rows.length - 1].seq || 0) : 0
        var pending = 0
        for (var i = 0; i < rows.length; ++i) if (Number(rows[i].seq || 0) > seenSequence) ++pending
        if (paused || !following) pendingCount = pending
        else { seenSequence = latest; pendingCount = 0 }
        if (!paused) { snapshot = rows.slice(); rebuild() }
    }
    function resumeFollowing() {
        paused = false; following = true
        incoming()
        Qt.callLater(function() { logList.positionViewAtEnd() })
    }
    function locateError() {
        if (!paused) snapshot = (bridge.logs || []).slice()
        var index = -1
        for (var i = snapshot.length - 1; i >= 0; --i) {
            var level = String(snapshot[i].level || "").toUpperCase()
            if (level === "ERROR" || level === "CRITICAL") { index = i; break }
        }
        if (index < 0) { notice = paused ? "暂停快照中没有错误记录。" : "当前本机日志中没有错误记录。"; return }
        following = false; levelFilter = "error"; expanded = true; rebuild()
        Qt.callLater(function() { logList.currentIndex = filteredRows.length - 1; logList.positionViewAtIndex(logList.currentIndex, ListView.Center) })
        notice = "已定位最新错误记录。"
    }
    function rowMessage(text) { return String(text || "").replace(/^\d{2}:\d{2}:\d{2}\s+\[[^\]]+\]\s*/, "") }
    function rowTime(text) { var match = String(text || "").match(/^\d{2}:\d{2}:\d{2}/); return match ? match[0] : "—" }
    function levelLabel(level) {
        level = String(level || "INFO").toUpperCase()
        return level === "ERROR" || level === "CRITICAL" ? "错误" : level === "WARNING" || level === "WARN" ? "警告" : level === "DEBUG" ? "调试" : "信息"
    }
    onLevelFilterChanged: if (active) rebuild()
    onPausedChanged: incoming()
    onFollowingChanged: if (following && !paused) incoming()
    onActiveChanged: if (active) { incoming(); Qt.callLater(function() { logList.positionViewAtEnd() }) }
    Component.onCompleted: if (active) incoming()
    Connections { target: bridge; function onLogsChanged() { if (page.active) logDebounce.restart() } }
    // Log bursts can arrive many times per second. Coalescing them keeps the
    // list rebuild off the scroll path; the visible delay stays below 120 ms.
    Timer { id: logDebounce; interval: 120; repeat: false; onTriggered: page.incoming() }

    Rectangle {
        id: logCard
        Layout.fillWidth: true; Layout.fillHeight: true
        implicitHeight: page.expanded ? Math.max(520, logHeader.implicitHeight + 348) : Math.max(200, logHeader.implicitHeight + 50)
        Layout.minimumHeight: implicitHeight
        radius: 18; color: Theme.surface; border.color: Theme.edge
        clip: true
        ColumnLayout {
            anchors.fill: parent; anchors.margins: 1
            spacing: 0
            ColumnLayout {
                id: logHeader
                Layout.fillWidth: true; Layout.margins: 24
                spacing: 14
                RowLayout {
                    Layout.fillWidth: true; spacing: 12
                    Text { text: "全部记录"; color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.fontSection; font.weight: Font.DemiBold }
                    Text { text: page.filteredRows.length + " / " + page.snapshot.length; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontSmall }
                    Item { Layout.fillWidth: true }
                    UiButton { text: page.expanded ? "收起" : "展开"; quiet: true; font.pixelSize: Theme.fontBody; onClicked: page.expanded = !page.expanded }
                }
                Flow {
                    Layout.fillWidth: true; spacing: 8
                    Repeater {
                        model: [{value:"all",label:"全部"},{value:"info",label:"信息"},{value:"warning",label:"警告"},{value:"error",label:"错误"}]
                        delegate: UiButton {
                            required property var modelData
                            objectName: "logFilter_" + modelData.value
                            text: modelData.label; font.pixelSize: Theme.fontBody; primary: page.levelFilter === modelData.value
                            onClicked: { page.levelFilter = modelData.value; page.notice = "" }
                        }
                    }
                    UiButton { objectName: "locateLogError"; text: "定位错误"; font.pixelSize: Theme.fontBody; onClicked: page.locateError() }
                    UiButton { objectName: "followLogs"; text: page.following ? "跟随中" : "开启跟随"; font.pixelSize: Theme.fontBody; primary: page.following; onClicked: { if (page.following) page.following = false; else page.resumeFollowing() } }
                    UiButton { objectName: "pauseLogs"; text: page.paused ? "继续显示" : "暂停显示"; font.pixelSize: Theme.fontBody; primary: page.paused; onClicked: page.paused = !page.paused }
                    UiButton { objectName: "exportLogs"; text: "导出日志"; iconName: "export"; font.pixelSize: Theme.fontBody; enabled: !bridge.busy; onClicked: bridge.action("export_logs") }
                }
            }
            Rectangle { Layout.fillWidth: true; height: 1; color: Theme.edge }
            ListView {
                id: logList
                objectName: "logList"
                visible: page.expanded
                Layout.fillWidth: true; Layout.fillHeight: true
                clip: true
                model: page.filteredRows
                boundsBehavior: Flickable.StopAtBounds
                currentIndex: -1
                onMovementStarted: page.following = false
                WheelHandler {
                    target: null
                    acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
                    onWheel: event => {
                        if (event.angleDelta.y > 0 || event.pixelDelta.y > 0) page.following = false
                        event.accepted = false
                    }
                }
                ScrollBar.vertical: ScrollBar {
                    objectName: "logScrollBar"
                    onPressedChanged: if (pressed) page.following = false
                }
                delegate: Rectangle {
                    id: row
                    required property var modelData
                    required property int index
                    readonly property bool errorRow: String(modelData.level).toUpperCase() === "ERROR" || String(modelData.level).toUpperCase() === "CRITICAL"
                    width: logList.width
                    height: rowContent.implicitHeight + 24
                    color: ListView.isCurrentItem ? Theme.alpha(Theme.accent, 0.12) : errorRow ? "#241a19" : "transparent"
                    Rectangle { visible: row.errorRow; width: 3; height: parent.height; color: Theme.error }
                    RowLayout {
                        id: rowContent
                        anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: 24; rightMargin: 24; topMargin: 12 }
                        spacing: 14
                        Text { Layout.preferredWidth: 64; Layout.alignment: Qt.AlignTop; text: page.rowTime(row.modelData.text); color: Theme.faint; font.family: "Consolas"; font.pixelSize: Theme.fontMicro }
                        Text { Layout.preferredWidth: 36; Layout.alignment: Qt.AlignTop; text: page.levelLabel(row.modelData.level); color: row.errorRow ? Theme.error : text === "警告" ? "#c9a45c" : Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro }
                        TextEdit { Layout.fillWidth: true; readOnly: true; selectByMouse: true; text: page.rowMessage(row.modelData.text); color: row.errorRow ? "#e5bdb7" : "#c8cdd0"; font.family: Theme.font; font.pixelSize: Theme.fontSmall; wrapMode: TextEdit.Wrap; textFormat: TextEdit.PlainText }
                    }
                    Rectangle { height: 1; width: parent.width; anchors.bottom: parent.bottom; color: "#1e2123" }
                }
                Text { visible: logList.count === 0; anchors.centerIn: parent; width: parent.width - 48; text: page.levelFilter === "all" ? "暂无本机日志记录" : "当前筛选级别下没有记录"; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontBody }
            }
            Item { visible: !page.expanded; Layout.fillWidth: true; Layout.fillHeight: true }
            UiButton { visible: page.pendingCount > 0; Layout.alignment: Qt.AlignHCenter; Layout.margins: 12; text: page.pendingCount + " 条新日志 · 继续跟随"; font.pixelSize: Theme.fontBody; onClicked: page.resumeFollowing() }
            Text { visible: page.notice.length > 0 || page.paused; Layout.fillWidth: true; Layout.margins: 16; text: page.notice || "显示已暂停，本机日志仍继续记录。"; color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontBody; wrapMode: Text.Wrap }
        }
    }
    Text { visible: !!page.view.exportPath; Layout.fillWidth: true; text: "最近导出：" + (page.view.exportPath || ""); color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontBody; wrapMode: Text.WrapAnywhere }
}
