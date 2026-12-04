import QtQuick
import QtQuick.Layouts
RowLayout {
    id: row
    property string label: "波形"
    property var value
    property var waveforms: []
    signal edited(var waveform)
    spacing: 12
    implicitHeight: 42
    Text { text: row.label; color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontBody; Layout.fillWidth: true }
    UiChoice { Layout.preferredWidth: 240; Layout.minimumWidth: 150; Layout.maximumWidth: 300; model: row.waveforms; selectedValue: row.value; onChosen: value => row.edited(value) }
}
