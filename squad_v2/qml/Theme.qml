pragma Singleton
import QtQuick
QtObject {
    property bool vehicle: false
    property string motion: "full"
    readonly property color background: "#0b0d0f"
    readonly property color surface: "#15181b"
    readonly property color panel: "#1d2125"
    readonly property color track: "#2b3035"
    readonly property color edge: "#2b3136"
    readonly property color text: "#f4f5f5"
    readonly property color muted: "#b6bcc0"
    readonly property color faint: "#90979c"
    property color accent: vehicle ? "#86b4d8" : "#f0a04b"
    Behavior on accent { ColorAnimation { duration: motion === "full" ? 400 : shortDuration } }
    readonly property color good: "#8dbb9f"
    readonly property color error: "#e07a6e"
    readonly property string font: "Microsoft YaHei UI"
    readonly property string mono: "Consolas"
    // One readable type scale for the whole desktop. Body copy is deliberately
    // 14 px at 100% DPI; only short metadata may use the 12 px micro level.
    readonly property int fontPage: 26
    readonly property int fontTitle: 21
    readonly property int fontSection: 17
    readonly property int fontBody: 14
    readonly property int fontSmall: 13
    readonly property int fontMicro: 12
    readonly property int fontNumeric: 16
    readonly property int controlHeight: 42
    readonly property int cardRadius: 16
    readonly property int pageGap: 18
    readonly property int shortDuration: motion === "off" ? 0 : motion === "reduced" ? 80 : 110
    readonly property int drawerDuration: motion === "off" ? 0 : motion === "reduced" ? 110 : 200
    function alpha(color, a) { return Qt.rgba(color.r, color.g, color.b, a) }
}
