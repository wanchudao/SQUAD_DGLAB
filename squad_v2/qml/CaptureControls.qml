import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

GridLayout {
    id: root
    property var config: ({})
    property bool compact: false
    property var patch: ({})
    readonly property string selectedMode: patch.capture_mode || config.capture_mode || "window"
    readonly property bool dirty: Object.keys(patch).length > 0
    property var targetValue: selectedMode === "monitor" ? {"monitor_device": config.monitor_device || ""} : {"window_process": config.window_process || "", "window_title": config.window_title || ""}
    columns: compact ? 2 : 1
    columnSpacing: 12; rowSpacing: 10
    onConfigChanged: { patch = ({}); targetValue = selectedMode === "monitor" ? {"monitor_device": config.monitor_device || ""} : {"window_process": config.window_process || "", "window_title": config.window_title || ""} }
    Rectangle {
        Layout.row: 0; Layout.column: 0; Layout.fillWidth: true
        Layout.columnSpan: root.compact ? 2 : 1
        implicitHeight: 38; color: Theme.panel; radius: 11
        RowLayout {
            anchors.fill: parent; anchors.margins: 3; spacing: 2
            Repeater {
                model: [{label:"游戏窗口", value:"window"}, {label:"显示器", value:"monitor"}]
                delegate: Button {
                    id: sourceMode
                    required property var modelData
                    Layout.fillWidth: true; Layout.fillHeight: true
                    enabled: !bridge.busy
                    hoverEnabled: true
                    onClicked: { root.patch = {capture_mode:modelData.value}; root.targetValue = null; bridge.refreshTargets(modelData.value) }
                    contentItem: Text { text: sourceMode.modelData.label; color: root.selectedMode === sourceMode.modelData.value ? "#111315" : Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontSmall; font.weight: root.selectedMode === sourceMode.modelData.value ? Font.DemiBold : Font.Normal; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                    background: Rectangle { radius: 8; color: root.selectedMode === sourceMode.modelData.value ? Theme.accent : sourceMode.hovered ? Theme.edge : "transparent"; opacity: sourceMode.enabled ? 1 : .45; border.width: sourceMode.activeFocus ? 1 : 0; border.color: Theme.text }
                    Accessible.name: modelData.label
                }
            }
        }
    }
    UiChoice {
        objectName: "captureTarget"
        Layout.fillWidth: true; Layout.row: 1; Layout.column: 0
        Layout.minimumWidth: 0
        model: bridge.targets
        selectedValue: root.targetValue
        enabled: !bridge.busy && count > 0
        onChosen: value => {
            var p = JSON.parse(JSON.stringify(root.patch)); p.capture_mode = root.selectedMode
            if (typeof value === "object" && value !== null) { for (var k in value) p[k] = value[k] }
            else if (root.selectedMode === "monitor") p.monitor_device = String(value)
            else { p.window_process = String(value); p.window_title = "" }
            root.patch = p; root.targetValue = value
        }
    }
    UiButton { text: "刷新"; Layout.row: root.compact ? 1 : 2; Layout.column: root.compact ? 1 : 0; Layout.fillWidth: !root.compact; onClicked: bridge.refreshTargets(root.selectedMode); enabled: !bridge.busy }
    UiButton { text: "应用来源"; Layout.fillWidth: true; Layout.row: root.compact ? 2 : 3; Layout.column: 0; Layout.columnSpan: root.compact ? 2 : 1; visible: root.dirty; enabled: !bridge.busy; onClicked: bridge.applyConfig(root.patch) }
    Text {
        Layout.fillWidth: true; Layout.row: root.compact ? 3 : 4; Layout.column: 0; Layout.columnSpan: root.compact ? 2 : 1
        text: root.dirty ? "来源尚未保存；应用后请手动开始。" : root.selectedMode === "window" ? "窗口模式支持后台采集。" : "显示器模式切出游戏时暂停。"
        color: root.dirty ? Theme.accent : Theme.faint
        font.family: Theme.font; font.pixelSize: Theme.fontMicro; wrapMode: Text.Wrap; lineHeight: 1.4
    }
}
