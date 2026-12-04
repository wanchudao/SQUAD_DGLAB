import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// One fixed suppression model. The visible body deliberately stays minimal:
// name, selected state and the single green recommendation badge. P/N and
// risks live in the overlay tooltip so rows remain scannable.
Button {
    id: option
    objectName: "suppressionModelOption_" + (modelData && modelData.value ? modelData.value : "unknown")
    property var modelData: null
    property bool selected: false
    property bool optionEnabled: true
    signal chosen(string modelId)

    readonly property string modelId: modelData && modelData.value !== undefined ? String(modelData.value) : ""
    readonly property string modelLabel: modelData && modelData.label !== undefined ? String(modelData.label) : modelId
    readonly property string performanceP: modelData && modelData.p !== undefined ? String(modelData.p) : ""
    readonly property string performanceN: modelData && modelData.n !== undefined ? String(modelData.n) : ""
    readonly property bool recommended: modelData && modelData.recommended === true
    readonly property var warnings: modelData && modelData.warnings !== undefined && modelData.warnings !== null ? modelData.warnings : []
    readonly property bool hasTipInfo: performanceP.length > 0 || performanceN.length > 0 || warnings.length > 0
    // activeFocus (not only visualFocus) is intentional: programmatic and
    // keyboard tab focus must both expose the same risk tooltip.
    readonly property bool tipVisible: hasTipInfo && (hovered || activeFocus)

    implicitHeight: 58
    padding: 0
    leftPadding: 12
    rightPadding: 12
    hoverEnabled: true
    activeFocusOnTab: true
    opacity: optionEnabled ? 1 : .62
    Accessible.role: Accessible.RadioButton
    Accessible.name: modelLabel
    Accessible.description: (recommended ? "优先尝试。" : "") + warnings.join(" ")
    Accessible.checkable: true
    Accessible.checked: selected

    onClicked: {
        if (optionEnabled && modelId.length > 0)
            option.chosen(modelId)
    }

    contentItem: RowLayout {
        spacing: 12
        Item {
            implicitWidth: 18
            implicitHeight: 18
            Rectangle {
                anchors.fill: parent
                radius: 9
                color: "transparent"
                border.width: 1
                border.color: option.selected ? Theme.accent : option.hovered ? Theme.muted : "#5b6166"
                Rectangle {
                    anchors.centerIn: parent
                    width: 8
                    height: 8
                    radius: 4
                    color: Theme.accent
                    visible: option.selected
                }
            }
        }
        Text {
            text: option.modelLabel
            color: option.optionEnabled ? Theme.text : Theme.muted
            font.family: Theme.font
            font.pixelSize: Theme.fontBody
            font.weight: option.selected ? Font.DemiBold : Font.Normal
            Layout.fillWidth: true
            elide: Text.ElideRight
        }
        Rectangle {
            objectName: "suppressionModelRecommended_" + option.modelId
            visible: option.recommended
            implicitWidth: recommendedText.implicitWidth + 16
            implicitHeight: 22
            radius: 11
            color: Theme.alpha(Theme.good, .14)
            border.width: 1
            border.color: Theme.alpha(Theme.good, .55)
            Text {
                id: recommendedText
                anchors.centerIn: parent
                text: "优先尝试"
                color: Theme.good
                font.family: Theme.font
                font.pixelSize: Theme.fontMicro
                font.weight: Font.DemiBold
            }
        }
        Image {
            visible: option.optionEnabled && option.selected
            source: "assets/check.svg"
            sourceSize.width: 14
            sourceSize.height: 14
            Layout.preferredWidth: 14
            Layout.preferredHeight: 14
            opacity: .9
        }
    }

    background: Rectangle {
        radius: 11
        color: option.selected ? Theme.alpha(Theme.accent, .11)
                              : option.hovered ? Theme.panel : "#181a1c"
        border.width: 1
        border.color: option.activeFocus ? Theme.text
                    : option.selected ? Theme.accent
                    : option.hovered ? "#454b4f" : Theme.edge
        Behavior on color { ColorAnimation { duration: Theme.shortDuration } }
        Behavior on border.color { ColorAnimation { duration: Theme.shortDuration } }
    }

    // A popup parented to the window overlay never gets clipped by the
    // feedback ScrollView or the narrow settings drawer.
    Popup {
        id: tipPopup
        objectName: "suppressionModelTip_" + option.modelId
        parent: Overlay.overlay
        z: 1000
        width: Math.min(376, parent ? parent.width - 24 : 376)
        height: tipLayout.implicitHeight + 28
        padding: 14
        modal: false
        dim: false
        focus: false
        closePolicy: Popup.NoAutoClose
        visible: option.tipVisible && option.visible
        x: {
            if (!parent)
                return 0
            var point = option.mapToItem(parent, 0, 0)
            return Math.max(12, Math.min(parent.width - width - 12,
                                         point.x + option.width - width))
        }
        y: {
            if (!parent)
                return 0
            var point = option.mapToItem(parent, 0, 0)
            var above = point.y - height - 8
            if (above >= 12)
                return above
            return Math.max(12, Math.min(parent.height - height - 12,
                                         point.y + option.height + 8))
        }
        contentItem: ColumnLayout {
            id: tipLayout
            spacing: 8
            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                Text {
                    text: "压制检出率（P）"
                    color: Theme.muted
                    font.family: Theme.font
                    font.pixelSize: Theme.fontSmall
                    Layout.fillWidth: true
                }
                Text {
                    objectName: "suppressionModelTipP_" + option.modelId
                    text: option.performanceP.length > 0 ? option.performanceP : "—"
                    color: Theme.text
                    font.family: Theme.font
                    font.pixelSize: Theme.fontBody
                    font.weight: Font.DemiBold
                }
                Text {
                    text: "越高越好"
                    color: Theme.faint
                    font.family: Theme.font
                    font.pixelSize: Theme.fontMicro
                }
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                Text {
                    text: "正常画面识别率（N）"
                    color: Theme.muted
                    font.family: Theme.font
                    font.pixelSize: Theme.fontSmall
                    Layout.fillWidth: true
                }
                Text {
                    objectName: "suppressionModelTipN_" + option.modelId
                    text: option.performanceN.length > 0 ? option.performanceN : "—"
                    color: Theme.text
                    font.family: Theme.font
                    font.pixelSize: Theme.fontBody
                    font.weight: Font.DemiBold
                }
                Text {
                    text: "越高越好"
                    color: Theme.faint
                    font.family: Theme.font
                    font.pixelSize: Theme.fontMicro
                }
            }
            Rectangle {
                Layout.fillWidth: true
                height: 1
                color: Theme.edge
                visible: option.warnings.length > 0
            }
            Repeater {
                model: option.warnings
                delegate: Text {
                    required property string modelData
                    required property int index
                    objectName: "suppressionModelTipWarning_" + option.modelId + "_" + index
                    Layout.fillWidth: true
                    text: modelData
                    color: Theme.error
                    font.family: Theme.font
                    font.pixelSize: Theme.fontSmall
                    lineHeight: 1.35
                    wrapMode: Text.Wrap
                    textFormat: Text.PlainText
                }
            }
        }
        background: Rectangle {
            color: "#1d2022"
            radius: 12
            border.width: 1
            border.color: "#3c454a"
        }
    }
}
