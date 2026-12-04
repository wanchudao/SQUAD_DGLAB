import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Shared by the feedback page and the settings drawer. The three model IDs
// always come from the backend; labels and P/N wording are never inferred here.
ColumnLayout {
    id: control
    required property string selectedModel
    property bool choiceEnabled: true
    property bool draftMode: false
    property bool draftDirty: false
    property bool suppressionEnabled: false
    property bool guideOpen: false
    signal chosen(string modelId)

    readonly property var modelEntries: bridge.suppressionModels || []
    readonly property var liveInfo: bridge.view && bridge.view.suppression ? bridge.view.suppression : ({})
    readonly property bool prefixSupported: bridge.showThunderPrefix !== undefined
                                                && typeof bridge.setShowThunderPrefix === "function"
    readonly property bool showPrefix: bridge.showThunderPrefix === undefined ? true : !!bridge.showThunderPrefix
    readonly property string runtimeLabel: liveInfo.model_label !== undefined && liveInfo.model_label !== null
                                            ? String(liveInfo.model_label)
                                            : liveInfo.label !== undefined && liveInfo.label !== null
                                               ? String(liveInfo.label) : "—"
    readonly property string loadedStateText: {
        if (liveInfo.model_ready === true) return "已加载"
        if (liveInfo.state === "loading") return "加载中"
        if (liveInfo.state === "error") return "加载失败"
        if (liveInfo.state === "unavailable") return "不可用"
        return "未加载"
    }
    readonly property color loadedStateColor: {
        if (liveInfo.model_ready === true) return Theme.text
        if (liveInfo.state === "loading") return Theme.accent
        if (liveInfo.state === "error") return Theme.error
        return Theme.faint
    }
    readonly property bool runningLock: !!(bridge.view && bridge.view.running)
    readonly property int guideRiskCount: {
        var count = 0
        for (var modelIndex = 0; modelIndex < modelEntries.length; ++modelIndex) {
            var entries = control.guideEntries(modelEntries[modelIndex])
            for (var entryIndex = 0; entryIndex < entries.length; ++entryIndex)
                if (entries[entryIndex].warning === true)
                    ++count
        }
        return count
    }
    readonly property string selectionChip: draftMode
                                            ? (draftDirty ? "草稿 · 尚未保存" : "草稿")
                                            : runningLock ? "设置已保存 · 运行中" : "设置已保存"
    readonly property string disabledHint: {
        if (!bridge.view || !control.choiceEnabled) {
            if (bridge.busy) return "正在应用设置，暂时不能切换模型。"
            if (bridge.view && bridge.view.pure) return "纯接收模式不加载本机模型。"
            if (control.runningLock) return "停止识别后即可切换模型。"
            return "当前状态下不可切换模型。"
        }
        return ""
    }
    readonly property string applyBehaviorText: {
        if (control.suppressionEnabled)
            return "新模型加载成功后会保存选择。请手动开始识别。"
        return "识别关闭时会保存所选模型，开启识别后加载。"
    }
    spacing: 10

    function guideEntries(entry) {
        var guide = entry && entry.guide !== undefined ? entry.guide : []
        // Accept the older single-string shape while the backend rolls forward.
        if (typeof guide === "string")
            return [{text: guide, warning: false}]
        if (!guide || typeof guide.length !== "number")
            return []
        var rows = []
        for (var index = 0; index < guide.length; ++index) {
            var item = guide[index]
            if (typeof item === "string")
                rows.push({text: item, warning: false})
            else if (item && item.text !== undefined)
                rows.push({text: String(item.text), warning: item.warning === true})
        }
        return rows
    }
    function stateColor(state) {
        if (state === "error") return Theme.error
        if (state === "present") return Theme.accent
        if (state === "ready") return Theme.accent
        if (state === "loading") return Theme.muted
        return Theme.faint
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 10
        Text {
            text: "压制识别模型（BETA）"
            color: Theme.muted
            font.family: Theme.font
            font.pixelSize: Theme.fontSmall
        }
        Item { Layout.fillWidth: true }
        Rectangle {
            visible: control.selectionChip.length > 0
            implicitWidth: selectionChipText.implicitWidth + 14
            implicitHeight: 21
            radius: 10
            color: control.draftMode && control.draftDirty ? Theme.alpha(Theme.accent, .13) : Theme.panel
            border.width: 1
            border.color: control.draftMode && control.draftDirty ? Theme.alpha(Theme.accent, .5) : Theme.edge
            Text {
                id: selectionChipText
                anchors.centerIn: parent
                text: control.selectionChip
                color: control.draftMode && control.draftDirty ? Theme.accent : Theme.faint
                font.family: Theme.font
                font.pixelSize: Theme.fontMicro
            }
        }
    }
    Text {
        Layout.fillWidth: true
        text: "两款雷霆 2.0 都可能把自己射击地面产生的扬尘误报为压制。悬浮或用 Tab 聚焦选项可查看检出率和已知风险。"
        color: Theme.faint
        font.family: Theme.font
        font.pixelSize: Theme.fontMicro
        wrapMode: Text.Wrap
        lineHeight: 1.4
    }

    Item {
        id: selectorShim
        objectName: "suppressionModelSelect"
        Layout.fillWidth: true
        implicitHeight: modelOptions.implicitHeight
        property int count: control.modelEntries.length
        signal chosen(string modelId)
        ColumnLayout {
            id: modelOptions
            objectName: "suppressionModelOptions"
            anchors.fill: parent
            spacing: 7
            Repeater {
                id: modelOptionsRepeater
                objectName: "suppressionModelRepeater"
                model: control.modelEntries
                delegate: SuppressionModelOption {
                    required property int index
                    Layout.fillWidth: true
                    modelData: control.modelEntries[index]
                    selected: control.selectedModel === modelData.value
                    optionEnabled: control.choiceEnabled
                    onChosen: modelId => selectorShim.chosen(modelId)
                }
            }
        }
        onChosen: modelId => {
            if (control.choiceEnabled && modelId !== control.selectedModel)
                control.chosen(modelId)
        }
    }

    Rectangle {
        Layout.fillWidth: true
        height: 1
        color: Theme.edge
        opacity: .75
    }

    UiToggle {
        objectName: "showThunderPrefixToggle"
        Layout.fillWidth: true
        text: "显示雷霆 2.0 前缀"
        checkedValue: control.showPrefix
        enabled: control.prefixSupported
        onChanged: value => {
            if (control.prefixSupported)
                bridge.setShowThunderPrefix(value)
        }
    }
    Text {
        Layout.fillWidth: true
        visible: control.prefixSupported
        text: "只切换名称与状态显示前缀，不写入模型配置，也不改变识别结果。"
        color: Theme.faint
        font.family: Theme.font
        font.pixelSize: Theme.fontMicro
        wrapMode: Text.Wrap
        lineHeight: 1.35
    }

    Rectangle {
        Layout.fillWidth: true
        implicitHeight: backendStatus.implicitHeight + 20
        radius: 9
        color: "#101214"
        border.width: 1
        border.color: Theme.edge
        RowLayout {
            id: backendStatus
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
            spacing: 8
            Rectangle {
                width: 6
                height: 6
                radius: 3
                color: control.stateColor(control.liveInfo.state)
            }
            Text {
                text: "实际加载"
                color: Theme.faint
                font.family: Theme.font
                font.pixelSize: Theme.fontMicro
            }
            Text {
                text: control.runtimeLabel
                color: Theme.muted
                font.family: Theme.font
                font.pixelSize: Theme.fontMicro
                font.weight: Font.DemiBold
                Layout.fillWidth: true
                elide: Text.ElideRight
            }
            Text {
                objectName: "suppressionLoadedState"
                text: control.loadedStateText
                color: control.loadedStateColor
                font.family: Theme.font
                font.pixelSize: Theme.fontMicro
                font.weight: Font.DemiBold
            }
            Text {
                text: control.liveInfo.caption || "等待状态"
                color: control.liveInfo.state === "error" ? Theme.error : Theme.faint
                font.family: Theme.font
                font.pixelSize: Theme.fontMicro
                elide: Text.ElideRight
            }
        }
    }
    Text {
        Layout.fillWidth: true
        visible: control.disabledHint.length > 0
        text: control.disabledHint
        color: control.runningLock ? Theme.accent : Theme.faint
        font.family: Theme.font
        font.pixelSize: Theme.fontMicro
        wrapMode: Text.Wrap
        lineHeight: 1.4
    }
    Text {
        Layout.fillWidth: true
        visible: !control.runningLock
        text: control.applyBehaviorText
        color: control.draftMode && control.draftDirty ? Theme.accent : Theme.faint
        font.family: Theme.font
        font.pixelSize: Theme.fontMicro
        wrapMode: Text.Wrap
        lineHeight: 1.4
    }

    UiButton {
        objectName: "suppressionModelGuideToggle"
        text: control.guideOpen ? "收起模型选择指南" : "展开模型选择指南"
        iconName: control.guideOpen ? "minus" : "down"
        quiet: true
        buttonHeight: 30
        onClicked: control.guideOpen = !control.guideOpen
    }
    ColumnLayout {
        visible: control.guideOpen
        Layout.fillWidth: true
        spacing: 12
        Text {
            Layout.fillWidth: true
            text: bridge.suppressionGuideIntro || ""
            color: Theme.muted
            font.family: Theme.font
            font.pixelSize: Theme.fontSmall
            lineHeight: 1.4
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
        }
        Repeater {
            model: control.modelEntries
            delegate: ColumnLayout {
                id: guideModel
                required property var modelData
                Layout.fillWidth: true
                spacing: 6
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Text {
                        Layout.fillWidth: true
                        text: guideModel.modelData.label + (guideModel.modelData.value === "s00" ? "｜经典模式" : "")
                        color: Theme.text
                        font.family: Theme.font
                        font.pixelSize: Theme.fontSmall
                        font.weight: Font.DemiBold
                        wrapMode: Text.Wrap
                    }
                    Text {
                        text: "P " + (guideModel.modelData.p !== undefined ? guideModel.modelData.p : "—")
                        color: Theme.muted
                        font.family: Theme.font
                        font.pixelSize: Theme.fontMicro
                    }
                    Text {
                        text: "N " + (guideModel.modelData.n !== undefined ? guideModel.modelData.n : "—")
                        color: Theme.muted
                        font.family: Theme.font
                        font.pixelSize: Theme.fontMicro
                    }
                }
                Repeater {
                    model: control.guideEntries(guideModel.modelData)
                    delegate: Rectangle {
                        id: guideRow
                        required property var modelData
                        required property int index
                        readonly property bool risk: guideRow.modelData && guideRow.modelData.warning === true
                        objectName: "suppressionGuideRisk_" + guideModel.modelData.value + "_" + index
                        Layout.fillWidth: true
                        implicitHeight: guideText.implicitHeight + (guideRow.risk ? 14 : 2)
                        radius: guideRow.risk ? 7 : 0
                        color: guideRow.risk ? Theme.alpha(Theme.error, .08) : "transparent"
                        border.width: guideRow.risk ? 1 : 0
                        border.color: guideRow.risk ? Theme.alpha(Theme.error, .3) : "transparent"
                        Text {
                            id: guideText
                            x: guideRow.risk ? 9 : 0
                            y: guideRow.risk ? 7 : 1
                            width: parent.width - (guideRow.risk ? 18 : 0)
                            text: guideRow.modelData && guideRow.modelData.text !== undefined ? String(guideRow.modelData.text) : ""
                            color: guideRow.risk ? Theme.error : Theme.muted
                            font.family: Theme.font
                            font.pixelSize: Theme.fontSmall
                            lineHeight: 1.35
                            wrapMode: Text.Wrap
                            textFormat: Text.PlainText
                        }
                    }
                }
            }
        }
        Text {
            Layout.fillWidth: true
            text: bridge.suppressionGuideNote || ""
            color: Theme.faint
            font.family: Theme.font
            font.pixelSize: Theme.fontMicro
            lineHeight: 1.4
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
        }
    }
}
