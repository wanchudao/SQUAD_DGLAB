import QtQuick
import QtQuick.Controls
TextField {
    id: control
    implicitHeight: Theme.controlHeight
    implicitWidth: 120
    leftPadding: 14; rightPadding: 14
    topPadding: 0; bottomPadding: 0
    verticalAlignment: TextInput.AlignVCenter
    color: Theme.text
    placeholderTextColor: Theme.faint
    selectionColor: Theme.accent
    selectedTextColor: "#14100a"
    font.family: Theme.font
    font.pixelSize: Theme.fontBody
    selectByMouse: true
    background: Rectangle { radius: 10; color: Theme.panel; border.color: control.activeFocus ? Theme.accent : Theme.edge; border.width: 1 }
}
