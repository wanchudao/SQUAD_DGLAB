import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: root
    objectName: "previewCard"
    property var view: ({})
    property var config: ({})
    property bool showPreview: true
    implicitHeight: content.implicitHeight + 42
    color: Theme.surface
    radius: 18
    ColumnLayout {
        id: content
        x: 24; y: 20; width: parent.width - 48
        spacing: 16
        RowLayout {
            Layout.fillWidth: true
            Text { text: "识别来源"; color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.fontSection; font.weight: Font.DemiBold; Layout.fillWidth: true }
            UiToggle { objectName: "previewToggle"; Layout.preferredWidth: 150; Layout.minimumWidth: 138; text: "显示预览"; checkedValue: root.showPreview; onChanged: value => bridge.setPreference("preview", value) }
        }
        Item {
            id: previewArea
            Layout.fillWidth: true
            Layout.preferredHeight: root.showPreview ? Math.max(188, Math.min(260, width * .43)) : 0
            opacity: root.showPreview ? 1 : 0
            clip: true
            Rectangle {
                anchors.fill: parent; color: "#0c0e0f"; radius: 14
                Image {
                    id: frame
                    anchors.fill: parent
                    anchors.margins: 8
                    source: root.showPreview && bridge.previewUrl ? bridge.previewUrl : ""
                    cache: false
                    fillMode: Image.PreserveAspectFit
                    asynchronous: true
                    retainWhileLoading: true
                }
                Column {
                    anchors.centerIn: parent; width: parent.width - 40; spacing: 9
                    visible: !frame.source.toString().length || frame.status === Image.Error
                    Image { anchors.horizontalCenter: parent.horizontalCenter; source: "assets/eye.svg"; sourceSize.width: 24; sourceSize.height: 24; opacity: .45 }
                    Text { text: "等待有效画面"; color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontBody; width: parent.width; horizontalAlignment: Text.AlignHCenter }
                    Text { text: "选定来源并手动开始后显示真实画面"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; width: parent.width; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap }
                }
                Repeater {
                    model: 4
                    delegate: Rectangle {
                        required property int index
                        x: index % 2 ? parent.width - 28 : 14
                        y: index < 2 ? 14 : parent.height - 28
                        width: 14; height: 14; color: "transparent"; border.color: "#333a3e"
                        Rectangle { width: 12; height: 12; color: "#0c0e0f"; x: index % 2 ? -1 : 3; y: index < 2 ? 3 : -1; visible: !frame.source.toString().length }
                        visible: !frame.source.toString().length
                    }
                }
            }
        }
        Text { visible: !root.showPreview; text: "预览已收起 · 识别状态仍显示在上方"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontSmall; Layout.fillWidth: true; wrapMode: Text.Wrap }
        CaptureControls { Layout.fillWidth: true; config: root.config; compact: width >= 430 }
        Rectangle { Layout.fillWidth: true; height: 1; color: Theme.edge; opacity: .65 }
        RowLayout {
            Layout.fillWidth: true; spacing: 8
            Rectangle { width: 5; height: 5; radius: 3; color: root.view.running ? Theme.accent : Theme.faint }
            Text { text: root.view.sourceCaption || "尚未采集"; color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.fillWidth: true; wrapMode: Text.Wrap }
        }
    }
}
