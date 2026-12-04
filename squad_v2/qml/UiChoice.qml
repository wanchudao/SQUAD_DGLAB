import QtQuick
import QtQuick.Controls
ComboBox {
    id: control
    property var selectedValue
    signal chosen(var value)
    implicitHeight: Theme.controlHeight
    implicitWidth: 170
    textRole: "label"
    valueRole: "value"
    font.family: Theme.font
    font.pixelSize: Theme.fontBody
    leftPadding: 14
    rightPadding: 30
    hoverEnabled: true
    function sync() {
        var found = -1
        for (var n = 0; n < count; n++) {
            var val = valueAt(n)
            if (typeof val === "object" ? JSON.stringify(val) === JSON.stringify(selectedValue) : val === selectedValue) { found = n; break }
        }
        currentIndex = found
    }
    onSelectedValueChanged: sync()
    onModelChanged: Qt.callLater(sync)
    Component.onCompleted: sync()
    onActivated: chosen(currentValue)
    contentItem: Text { text: control.displayText || (control.count ? "请选择" : "暂无可用项"); color: control.enabled ? Theme.text : Theme.faint; font: control.font; verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight }
    indicator: Image { x: control.width - 25; anchors.verticalCenter: parent.verticalCenter; width: 16; height: 16; source: "assets/down.svg"; sourceSize.width: 16; sourceSize.height: 16; opacity: .8 }
    background: Rectangle { radius: 10; color: control.down ? Theme.edge : Theme.panel; border.color: control.activeFocus ? Theme.accent : control.hovered ? "#46515a" : Theme.edge; border.width: 1 }
    delegate: ItemDelegate {
        required property var modelData
        required property int index
        width: control.width
        implicitHeight: 38
        contentItem: Text { text: modelData.label; color: Theme.text; font: control.font; elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter; leftPadding: 10 }
        background: Rectangle { radius: 6; color: highlighted ? Theme.edge : Theme.panel }
        highlighted: control.highlightedIndex === index
    }
    popup: Popup {
        y: control.height + 4
        width: control.width
        padding: 4
        implicitHeight: Math.min(320, contentItem.implicitHeight + 8)
        contentItem: ListView { clip: true; implicitHeight: contentHeight; model: control.popup.visible ? control.delegateModel : null; currentIndex: control.highlightedIndex; ScrollIndicator.vertical: ScrollIndicator {} }
        background: Rectangle { color: Theme.panel; border.color: Theme.edge; radius: 10 }
    }
}
