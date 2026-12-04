import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Item {
    id: root
    property var view: ({})
    property var config: ({})
    property bool vehicle: false
    property string chosenRole: config.vehicle_role || "local"
    property bool chosenPure: !!config.gunner_receive_only
    readonly property bool roleDirty: chosenRole !== (config.vehicle_role || "local") || chosenPure !== !!config.gunner_receive_only
    readonly property var personalRecognition: view.personalRecognition || ({})
    readonly property var personalEvents: [
        {key: "bleeding", label: "流血"}, {key: "incap", label: "濒死"}, {key: "death", label: "死亡"}
    ]
    readonly property bool suppressionVisible: !root.vehicle && root.view.mode !== "vehicle" && !root.view.pure
    readonly property bool suppressionFeedback: !!config.suppression_enabled && !!config.suppression_feedback_enabled
    readonly property string deviceLabel: root.view.pure ? "纯接收 · 无本机识别" : (root.view.device && root.view.device !== "—" ? root.view.device : "尚未加载")
    readonly property string sourceLabel: root.view.pure ? "不采集本机画面" : (root.view.sourceCaption || "尚未选择来源")
    readonly property var personalAsr: (view.feedbackEngine || ({})).event_asr || ({})
    signal settingsRequested(string category, string part)
    signal pairingRequested()
    implicitHeight: grid.implicitHeight
    function waveformLabel(key) {
        var choices = bridge.waveforms || []
        for (var n = 0; n < choices.length; n++) if (choices[n].value === key) return choices[n].label
        return key && key !== "—" ? String(key) : "—"
    }
    function eventEnabled(key) { return !(config.events && config.events[key] && config.events[key].enabled === false) }
    function detectionLabel(key) {
        var value = personalRecognition[key]
        if (value === true) return "已识别"
        if (value === false) return "未识别到"
        if (personalRecognition.available === false) return "当前角色不执行人物识别"
        return "暂未判读"
    }
    function feedbackState(key) {
        var active = view.currentFeedbackEvent
        if (active === key || (key === "bleeding" && active === "bleeding_suppression"))
            return "输出中"
        if (!eventEnabled(key)) return "设置关闭 · 不输出"
        if (personalRecognition.available === false) return "不执行"
        if (!view.feedbackArmed) return view.running ? "已启用 · 等待武装" : "已启用 · 等待开始"
        if (!view.phoneReady) return "已启用 · 等待 APP 就绪"
        return "已启用 · 等待触发"
    }
    function feedbackColor(key, text) {
        if (text === "输出中") return Theme.accent
        if (!eventEnabled(key)) return Theme.faint
        return Theme.muted
    }
    function asrStatus(info) {
        if (!info || !info.enabled) return ""
        if (!info.effective) return "ASR 未生效"
        var phases = {attack: "冲击回落", sustain: "持续", release: "释放"}
        return "ASR · " + (phases[info.phase] || "已启用")
    }
    onConfigChanged: { chosenRole = config.vehicle_role || "local"; chosenPure = !!config.gunner_receive_only }
    GridLayout {
        id: grid
        width: parent.width
        columns: root.width >= 900 ? 2 : 1
        columnSpacing: Theme.pageGap; rowSpacing: Theme.pageGap
        ColumnLayout {
            Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
            Layout.preferredWidth: grid.columns === 2 ? root.width * .55 : root.width
            spacing: Theme.pageGap
            PreviewCard { Layout.fillWidth: true; visible: !root.view.pure; view: root.view; config: root.config; showPreview: !!bridge.ui.preview }
            Rectangle {
                Layout.fillWidth: true; visible: !!root.view.pure
                implicitHeight: receiver.implicitHeight + 44
                color: Theme.surface; radius: Theme.cardRadius; border.color: Theme.edge
                ColumnLayout {
                    id: receiver; x: 24; y: 22; width: parent.width - 48; spacing: 16
                    RowLayout {
                        Layout.fillWidth: true
                        Text { text: "接收链路"; color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.fontSection; font.weight: Font.DemiBold; Layout.fillWidth: true }
                        Text { text: "纯接收"; color: Theme.accent; font.family: Theme.font; font.pixelSize: Theme.fontSmall }
                    }
                    Rectangle {
                        Layout.fillWidth: true; implicitHeight: 162; color: "#0d1114"; radius: 12; border.color: Theme.edge
                        ColumnLayout {
                            anchors.centerIn: parent; width: parent.width - 44; spacing: 12
                            Image { Layout.alignment: Qt.AlignHCenter; source: "assets/link.svg"; sourceSize.width: 28; sourceSize.height: 28; opacity: .6 }
                            Text { text: root.view.shareLabel || "共享未启动"; color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontBody; Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap }
                            Text { text: "无需本机游戏 · 本机识别模型与采集关闭"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontSmall; Layout.fillWidth: true; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap }
                        }
                    }
                    Text { text: "纯接收只显示驾驶员分享的车况；不会判断本人的流血、濒死与死亡，也不会运行或输出雷霆压制（BETA）。"; color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontSmall; wrapMode: Text.Wrap; Layout.fillWidth: true; lineHeight: 1.4 }
                    UiButton { text: "查看连接信息"; Layout.fillWidth: true; onClicked: root.pairingRequested() }
                }
            }
        }
        ColumnLayout {
            Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
            Layout.preferredWidth: grid.columns === 2 ? root.width * .43 : root.width
            spacing: Theme.pageGap
            Rectangle {
                Layout.fillWidth: true; implicitHeight: session.implicitHeight + 44
                color: Theme.surface; radius: Theme.cardRadius; border.color: Theme.edge
                ColumnLayout {
                    id: session; x: 24; y: 22; width: parent.width - 48; spacing: 14
                    RowLayout {
                        Layout.fillWidth: true
                        Text { text: "本次运行"; color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.fontSection; font.weight: Font.DemiBold; Layout.fillWidth: true }
                        Text { text: root.view.running ? "运行中" : "未启动"; color: root.view.running ? Theme.accent : Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontSmall }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 6
                        RowLayout {
                            Layout.fillWidth: true
                            Image { source: "assets/device.svg"; sourceSize.width: 16; sourceSize.height: 16; Layout.preferredWidth: 16; Layout.preferredHeight: 16; opacity: .75 }
                            Text { text: "识别设备"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.preferredWidth: 72 }
                            Text { objectName: "runDeviceLabel"; Layout.fillWidth: true; text: root.deviceLabel; color: root.view.pure ? Theme.muted : Theme.text; font.family: Theme.font; font.pixelSize: Theme.fontSmall; elide: Text.ElideRight }
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            Text { text: "识别来源"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.preferredWidth: 88 }
                            Text { Layout.fillWidth: true; text: root.sourceLabel; color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontSmall; elide: Text.ElideRight }
                        }
                    }
                    Rectangle { Layout.fillWidth: true; height: 1; color: Theme.edge; opacity: .7 }
                    SuppressionStatus {
                        Layout.fillWidth: true
                        visible: root.suppressionVisible
                        info: root.view.suppression || ({})
                        configEnabled: !!root.config.suppression_enabled
                        feedbackEnabled: !!root.config.suppression_feedback_enabled
                        running: !!root.view.running
                        currentEvent: root.view.currentFeedbackEvent || ""
                        asr: (root.view.feedbackEngine || ({})).asr || ({})
                    }
                    ColumnLayout {
                        objectName: "personalRecognitionStatus"
                        Layout.fillWidth: true
                        spacing: 10
                        Text { text: "人物识别与反馈"; color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.fontBody; font.weight: Font.DemiBold }
                        Text {
                            Layout.fillWidth: true
                            text: root.view.pure ? "纯接收不判断本人人物状态；以下状态不适用。" : (root.personalRecognition.caption || "等待识别状态")
                            color: root.personalRecognition.available === false ? Theme.faint : Theme.muted
                            font.family: Theme.font
                            font.pixelSize: Theme.fontSmall
                            wrapMode: Text.Wrap
                        }
                        Repeater {
                            model: root.personalEvents
                            delegate: RowLayout {
                                id: eventRow
                                required property var modelData
                                readonly property string detection: root.detectionLabel(modelData.key)
                                readonly property string feedback: root.feedbackState(modelData.key)
                                objectName: modelData.key + "RunStatus"
                                Layout.fillWidth: true
                                spacing: 12
                                Text {
                                    Layout.preferredWidth: 48
                                    Layout.alignment: Qt.AlignTop
                                    text: eventRow.modelData.label
                                    color: Theme.text
                                    font.family: Theme.font
                                    font.pixelSize: Theme.fontSmall
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 3
                                    Text {
                                        Layout.fillWidth: true
                                        text: eventRow.detection
                                        color: eventRow.detection === "已识别" ? Theme.accent : eventRow.detection === "暂未判读" ? Theme.faint : Theme.muted
                                        font.family: Theme.font
                                        font.pixelSize: Theme.fontSmall
                                        wrapMode: Text.Wrap
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        text: (root.eventEnabled(eventRow.modelData.key) ? "设置启用" : "设置关闭") + " · " + eventRow.feedback
                                        color: root.feedbackColor(eventRow.modelData.key, eventRow.feedback)
                                        font.family: Theme.font
                                        font.pixelSize: Theme.fontMicro
                                        wrapMode: Text.Wrap
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        visible: text.length > 0
                                        text: root.asrStatus(root.personalAsr[eventRow.modelData.key])
                                        color: Theme.faint
                                        font.family: Theme.font
                                        font.pixelSize: Theme.fontMicro
                                        wrapMode: Text.Wrap
                                    }
                                }
                                Rectangle { width: 7; height: 7; radius: 4; color: eventRow.feedback === "输出中" ? Theme.accent : Theme.edge; Layout.alignment: Qt.AlignTop; Layout.topMargin: 5 }
                            }
                        }
                    }
                    Rectangle { Layout.fillWidth: true; height: 1; color: Theme.edge; opacity: .7 }
                    RowLayout {
                        Layout.fillWidth: true
                        Text { text: "当前反馈事件"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.fillWidth: true }
                        Text { objectName: "currentFeedbackLabel"; text: root.view.currentFeedbackLabel || "无（没有生效事件）"; color: root.view.currentFeedbackLabel ? Theme.accent : Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontSmall; Layout.maximumWidth: session.width * .64; elide: Text.ElideRight }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        Text { text: "当前波形"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.fillWidth: true }
                        Text { text: root.view.currentFeedbackEvent ? root.waveformLabel(root.view.waveform) : "—（无输出）"; color: root.view.currentFeedbackEvent ? Theme.text : Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontSmall; Layout.maximumWidth: session.width * .64; elide: Text.ElideRight }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        Text { text: "配置通道"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.fillWidth: true }
                        Text { text: root.config.channel === "both" ? "A + B" : root.config.channel === "A" ? "A" : root.config.channel === "B" ? "B" : "—"; color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.fontSmall }
                    }
                    ColumnLayout {
                        visible: root.vehicle; Layout.fillWidth: true; spacing: 11
                        Rectangle { Layout.fillWidth: true; height: 1; color: Theme.edge; opacity: .65 }
                        Text { text: "载具角色"; color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontSmall }
                        UiChoice { objectName: "roleSelect"; Layout.fillWidth: true; model: [{label:"本机驾驶",value:"local"},{label:"驾驶员分享",value:"driver"},{label:"炮手接收",value:"gunner"}]; selectedValue: root.chosenRole; enabled: !bridge.busy; onChosen: value => root.chosenRole = value }
                        UiToggle { Layout.fillWidth: true; visible: root.chosenRole === "gunner"; text: "纯接收，无需本机游戏"; checkedValue: root.chosenPure; enabled: !bridge.busy; onChanged: value => root.chosenPure = value }
                        Text { visible: root.chosenRole === "driver"; text: "可仅共享车况，无需连接 APP。"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontSmall; wrapMode: Text.Wrap; Layout.fillWidth: true }
                        UiButton { Layout.fillWidth: true; visible: root.roleDirty; text: "应用角色"; enabled: !bridge.busy; onClicked: bridge.applyConfig({vehicle_role:root.chosenRole,gunner_receive_only:root.chosenRole === "gunner" && root.chosenPure,vehicle_local_enabled:root.chosenRole === "local" ? true : !!root.config.vehicle_local_enabled}) }
                        Text { visible: root.roleDirty; text: "更改将停止旧任务，请手动开始。"; color: Theme.accent; font.family: Theme.font; font.pixelSize: Theme.fontMicro; wrapMode: Text.Wrap; Layout.fillWidth: true }
                    }
                    Text { visible: !root.vehicle && !!root.config.vehicle_local_enabled; text: "本机驾驶 HUD 自用已启用"; color: Theme.accent; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.fillWidth: true; wrapMode: Text.Wrap }
                    UiButton { Layout.fillWidth: true; text: "调整反馈设置 →"; quiet: true; onClicked: root.settingsRequested(root.vehicle ? "vehicle" : "personal", "") }
                    UiButton { visible: root.vehicle; Layout.fillWidth: true; text: "新载具 · 重建基线"; buttonHeight: 38; enabled: !bridge.busy; onClicked: bridge.action("new_vehicle") }
                    Text { text: root.view.pure ? "本机识别模型与采集关闭；车况来自驾驶员。" : "保存设置后请手动开始；停止操作立即生效。"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.fillWidth: true; wrapMode: Text.Wrap }
                }
            }
            VehicleCard { Layout.fillWidth: true; visible: root.vehicle; view: root.view; onConfigurePart: key => root.settingsRequested("vehicle", key) }
            Rectangle {
                Layout.fillWidth: true; implicitHeight: sharedInfo.implicitHeight + 40
                color: Theme.surface; radius: Theme.cardRadius; border.color: Theme.edge
                visible: root.vehicle && (root.view.role === "gunner" || root.view.role === "driver")
                ColumnLayout {
                    id: sharedInfo; x: 24; y: 20; width: parent.width - 48; spacing: 12
                    RowLayout {
                        Layout.fillWidth: true
                        Text { text: root.view.role === "gunner" ? "车况来自驾驶员" : "驾驶员车况共享"; color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.fontBody; font.weight: Font.DemiBold; Layout.fillWidth: true; wrapMode: Text.Wrap }
                        UiButton { text: "连接信息"; quiet: true; buttonHeight: 32; onClicked: root.pairingRequested() }
                    }
                    Text { text: root.view.shareLabel || "共享未启动"; color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontSmall; wrapMode: Text.Wrap; Layout.fillWidth: true }
                    Text { visible: root.view.role === "gunner"; text: root.view.sourceAgeMs === null || root.view.sourceAgeMs === undefined ? "来源年龄：—" : "来源年龄：" + Math.round(root.view.sourceAgeMs) + " ms"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro }
                    RowLayout {
                        Layout.fillWidth: true
                        UiButton { text: root.view.role === "driver" ? "开始共享" : "连接驾驶员"; buttonHeight: 38; enabled: !bridge.busy && !!root.config.vehicle_share && !!root.config.vehicle_share.enabled; onClicked: bridge.action("share_start") }
                        UiButton { text: "停止共享"; buttonHeight: 38; enabled: true; onClicked: bridge.action("share_stop") }
                    }
                }
            }
        }
    }
}
