import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
Button {
    id: control
    property bool checkedValue: false
    signal changed(bool value)
    implicitHeight: 38
    implicitWidth: content.implicitWidth
    padding: 0
    hoverEnabled: true
    onClicked: changed(!checkedValue)
    opacity: enabled ? 1 : .45
    contentItem: RowLayout {
        id: content
        spacing: 12
        Text { text: control.text; color: control.enabled ? (control.hovered ? Theme.text : Theme.muted) : Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontBody; Layout.fillWidth: true; wrapMode: Text.Wrap }
        Rectangle {
            implicitWidth: 42; implicitHeight: 24; radius: 12
            color: control.checkedValue ? Theme.accent : Theme.track
            border.width: control.activeFocus ? 1 : 0; border.color: Theme.text
            Rectangle { width: 18; height: 18; radius: 9; y: 3; x: control.checkedValue ? 21 : 3; color: control.checkedValue ? "#14100a" : "#aeb6bc"; Behavior on x { NumberAnimation { duration: Theme.shortDuration } } }
            Behavior on color { ColorAnimation { duration: Theme.shortDuration } }
        }
    }
    background: Item {}
}
