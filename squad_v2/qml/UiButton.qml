import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
Button {
    id: control
    property bool primary: false
    property bool quiet: false
    property bool danger: false
    property string iconName: ""
    property string hint: ""
    property int buttonHeight: Theme.controlHeight
    implicitHeight: buttonHeight
    implicitWidth: Math.max(40, contents.implicitWidth + (quiet ? 18 : 28))
    padding: 0
    font.family: Theme.font
    font.pixelSize: Theme.fontBody
    hoverEnabled: true
    opacity: enabled ? 1 : .45
    contentItem: Item {
        implicitWidth: contents.implicitWidth
        implicitHeight: contents.implicitHeight
        RowLayout {
            id: contents
            anchors.centerIn: parent
            spacing: 8
            Image { source: control.iconName ? "assets/" + control.iconName + (control.primary ? "-ink.svg" : ".svg") : ""; visible: !!control.iconName; sourceSize.width: 18; sourceSize.height: 18; Layout.preferredWidth: 18; Layout.preferredHeight: 18; opacity: .92 }
            Text { text: control.text; color: control.primary ? "#14100a" : control.danger ? Theme.error : Theme.text; font: control.font; Layout.alignment: Qt.AlignVCenter; horizontalAlignment: Text.AlignHCenter }
        }
    }
    background: Rectangle {
        radius: 10
        color: control.primary ? (control.down ? Qt.darker(Theme.accent, 1.12) : control.hovered ? Qt.lighter(Theme.accent, 1.06) : Theme.accent)
                              : control.down ? Theme.edge : control.hovered ? Theme.panel : control.quiet ? "transparent" : "#20252a"
        border.width: control.primary ? 0 : control.quiet ? (control.activeFocus ? 1 : 0) : 1
        border.color: control.activeFocus ? Theme.accent : control.danger ? "#7a4b45" : control.hovered ? "#46515a" : "transparent"
        Behavior on color { ColorAnimation { duration: Theme.shortDuration } }
    }
    ToolTip.visible: hovered && hint.length > 0
    ToolTip.text: hint
    ToolTip.delay: 600
}
