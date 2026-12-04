import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// One page owns one scroll. The former nested ScrollView made the outer and
// inner flickables fight over wheel events and re-laid out on every view tick.
ColumnLayout {
    id: page
    objectName: "feedbackPage"
    property var view: ({})
    property var config: ({})
    property bool waveformsExpanded: true
    readonly property bool vehicleMode: view.mode === "vehicle"
    readonly property var personalWaveforms: [
        {key: "bleeding", path: "events.bleeding.waveform", label: "流血波形"},
        {key: "incap", path: "events.incap.waveform", label: "濒死波形"},
        {key: "death", path: "events.death.waveform", label: "死亡波形"}
    ]
    signal settingsRequested(string category, string part)
    spacing: Theme.pageGap

    function read(path, fallback) {
        var value = config
        var keys = path.split(".")
        for (var i = 0; i < keys.length; ++i) {
            if (value === undefined || value === null) return fallback
            value = value[keys[i]]
        }
        return value === undefined ? fallback : value
    }
    function apply(path, value) {
        var patch = {}, target = patch, keys = path.split(".")
        for (var i = 0; i < keys.length - 1; ++i) {
            target[keys[i]] = {}
            target = target[keys[i]]
        }
        target[keys[keys.length - 1]] = value
        bridge.applyConfig(patch)
    }

    component Copy: Text {
        color: Theme.muted
        font.family: Theme.font
        font.pixelSize: Theme.fontBody
        wrapMode: Text.Wrap
        lineHeight: 1.45
        Layout.fillWidth: true
    }
    component Heading: Copy {
        color: Theme.text
        font.pixelSize: Theme.fontSection
        font.weight: Font.DemiBold
    }
    component Strength: ColumnLayout {
        id: strength
        property string label: "目标强度"
        property int value: 0
        signal edited(int number)
        spacing: 8
        RowLayout {
            Layout.fillWidth: true
            Text { text: strength.label; color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontBody; Layout.fillWidth: true }
            SpinBox {
                objectName: strength.objectName ? strength.objectName + "Value" : ""
                from: 0; to: 200; value: strength.value; editable: true
                font.family: Theme.mono; font.pixelSize: Theme.fontBody
                Layout.preferredWidth: 132
                onValueModified: strength.edited(value)
            }
        }
        Slider {
            id: slider
            property real pending: -1
            Layout.fillWidth: true
            from: 0; to: 200; stepSize: 1; value: strength.value
            onMoved: { pending = value; if (!pressed) { strength.edited(Math.round(value)); pending = -1 } }
            onPressedChanged: if (!pressed && pending >= 0) { strength.edited(Math.round(pending)); pending = -1 }
            background: Rectangle {
                x: slider.leftPadding; y: slider.topPadding + slider.availableHeight / 2 - height / 2
                width: slider.availableWidth; height: 6; radius: 3; color: Theme.track
                Rectangle { width: slider.visualPosition * parent.width; height: parent.height; radius: 3; color: Theme.accent }
            }
            handle: Rectangle { x: slider.leftPadding + slider.visualPosition * (slider.availableWidth - width); y: slider.topPadding + slider.availableHeight / 2 - height / 2; width: 18; height: 18; radius: 9; color: Theme.accent; border.color: slider.activeFocus ? Theme.text : Theme.accent }
        }
    }

    Rectangle {
        Layout.fillWidth: true
        implicitHeight: 54
        radius: 12
        color: Theme.panel
        border.color: Theme.edge
        RowLayout {
            anchors.fill: parent; anchors.leftMargin: 16; anchors.rightMargin: 16; spacing: 12
            Image { source: "assets/info.svg"; sourceSize.width: 18; sourceSize.height: 18; Layout.preferredWidth: 18; Layout.preferredHeight: 18; opacity: .8 }
            Text { Layout.fillWidth: true; text: "保存反馈参数会停止当前运行并清空目标强度；需要反馈时请手动重新开始。状态与停止操作仍然即时。"; color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontSmall; wrapMode: Text.Wrap }
        }
    }

    GridLayout {
        Layout.fillWidth: true
        columns: page.width >= 900 ? 2 : 1
        columnSpacing: Theme.pageGap; rowSpacing: Theme.pageGap
        Rectangle {
            Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
            implicitHeight: triggerContent.implicitHeight + 48
            radius: Theme.cardRadius; color: Theme.surface; border.color: Theme.edge
            ColumnLayout {
                id: triggerContent
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 24 }
                spacing: 14
                Heading { text: "触发与强度" }
                UiToggle {
                    objectName: "suppressionRecognitionToggle"
                    visible: !page.vehicleMode
                    Layout.fillWidth: true; text: "雷霆压制识别（BETA）"
                    checkedValue: page.read("suppression_enabled", false); enabled: !bridge.busy && !page.view.pure
                    onChanged: value => bridge.applyConfig(value ? {suppression_enabled: true} : {suppression_enabled: false, suppression_feedback_enabled: false})
                }
                SuppressionModelChoice {
                    objectName: "feedbackSuppressionModelChoice"
                    visible: !page.vehicleMode
                    Layout.fillWidth: true
                    selectedModel: page.read("suppression_model", "round9_e5")
                    suppressionEnabled: !!page.read("suppression_enabled", false)
                    choiceEnabled: !bridge.busy && !page.view.pure && !page.view.running
                    draftMode: false
                    onChosen: value => page.apply("suppression_model", value)
                }
                UiToggle {
                    objectName: "suppressionFeedbackToggle"
                    visible: !page.vehicleMode
                    Layout.fillWidth: true; text: "压制反馈（BETA）"
                    checkedValue: page.read("suppression_feedback_enabled", false)
                    enabled: !bridge.busy && !page.view.pure && page.read("suppression_enabled", false)
                    onChanged: value => page.apply("suppression_feedback_enabled", value)
                }
                Rectangle { visible: !page.vehicleMode; Layout.fillWidth: true; height: 1; color: Theme.edge }
                Strength {
                    objectName: "globalStrengthLimit"
                    Layout.fillWidth: true; label: "全局强度上限"; value: page.read("global_strength_limit", 100)
                    enabled: !bridge.busy
                    onEdited: number => page.apply("global_strength_limit", number)
                }
                Copy { text: "限制反馈强度，默认 100。实际输出还受 DG-LAB APP 的通道上限约束。"; color: Theme.faint }
                Strength {
                    objectName: "suppressionStrength"
                    visible: !page.vehicleMode
                    Layout.fillWidth: true; label: "压制目标强度（BETA）"; value: page.read("suppression_strength", 0)
                    enabled: !bridge.busy
                    onEdited: number => page.apply("suppression_strength", number)
                }
                Rectangle { Layout.fillWidth: true; height: 1; color: Theme.edge }
                Repeater {
                    model: [{key: "bleeding", label: "流血目标强度"}, {key: "incap", label: "濒死目标强度"}, {key: "death", label: "死亡目标强度"}]
                    delegate: Strength {
                        required property var modelData
                        objectName: modelData.key + "Strength"
                        Layout.fillWidth: true; label: modelData.label
                        value: page.read("events." + modelData.key + ".strength", 0)
                        enabled: !bridge.busy
                        onEdited: number => page.apply("events." + modelData.key + ".strength", number)
                    }
                }
                Copy { text: "各目标强度范围 0–200；实际提交仍受全局上限、APP 回传上限与原反馈规则约束。"; color: Theme.faint }
                UiButton { text: "人物反馈完整设置  →"; font.pixelSize: Theme.fontBody; quiet: true; onClicked: page.settingsRequested("personal", "") }
            }
        }
        Rectangle {
            Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
            implicitHeight: waveContent.implicitHeight + 48
            radius: Theme.cardRadius; color: Theme.surface; border.color: Theme.edge
            ColumnLayout {
                id: waveContent
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 24 }
                spacing: 16
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Heading { text: "波形与通道"; Layout.fillWidth: true }
                    UiButton {
                        objectName: "openWaveformManager"
                        text: "波形库与编辑器"; iconName: "wave"; quiet: true; buttonHeight: 34; font.pixelSize: Theme.fontSmall
                        hint: "浏览、导入、创建和编辑内置／自定义波形"
                        onClicked: waveformManager.openManager()
                    }
                }
                UiButton { Layout.fillWidth: true; text: page.waveformsExpanded ? "收起波形与通道设置" : "展开波形与通道设置"; font.pixelSize: Theme.fontBody; quiet: true; onClicked: page.waveformsExpanded = !page.waveformsExpanded }
                ColumnLayout {
                    visible: page.waveformsExpanded
                    Layout.fillWidth: true; spacing: 12
                    Repeater {
                        objectName: "feedbackWaveformRepeater"
                        model: page.vehicleMode ? page.personalWaveforms : [
                            {key: "suppression", path: "suppression_waveform", label: "压制波形（BETA）"}
                        ].concat(page.personalWaveforms)
                        delegate: ColumnLayout {
                            required property var modelData
                            Layout.fillWidth: true; spacing: 6
                            Copy { text: modelData.label; color: Theme.muted; font.pixelSize: Theme.fontSmall }
                            UiChoice {
                                objectName: modelData.key + "WaveformChoice"
                                Layout.fillWidth: true
                                model: bridge.waveforms
                                selectedValue: page.read(modelData.path, "")
                                enabled: !bridge.busy
                                onChosen: value => page.apply(modelData.path, value)
                            }
                        }
                    }
                    Copy { text: "内置波形只读；自定义波形可在波形库中创建、导入、编辑与另存。"; color: Theme.faint }
                    Copy { text: "输出通道"; color: Theme.muted; font.pixelSize: Theme.fontSmall }
                    UiChoice { objectName: "feedbackChannelChoice"; Layout.fillWidth: true; model: [{label:"A 通道",value:"A"},{label:"B 通道",value:"B"},{label:"A + B 通道",value:"both"}]; selectedValue: page.read("channel", "A"); enabled: !bridge.busy; onChosen: value => page.apply("channel", value) }
                    Copy { text: "所选通道接收原反馈仲裁结果。"; color: Theme.faint }
                }
                UiButton { text: "通道与运行完整设置  →"; font.pixelSize: Theme.fontBody; quiet: true; onClicked: page.settingsRequested("runtime", "") }
            }
        }
    }
    KeyGuardSettings {
        Layout.fillWidth: true
        config: page.config
        view: page.view
    }
    Rectangle {
        visible: page.view.mode === "vehicle" || page.read("vehicle_local_enabled", false)
        Layout.fillWidth: true
        implicitHeight: vehicleContent.implicitHeight + 48
        radius: Theme.cardRadius; color: Theme.surface; border.color: Theme.edge
        ColumnLayout {
            id: vehicleContent
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 24 }
            spacing: 12
            Heading { text: "载具反馈" }
            UiToggle { Layout.fillWidth: true; text: "启用载具反馈"; checkedValue: page.read("vehicle.feedback_enabled", false); enabled: !bridge.busy; onChanged: value => page.apply("vehicle.feedback_enabled", value) }
            Copy { text: "车体、弹药架、炮塔、发动机和行走装置分别配置下降、低状态、进入低档与恶化反馈。"; color: Theme.muted }
            Flow {
                Layout.fillWidth: true; spacing: 8
                Repeater {
                    model: [{key:"hull",label:"车体"},{key:"ammo",label:"弹药架"},{key:"turret",label:"炮塔"},{key:"engine",label:"发动机"},{key:"mobility",label:"行走装置"}]
                    delegate: UiButton { required property var modelData; text: modelData.label + "  →"; font.pixelSize: Theme.fontBody; onClicked: page.settingsRequested("vehicle", modelData.key) }
                }
            }
        }
    }
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: rulesContent.implicitHeight + 48
        radius: Theme.cardRadius; color: Theme.surface; border.color: Theme.edge
        ColumnLayout {
            id: rulesContent
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 24 }
            spacing: 14
            Heading { text: "规则与 ASR" }
            Copy { text: page.vehicleMode ? "持续事件同时出现时，濒死优先于流血。当前生效的事件使用自己的波形。" : "持续事件同时出现时，濒死优先于流血，流血优先于压制（BETA）。当前生效的事件使用自己的波形。" }
            Copy { text: page.view.challengeLatched ? "死亡挑战已锁定，需要重启软件清除。" : page.read("death_mode", "timed") === "challenge" ? "死亡方式：一次也不能死，重启软件清除。" : "死亡方式：定时反馈。"; color: page.view.challengeLatched ? Theme.accent : Theme.muted }
            Copy {
                text: page.vehicleMode ? "在高级设置中可分别开启流血和濒死的 ASR，并自定义曲线。" : "压制、流血和濒死的 ASR 可在高级设置中独立开启和自定义。"
                color: Theme.faint
            }
            Flow {
                Layout.fillWidth: true; spacing: 8
                UiButton { text: "人物设置"; font.pixelSize: Theme.fontBody; onClicked: page.settingsRequested("personal", "") }
                UiButton { text: "ASR 曲线"; font.pixelSize: Theme.fontBody; onClicked: page.settingsRequested("asr", "") }
                UiButton { text: "挑战规则"; font.pixelSize: Theme.fontBody; onClicked: page.settingsRequested("challenge", "") }
                UiButton { text: "载具设置"; font.pixelSize: Theme.fontBody; onClicked: page.settingsRequested("vehicle", "hull") }
                UiButton { text: "运行与诊断"; font.pixelSize: Theme.fontBody; onClicked: page.settingsRequested("runtime", "") }
            }
        }
    }
    WaveformManager { id: waveformManager }
}
