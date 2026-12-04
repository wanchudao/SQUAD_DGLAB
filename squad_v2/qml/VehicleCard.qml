import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: root
    objectName: "vehicleCard"
    property var view: ({})
    signal configurePart(string key)
    readonly property var partList: [{key:"hull",label:"车体"}, {key:"ammo",label:"弹药架"}, {key:"turret",label:"炮塔"}, {key:"engine",label:"发动机"}, {key:"mobility",label:"车轮／履带"}]
    function part(key) { var parts = view.components || []; for (var n=0; n<parts.length; n++) if (parts[n].key === key) return parts[n]; return ({}) }
    function valueLabel(part) { if (part.value === null || part.value === undefined) return part.readable === false ? "暂不可读" : "未显示"; return typeof part.value === "string" ? part.value : String(part.value) + "%" }
    implicitHeight: column.implicitHeight + 40
    color: Theme.surface; radius: 18
    ColumnLayout {
        id: column; x: 24; y: 20; width: parent.width - 48; spacing: 12
        RowLayout {
            Layout.fillWidth: true
            Text { text: "载具读数"; color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.fontSection; font.weight: Font.DemiBold; Layout.fillWidth: true }
            Text { text: root.view.role === "gunner" ? "驾驶员来源" : "本机 HUD"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro }
        }
        ColumnLayout {
            Layout.fillWidth: true; spacing: 2
            Repeater {
                model: root.partList
                delegate: Item {
                    id: partRow
                    required property var modelData
                    property var moduleState: root.part(modelData.key)
                    Layout.fillWidth: true; implicitHeight: 37
                    RowLayout {
                        anchors.fill: parent; spacing: 10
                        Text { text: partRow.modelData.label; color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontSmall; Layout.preferredWidth: 72 }
                        Rectangle {
                            Layout.fillWidth: true; Layout.preferredHeight: 5; radius: 3; color: Theme.edge
                            Rectangle { width: parent.width * Math.max(0, Math.min(1, partRow.moduleState.ratio === null || partRow.moduleState.ratio === undefined ? 0 : partRow.moduleState.ratio)); height: parent.height; radius: 3; color: partRow.moduleState.low ? Theme.error : Theme.accent; visible: partRow.moduleState.readable === true }
                        }
                        Text { text: root.valueLabel(partRow.moduleState); color: partRow.moduleState.readable !== true ? Theme.faint : partRow.moduleState.low ? Theme.error : Theme.text; font.family: Theme.font; font.pixelSize: Theme.fontSmall; Layout.preferredWidth: 59; horizontalAlignment: Text.AlignRight }
                        UiButton { text: "设置"; quiet: true; buttonHeight: 28; onClicked: root.configurePart(partRow.modelData.key) }
                    }
                }
            }
        }
        Text { text: "仅显示可读模块；缺失或不确定读数保留为未显示／暂不可读。"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.fillWidth: true; wrapMode: Text.Wrap }
    }
}
