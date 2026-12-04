import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
RowLayout {
    id: row
    property string label: ""
    property var value
    property real minimum: 0
    property real maximum: 200
    property bool integer: false
    property string suffix: ""
    signal edited(var number)
    spacing: 12
    implicitHeight: 42
    Text { text: row.label; color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontBody; Layout.fillWidth: true; wrapMode: Text.Wrap }
    UiField {
        id: field
        Layout.preferredWidth: 106
        horizontalAlignment: Text.AlignRight
        text: row.value === undefined || row.value === null ? "" : String(row.value)
        validator: DoubleValidator { bottom: row.minimum; top: row.maximum; decimals: row.integer ? 0 : 3; notation: DoubleValidator.StandardNotation; locale: "C" }
        inputMethodHints: Qt.ImhFormattedNumbersOnly
        onEditingFinished: { var n = Number(text); if (text.trim().length && isFinite(n)) row.edited(n) }
    }
    Text { text: row.suffix; visible: text.length > 0; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontSmall; Layout.preferredWidth: 28 }
}
