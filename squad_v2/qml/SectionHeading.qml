import QtQuick
import QtQuick.Layouts
ColumnLayout {
    property string title: ""
    property string caption: ""
    spacing: 10
    Layout.fillWidth: true
    Rectangle { Layout.fillWidth: true; height: 1; color: Theme.edge }
    RowLayout {
        Layout.fillWidth: true
        spacing: 12
        Text { text: title; color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.fontSection; font.weight: Font.DemiBold; Layout.fillWidth: true; wrapMode: Text.Wrap }
        Text { text: caption; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; wrapMode: Text.Wrap; horizontalAlignment: Text.AlignRight }
    }
}
