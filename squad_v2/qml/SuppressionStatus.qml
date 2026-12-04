import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: control
    required property var info
    property bool configEnabled: false
    property bool feedbackEnabled: false
    property bool running: false
    property string currentEvent: ""
    property var asr: ({})
    readonly property string loadedStateText: {
        if (control.info.model_ready === true) return "已加载"
        if (control.info.state === "loading") return "加载中"
        if (control.info.state === "error") return "加载失败"
        if (control.info.state === "unavailable") return "不可用"
        return "未加载"
    }
    readonly property color loadedStateColor: {
        if (control.info.model_ready === true) return Theme.good
        if (control.info.state === "loading") return Theme.accent
        if (control.info.state === "error") return Theme.error
        return Theme.faint
    }
    readonly property string feedbackState: {
        if (!control.configEnabled) return "识别关闭 · 不输出"
        if (!control.feedbackEnabled) return "反馈设置关闭 · 仅观察"
        if (control.currentEvent === "suppression" || control.currentEvent === "bleeding_suppression")
            return "输出中"
        if (!control.running) return "已启用 · 等待开始"
        return "已启用 · 等待触发"
    }
    readonly property string asrPhaseText: {
        var phase = control.asr && control.asr.phase ? String(control.asr.phase) : "idle"
        var labels = {idle: "空闲", attack: "冲击回落", sustain: "持续", release: "释放"}
        return labels[phase] || phase
    }
    spacing: 9
    SectionHeading { title: "雷霆压制（BETA）"; caption: "仅步兵模式" }
    RowLayout {
        Layout.fillWidth: true
        Text { text: "实际模型"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.preferredWidth: 76 }
        Text {
            objectName: "suppressionModelLabel"
            Layout.fillWidth: true
            text: control.info.model_label || control.info.label || "尚未选择"
            color: Theme.text
            font.family: Theme.font
            font.pixelSize: Theme.fontBody
            font.weight: Font.DemiBold
            wrapMode: Text.Wrap
        }
        Text {
            objectName: "suppressionLoadedText"
            text: control.loadedStateText
            color: control.loadedStateColor
            font.family: Theme.font
            font.pixelSize: Theme.fontSmall
            font.weight: Font.DemiBold
        }
    }
    RowLayout {
        Layout.fillWidth: true
        Text { text: "识别状态"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.preferredWidth: 76 }
        Rectangle { width: 7; height: 7; radius: 4; color: control.info.state === "error" ? Theme.error : control.info.state === "present" ? Theme.accent : control.info.state === "ready" ? Theme.good : Theme.faint }
        Text {
            objectName: "suppressionStateText"
            Layout.fillWidth: true
            text: control.info.caption || "等待状态"
            color: control.info.state === "error" ? Theme.error : control.info.state === "present" ? Theme.accent : Theme.muted
            font.family: Theme.font
            font.pixelSize: Theme.fontSmall
            wrapMode: Text.Wrap
        }
    }
    RowLayout {
        Layout.fillWidth: true
        Text { text: "反馈设置"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.preferredWidth: 76 }
        Text { text: control.feedbackEnabled ? "已启用" : "关闭"; color: control.feedbackEnabled ? Theme.text : Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontSmall }
        Text { text: "当前状态"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.leftMargin: 8 }
        Text { objectName: "suppressionFeedbackState"; Layout.fillWidth: true; text: control.feedbackState; color: control.feedbackState === "输出中" ? Theme.accent : Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontSmall; elide: Text.ElideRight }
    }
    RowLayout {
        Layout.fillWidth: true
        visible: control.feedbackEnabled
        Text { text: "ASR"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.preferredWidth: 76 }
        Text { objectName: "suppressionAsrStatus"; text: control.asr.effective === true ? control.asrPhaseText + " · 已启用" : "已关闭"; color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontSmall }
        Item { Layout.fillWidth: true }
    }
    Text {
        Layout.fillWidth: true
        visible: typeof control.info.score === "number" && typeof control.info.threshold === "number"
        text: visible ? "模型分数 " + control.info.score.toFixed(4) + " · 判定阈值 " + control.info.threshold.toFixed(4) : ""
        color: Theme.faint
        font.family: Theme.mono
        font.pixelSize: Theme.fontMicro
        wrapMode: Text.Wrap
    }
    Text {
        Layout.fillWidth: true
        visible: !!control.info.detail
        text: control.info.detail || ""
        color: Theme.muted
        font.family: Theme.font
        font.pixelSize: Theme.fontSmall
        wrapMode: Text.WrapAnywhere
        textFormat: Text.PlainText
    }
    Rectangle { Layout.fillWidth: true; height: 1; color: Theme.edge; opacity: .7 }
}
