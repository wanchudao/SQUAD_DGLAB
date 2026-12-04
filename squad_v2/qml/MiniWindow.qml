import QtQuick
import QtQuick.Window
import QtQuick.Layouts

// Output-only overlay: no focus, no input and no activation. Two styles share
// the same native placement/transparency path and the same read-only state.
Window {
    id: miniWindow
    objectName: "miniWindow"
    title: "SQUAD DG-LAB · 只读状态"
    transientParent: null
    readonly property bool compact: (bridge.ui.miniStyle || "full") === "compact"
    readonly property bool warningVisible: !!state.error || (!state.phoneReady && state.running === true)
    width: compact ? 252 : 304
    height: compact ? (warningVisible ? 108 : 88) : (warningVisible ? 166 : 142)
    color: "transparent"
    flags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
           | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput
    property bool nativeReady: false
    property bool componentReady: false
    property string miniCorner: bridge.ui.miniCorner || "top-right"
    property int miniMonitor: bridge.ui.miniMonitor || 0
    property string lastCorner: ""
    property int lastMonitor: -1
    property string lastStyle: ""
    readonly property var state: bridge.view
    readonly property string eventText: state.currentFeedbackLabel || (state.running ? "无生效事件" : "等待开始")
    readonly property bool suppressionOutput: state.currentFeedbackEvent === "suppression" || state.currentFeedbackEvent === "bleeding_suppression"
    visible: nativeReady && bridge.ui.mini === true
    opacity: bridge.ui.miniOpacity === undefined ? .9 : bridge.ui.miniOpacity

    function configureNative() {
        if (!componentReady) return
        var result = bridge.registerMini(miniWindow)
        nativeReady = result !== undefined && result.ready === true
        if (!nativeReady && bridge.ui.mini === true) bridge.setPreference("mini", false)
    }
    Connections {
        target: bridge
        function onUiChanged() {
            var corner = bridge.ui.miniCorner || "top-right"
            var monitor = bridge.ui.miniMonitor || 0
            var style = bridge.ui.miniStyle || "full"
            var placementChanged = corner !== miniWindow.lastCorner || monitor !== miniWindow.lastMonitor || style !== miniWindow.lastStyle
            miniWindow.lastCorner = corner
            miniWindow.lastMonitor = monitor
            miniWindow.lastStyle = style
            if (miniWindow.componentReady && bridge.ui.mini === true
                    && (!miniWindow.nativeReady || placementChanged))
                miniWindow.configureNative()
        }
    }
    Component.onCompleted: {
        componentReady = true
        lastCorner = miniCorner
        lastMonitor = miniMonitor
        lastStyle = bridge.ui.miniStyle || "full"
        configureNative()
    }
    onClosing: function(close) { close.accepted = false }

    Rectangle {
        anchors.fill: parent
        radius: 12
        color: "#ee111417"
        border.color: "#30363b"
        border.width: 1
        Rectangle {
            anchors.top: parent.top; anchors.left: parent.left; anchors.right: parent.right
            anchors.margins: 1; height: 3; radius: 2
            color: miniWindow.state.mode === "vehicle" ? "#86b4d8" : "#f0a04b"
        }

        // Compact: exactly the current event and strength.
        ColumnLayout {
            anchors.fill: parent
            anchors.leftMargin: 16; anchors.rightMargin: 16; anchors.topMargin: 14; anchors.bottomMargin: 12
            spacing: 4
            visible: miniWindow.compact
            RowLayout {
                Layout.fillWidth: true
                Text { objectName: "miniCompactEvent"; Layout.fillWidth: true; text: miniWindow.eventText; color: "#f2f4f4"; font.family: "Microsoft YaHei UI"; font.pixelSize: 15; font.weight: Font.DemiBold; elide: Text.ElideRight }
                Text { text: miniWindow.state.mode === "vehicle" ? "载具" : "步兵"; color: "#98a0a5"; font.family: "Microsoft YaHei UI"; font.pixelSize: 12 }
            }
            RowLayout {
                Layout.fillWidth: true
                Text { objectName: "miniCompactStrength"; text: miniWindow.state.strength === undefined || miniWindow.state.strength === null ? "—" : String(miniWindow.state.strength); color: miniWindow.state.mode === "vehicle" ? "#86b4d8" : "#f0a04b"; font.family: "Segoe UI"; font.pixelSize: 30; font.weight: Font.DemiBold }
                Text { text: "当前强度"; color: "#98a0a5"; font.family: "Microsoft YaHei UI"; font.pixelSize: 12; Layout.alignment: Qt.AlignBottom; Layout.bottomMargin: 4 }
                Item { Layout.fillWidth: true }
                Rectangle { width: 7; height: 7; radius: 4; color: miniWindow.state.phoneReady ? "#8dbb9f" : "#737b81" }
            }
            Text {
                id: compactWarning
                objectName: "miniCompactWarning"
                Layout.fillWidth: true
                visible: miniWindow.warningVisible
                text: miniWindow.state.error || "APP 提交待确认"
                color: "#e0a47a"
                font.family: "Microsoft YaHei UI"
                font.pixelSize: 11
                elide: Text.ElideRight
            }
        }

        // Regular style keeps the previous status/strength/channel layout.
        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 16
            spacing: 7
            visible: !miniWindow.compact
            RowLayout {
                Layout.fillWidth: true
                Text { Layout.fillWidth: true; text: miniWindow.state.status || "等待状态"; color: "#eef0f0"; font.family: "Microsoft YaHei UI"; font.pixelSize: 16; font.weight: Font.DemiBold; elide: Text.ElideRight }
                Text { text: miniWindow.state.mode === "vehicle" ? "载具" : "步兵"; color: "#98a0a5"; font.family: "Microsoft YaHei UI"; font.pixelSize: 12 }
            }
            RowLayout {
                Layout.fillWidth: true
                Text { text: miniWindow.state.strength === undefined || miniWindow.state.strength === null ? "—" : String(miniWindow.state.strength); color: miniWindow.state.mode === "vehicle" ? "#86b4d8" : "#f0a04b"; font.family: "Segoe UI"; font.pixelSize: 30; font.weight: Font.DemiBold }
                Text { text: "请求目标"; color: "#98a0a5"; font.family: "Microsoft YaHei UI"; font.pixelSize: 12; Layout.alignment: Qt.AlignBottom; Layout.bottomMargin: 5 }
                Item { Layout.fillWidth: true }
                Column {
                    spacing: 4
                    Text { text: "A  " + (miniWindow.state.channelA || "—"); color: "#d5d9dc"; font.family: "Segoe UI"; font.pixelSize: 13 }
                    Text { text: "B  " + (miniWindow.state.channelB || "—"); color: "#d5d9dc"; font.family: "Segoe UI"; font.pixelSize: 13 }
                }
            }
            Text {
                objectName: "miniSuppressionStatus"
                Layout.fillWidth: true
                visible: miniWindow.suppressionOutput || (!!miniWindow.state.suppression && miniWindow.state.suppression.state === "present")
                text: miniWindow.suppressionOutput ? "当前反馈 · " + miniWindow.eventText : "识别 · 受压制（BETA）"
                color: "#d5d9dc"; font.family: "Microsoft YaHei UI"; font.pixelSize: 12; elide: Text.ElideRight
            }
            Text {
                id: warningRow
                Layout.fillWidth: true
                visible: miniWindow.warningVisible
                text: miniWindow.state.error || miniWindow.state.connectionLabel || "APP 提交待确认"
                color: "#e0a47a"
                elide: Text.ElideRight
                font.family: "Microsoft YaHei UI"
                font.pixelSize: 12
            }
        }
    }
}
