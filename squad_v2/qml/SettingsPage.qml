import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// The settings page is a first-class left-navigation destination. Feedback
// edits stay in an isolated draft and are only persisted after the backend
// accepts them; interface preferences keep their immediate-save behaviour.
Item {
    id: page
    objectName: "settingsPage"
    property string category: "personal"
    property string selectedPart: "hull"
    property string selectedAsrEvent: "suppression"
    property var draft: ({})
    property var baseConfig: ({})
    property bool dirty: false
    property bool awaitingSave: false
    property string saveMessage: ""
    property bool diagnosticExpanded: false
    property bool asrGuideExpanded: true
    property bool asrExactExpanded: false
    readonly property var partEntries: [{label:"车体",value:"hull"},{label:"弹药架",value:"ammo"},{label:"炮塔",value:"turret"},{label:"发动机",value:"engine"},{label:"车轮／履带",value:"mobility"}]
    readonly property var eventEntries: [{key:"bleeding",label:"流血"},{key:"incap",label:"濒死"},{key:"death",label:"死亡"}]
    readonly property var categoryEntries: [
        {key:"personal", label:"人物反馈", hint:"事件、波形与压制（BETA）"},
        {key:"vehicle", label:"载具反馈", hint:"部件与持续反馈"},
        {key:"runtime", label:"运行", hint:"通道、识别、端口"},
        {key:"interface", label:"界面", hint:"动画、悬浮窗、文件"},
        {key:"asr", label:"ASR 曲线", hint:"事件强度包络"},
        {key:"challenge", label:"挑战规则", hint:"组合条件与反馈动作"}
    ]
    readonly property var asrEventEntries: [{label:"雷霆压制（BETA）",value:"suppression"},{label:"流血",value:"bleeding"},{label:"濒死",value:"incap"}]
    readonly property bool advanced: current("feedback_mode", "simple") === "advanced"
    readonly property bool vehicleCurrent: bridge.config.operation_mode === "vehicle"
    readonly property bool personalAvailable: !vehicleCurrent
        || !(bridge.config.vehicle_role === "gunner" && bridge.config.gunner_receive_only
            || bridge.config.vehicle_role === "driver" && !current("driver_local_personal", false))
    readonly property var availableAsrEvents: asrEventEntries.filter(function(event) {
        return event.value === "suppression" ? !page.vehicleCurrent : page.personalAvailable
    })
    readonly property string activeAsrEvent: availableAsrEvents.some(function(event) { return event.value === selectedAsrEvent })
                                           ? selectedAsrEvent : availableAsrEvents.length ? availableAsrEvents[0].value : ""
    readonly property bool keyboardProtection: current("overlay_key_guard.enabled", false) === true
    readonly property bool personalAsr: activeAsrEvent.length > 0 && activeAsrEvent !== "suppression"
    readonly property bool asrCanEnable: activeAsrEvent.length > 0 && (!personalAsr || keyboardProtection)
    readonly property string asrEnablePath: personalAsr ? "events." + activeAsrEvent + ".asr_enabled" : "asr_custom_enabled"
    readonly property string asrParametersPath: personalAsr ? "events." + activeAsrEvent + ".asr" : "suppression_asr"
    readonly property bool asrEnabled: read(asrEnablePath, false) === true
    readonly property bool asrEditable: advanced && asrEnabled && asrCanEnable
    // The fixed-height category rail needs roughly 500px of body height next to
    // the footer. Short windows switch to the top category flow so the footer
    // stays above the main action bar and only the body scrolls.
    readonly property bool narrow: width < 760 || height < 500

    signal saved()

    function clone(value) { return JSON.parse(JSON.stringify(value)) }
    function isPlainObject(value) {
        return value !== null && typeof value === "object" && !Array.isArray(value)
    }
    // A save submits only leaves the user actually changed. The full draft is
    // intentionally not sent: another page may have applied vehicle/role/channel
    // changes while this draft was open, and stale top-level values must not
    // overwrite those concurrent actions.
    function diffValue(baseValue, currentValue) {
        if (!isPlainObject(baseValue) || !isPlainObject(currentValue)) {
            if (JSON.stringify(baseValue) === JSON.stringify(currentValue))
                return undefined
            return clone(currentValue)
        }
        var patch = {}
        var changed = false
        for (var key in currentValue) {
            var childBase = baseValue !== undefined ? baseValue[key] : undefined
            var child = diffValue(childBase, currentValue[key])
            if (child !== undefined) {
                patch[key] = child
                changed = true
            }
        }
        return changed ? patch : undefined
    }
    function leafPatch() {
        var patch = diffValue(baseConfig, draft)
        return patch === undefined ? ({}) : patch
    }
    function reloadDraft() {
        baseConfig = clone(bridge.config)
        draft = clone(bridge.config)
        dirty = false
        awaitingSave = false
        saveMessage = ""
        saveTimeout.stop()
    }
    function valueAt(config, path, fallback) {
        var keys = path.split(".")
        var value = config
        for (var n = 0; n < keys.length; ++n) {
            if (value === undefined || value === null) return fallback
            value = value[keys[n]]
        }
        return value === undefined || value === null ? fallback : value
    }
    function read(path, fallback) {
        return valueAt(draft, path, fallback)
    }
    function current(path, fallback) {
        var value = read(path, fallback)
        return value === valueAt(baseConfig, path, fallback) ? valueAt(bridge.config, path, fallback) : value
    }
    function write(path, value) {
        var copy = JSON.parse(JSON.stringify(draft))
        var keys = path.split(".")
        var target = copy
        for (var n = 0; n < keys.length - 1; ++n) {
            if (target[keys[n]] === undefined || target[keys[n]] === null) target[keys[n]] = {}
            target = target[keys[n]]
        }
        target[keys[keys.length - 1]] = value
        draft = copy
        dirty = true
        saveMessage = ""
    }
    function shownAsrNumber(key) {
        var fallback = bridge.asrDefaults || ({})
        var value = read(asrParametersPath + "." + key, fallback[key])
        return typeof value === "number" && isFinite(value) ? value : 0
    }
    function shownAsrCurve(key) {
        return read(asrParametersPath + "." + key, "linear")
    }
    function setAsr(field, value) {
        if (asrEditable) write(asrParametersPath + "." + field, value)
    }
    function setAsrCustom(enabled) {
        if (!advanced || !activeAsrEvent || (enabled && !asrCanEnable)) return
        write(asrEnablePath, enabled)
    }
    function resetAsrPreset() {
        if (!asrEditable) return
        write(asrParametersPath, clone(bridge.asrDefaults || ({})))
        saveMessage = "已填入内置预设，保存并应用后生效。"
    }
    function setSettingsMode(mode) {
        if (awaitingSave || (mode !== "simple" && mode !== "advanced") || (mode === "advanced") === advanced) return
        write("feedback_mode", mode)
    }
    function openAsrEvent(event) {
        if (event) selectedAsrEvent = event
        chooseCategory("asr")
    }
    function openSection(name, part) {
        category = name || "personal"
        if (part && category === "vehicle") selectedPart = part
        if (part && category === "asr") selectedAsrEvent = part
        if (!dirty) reloadDraft()
        Qt.callLater(function() { if (settingsScroll.contentItem) settingsScroll.contentItem.contentY = 0 })
    }
    function chooseCategory(name) {
        category = name
        if (settingsScroll.contentItem) settingsScroll.contentItem.contentY = 0
    }
    function markAwaiting() {
        if (awaitingSave) return
        if (bridge.busy) {
            saveMessage = "后台正在处理其他操作，请稍后再保存。"
            return
        }
        var patch = leafPatch()
        if (patch.challenge_rules !== undefined &&
                JSON.stringify(baseConfig.challenge_rules) !== JSON.stringify(bridge.config.challenge_rules)) {
            saveMessage = "已保存的挑战规则有其他更新。请先还原草稿，再继续编辑。"
            return
        }
        if (Object.keys(patch).length === 0) {
            var latest = clone(bridge.config)
            baseConfig = latest
            draft = latest
            dirty = false
            awaitingSave = false
            saveMessage = "没有需要保存的更改；草稿已同步为当前后端配置。"
            return
        }
        awaitingSave = true
        saveMessage = "正在验证并保存…"
        saveTimeout.restart()
        bridge.applyConfig(patch)
    }
    Component.onCompleted: reloadDraft()
    Timer {
        id: saveTimeout
        interval: 20000
        repeat: false
        onTriggered: {
            if (!page.awaitingSave) return
            page.awaitingSave = false
            page.saveMessage = "保存尚未收到后端确认，请查看运行日志后重试。"
        }
    }
    Connections {
        target: bridge
        function onConfigChanged() {
            if (!page.dirty) page.reloadDraft()
        }
        function onLastErrorChanged() {
            if (page.awaitingSave && bridge.lastError) {
                saveTimeout.stop()
                page.awaitingSave = false
                page.saveMessage = bridge.lastError
            }
        }
        function onCommandFinished(command) {
            if (!page.awaitingSave) return
            if (command !== "apply_config" && command !== "applyConfig" && command !== "configure") return
            saveTimeout.stop()
            page.awaitingSave = false
            if (bridge.lastError) {
                page.saveMessage = bridge.lastError
            } else {
                page.reloadDraft()
                page.saveMessage = "设置已保存。请手动开始；已停止的运行不会自动恢复。"
                page.saved()
            }
        }
    }

    component RailButton: Button {
        id: rail
        property string label: ""
        property string hint: ""
        property bool selected: false
        signal chosen()
        implicitHeight: 58
        width: parent ? parent.width : 180
        padding: 0
        hoverEnabled: true
        onClicked: chosen()
        contentItem: RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 14
            anchors.rightMargin: 10
            spacing: 10
            Rectangle { width: 3; height: 26; radius: 2; color: rail.selected ? Theme.accent : "transparent" }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 1
                Text { text: rail.label; color: rail.selected ? Theme.text : Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontBody; font.weight: rail.selected ? Font.DemiBold : Font.Normal; Layout.fillWidth: true; elide: Text.ElideRight }
                Text { text: rail.hint; color: rail.selected ? Theme.faint : Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.fillWidth: true; elide: Text.ElideRight }
            }
        }
        background: Rectangle {
            radius: 10
            color: rail.selected ? Theme.alpha(Theme.accent, .12) : rail.hovered ? Theme.panel : "transparent"
            border.width: rail.selected ? 1 : 0
            border.color: Theme.alpha(Theme.accent, .45)
        }
    }

    component Note: Text {
        Layout.fillWidth: true
        color: Theme.faint
        font.family: Theme.font
        font.pixelSize: Theme.fontMicro
        lineHeight: 1.45
        wrapMode: Text.Wrap
    }

    component AdvancedLink: Button {
        id: link
        property string detail: ""
        property string eventKey: ""
        visible: !page.advanced
        Layout.fillWidth: true
        enabled: !page.awaitingSave
        text: "切换到高级设置后可" + detail + " →"
        padding: 0
        implicitHeight: Math.max(32, linkText.implicitHeight + 10)
        hoverEnabled: true
        contentItem: Text {
            id: linkText
            text: link.text
            color: link.hovered || link.activeFocus ? Theme.text : Theme.accent
            verticalAlignment: Text.AlignVCenter
            font.family: Theme.font
            font.pixelSize: Theme.fontSmall
            wrapMode: Text.Wrap
        }
        background: Rectangle {
            color: link.hovered ? Theme.alpha(Theme.accent, .08) : "transparent"
            radius: 6
            border.color: link.activeFocus ? Theme.accent : "transparent"
        }
        onClicked: {
            page.setSettingsMode("advanced")
            if (eventKey.length) page.openAsrEvent(eventKey)
        }
    }

    component ModeButton: Button {
        id: modeButton
        property string mode: "simple"
        readonly property bool selected: (mode === "advanced") === page.advanced
        enabled: !page.awaitingSave
        padding: 0
        hoverEnabled: true
        Accessible.name: text + "设置"
        Accessible.selected: selected
        onClicked: page.setSettingsMode(mode)
        contentItem: Text {
            text: modeButton.text
            color: modeButton.selected ? Theme.text : modeButton.hovered ? Theme.text : Theme.faint
            font.family: Theme.font
            font.pixelSize: Theme.fontSmall
            font.weight: modeButton.selected ? Font.DemiBold : Font.Normal
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
        }
        background: Rectangle {
            color: "transparent"
            radius: 7
            border.color: modeButton.activeFocus ? Theme.text : "transparent"
        }
    }

    component PartCheck: CheckBox {
        id: partCheck
        required property string part
        objectName: "componentEnabled_" + part
        readonly property string configPath: "vehicle.components." + part + ".enabled"
        text: page.partEntries.find(function(entry) { return entry.value === partCheck.part }).label
        checked: page.read(configPath, false) === true
        onToggled: page.write(configPath, checked)
        hoverEnabled: true
        implicitWidth: partLabel.implicitWidth + 42
        implicitHeight: 38
        indicator: Rectangle {
            x: 9
            anchors.verticalCenter: parent.verticalCenter
            width: 17
            height: 17
            radius: 4
            color: partCheck.checked ? Theme.accent : Theme.background
            border.color: partCheck.checked ? Theme.accent : Theme.faint
            Text {
                anchors.centerIn: parent
                text: "✓"
                visible: partCheck.checked
                color: Theme.background
                font.family: Theme.font
                font.pixelSize: Theme.fontSmall
                font.weight: Font.Bold
            }
        }
        contentItem: Text {
            id: partLabel
            leftPadding: 33
            text: partCheck.text
            verticalAlignment: Text.AlignVCenter
            color: partCheck.checked ? Theme.text : Theme.muted
            font.family: Theme.font
            font.pixelSize: Theme.fontSmall
        }
        background: Rectangle {
            radius: 8
            color: partCheck.checked ? Theme.alpha(Theme.accent, .13) : partCheck.hovered ? Theme.panel : Theme.surface
            border.color: partCheck.activeFocus || partCheck.checked ? Theme.accent : Theme.edge
        }
    }

    component AsrEventButton: UiButton {
        id: eventButton
        required property string eventKey
        objectName: "asrEvent_" + eventKey
        text: page.asrEventEntries.find(function(event) { return event.value === eventButton.eventKey }).label
        visible: page.availableAsrEvents.some(function(event) { return event.value === eventButton.eventKey })
        primary: page.activeAsrEvent === eventKey
        buttonHeight: 34
        onClicked: page.selectedAsrEvent = eventKey
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0
        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: 24
            Layout.rightMargin: 24
            Layout.topMargin: 14
            Layout.bottomMargin: 12
            spacing: 14
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2
                Text { text: "设置"; color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.fontTitle; font.weight: Font.DemiBold }
                Text { Layout.fillWidth: true; text: "反馈参数保存后应用，界面偏好即时保存。"; color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontSmall; wrapMode: Text.Wrap }
            }
            Rectangle {
                visible: page.dirty && page.width >= 650
                implicitWidth: dirtyText.implicitWidth + 20
                implicitHeight: 28
                radius: 14
                color: Theme.alpha(Theme.accent, .12)
                border.color: Theme.alpha(Theme.accent, .42)
                Text { id: dirtyText; anchors.centerIn: parent; text: "有未保存更改"; color: Theme.accent; font.family: Theme.font; font.pixelSize: Theme.fontMicro }
            }
            Rectangle {
                id: modeSwitch
                objectName: "settingsModeSwitch"
                Layout.preferredWidth: 142
                Layout.preferredHeight: 38
                radius: 10
                color: Theme.panel
                border.color: Theme.edge
                Accessible.name: "设置模式"
                Rectangle {
                    x: page.advanced ? modeSwitch.width / 2 : 3
                    y: 3
                    width: modeSwitch.width / 2 - 3
                    height: modeSwitch.height - 6
                    radius: 7
                    color: Theme.alpha(Theme.accent, .19)
                    border.color: Theme.alpha(Theme.accent, .55)
                    Behavior on x { NumberAnimation { duration: Theme.shortDuration; easing.type: Easing.OutCubic } }
                }
                Row {
                    anchors.fill: parent
                    anchors.margins: 3
                    ModeButton { objectName: "settingsMode_simple"; text: "简单"; width: parent.width / 2; height: parent.height }
                    ModeButton { objectName: "settingsMode_advanced"; mode: "advanced"; text: "高级"; width: parent.width / 2; height: parent.height }
                }
            }
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: Theme.edge }
        Flow {
            visible: page.narrow
            Layout.fillWidth: true
            Layout.leftMargin: 20
            Layout.rightMargin: 20
            Layout.topMargin: 10
            spacing: 6
            Repeater {
                model: page.categoryEntries
                delegate: UiButton {
                    required property var modelData
                    objectName: "settingsCategory_" + modelData.key
                    text: modelData.label
                    primary: page.category === modelData.key
                    quiet: page.category !== modelData.key
                    buttonHeight: 34
                    font.pixelSize: Theme.fontSmall
                    onClicked: page.chooseCategory(modelData.key)
                }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.leftMargin: 20
            Layout.rightMargin: 20
            Layout.topMargin: page.narrow ? 6 : 16
            Layout.bottomMargin: 0
            spacing: 18
            ColumnLayout {
                visible: !page.narrow
                Layout.preferredWidth: page.width < 1040 ? 166 : 190
                Layout.fillHeight: true
                spacing: 6
                Repeater {
                    model: page.categoryEntries
                    delegate: RailButton {
                        required property var modelData
                        property string categoryKey: modelData.key
                        objectName: "settingsCategory_" + categoryKey
                        Layout.fillWidth: true
                        label: modelData.label
                        hint: modelData.hint
                        selected: page.category === modelData.key
                        onChosen: page.chooseCategory(modelData.key)
                    }
                }
                Item { Layout.fillHeight: true }
                Text {
                    Layout.fillWidth: true
                    text: page.advanced ? "可编辑每项反馈的完整参数。" : "常用设置。项目旁会提示可自定义的高级选项。"
                    color: Theme.faint
                    font.family: Theme.font
                    font.pixelSize: Theme.fontMicro
                    wrapMode: Text.Wrap
                    lineHeight: 1.4
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: 0
                ScrollView {
                    id: settingsScroll
                    objectName: "settingsScroll"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    clip: true
                    contentWidth: availableWidth
                    ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                    ColumnLayout {
                        width: Math.max(0, settingsScroll.availableWidth - 10)
                        x: 4
                        spacing: 16

                        ColumnLayout {
                            visible: page.category === "personal"
                            Layout.fillWidth: true
                            spacing: 14
                            SectionHeading { title: "全局强度上限"; caption: "0–200 · 默认 100" }
                            SettingNumber { objectName: "globalStrengthLimit"; Layout.fillWidth: true; label: "统一上限"; integer: true; minimum: 0; maximum: 200; value: page.read("global_strength_limit", 100); onEdited: value => page.write("global_strength_limit", value) }
                            Note { text: "实际输出同时受全局上限和 DG-LAB APP 的通道上限约束。曲线倍率与移动配置都不能绕过此上限。" }
                            Repeater {
                                model: page.eventEntries
                                delegate: ColumnLayout {
                                    id: eventSection
                                    required property var modelData
                                    readonly property string eventPath: "events." + modelData.key
                                    readonly property bool death: modelData.key === "death"
                                    Layout.fillWidth: true
                                    spacing: 10
                                    SectionHeading { title: eventSection.modelData.label; caption: eventSection.death && !!bridge.view.challengeLatched ? "挑战已锁定" : "识别与反馈" }
                                    UiToggle { objectName: eventSection.modelData.key + "FeedbackEnabled"; Layout.fillWidth: true; text: "启用" + eventSection.modelData.label + "反馈"; checkedValue: page.read(eventSection.eventPath + ".enabled", true); onChanged: value => page.write(eventSection.eventPath + ".enabled", value) }
                                    SettingNumber { objectName: eventSection.modelData.key + "FeedbackStrength"; Layout.fillWidth: true; label: "目标强度"; integer: true; minimum: 0; maximum: 200; value: page.read(eventSection.eventPath + ".strength", 0); onEdited: value => page.write(eventSection.eventPath + ".strength", value) }
                                    SettingWaveform { objectName: eventSection.modelData.key + "FeedbackWaveform"; Layout.fillWidth: true; waveforms: bridge.waveforms; value: page.read(eventSection.eventPath + ".waveform", eventSection.modelData.key); onEdited: value => page.write(eventSection.eventPath + ".waveform", value) }
                                    AdvancedLink {
                                        objectName: "advancedHint_" + eventSection.modelData.key
                                        visible: !page.advanced && (eventSection.death || page.personalAvailable)
                                        detail: eventSection.death ? "调整死亡反馈方式与时长" : "自定义" + eventSection.modelData.label + " ASR"
                                        eventKey: eventSection.death ? "" : eventSection.modelData.key
                                    }
                                    SettingNumber { visible: page.advanced; Layout.fillWidth: true; label: eventSection.death ? "持续时长" : "手动定时反馈时长"; suffix: "秒"; minimum: .1; maximum: 30; value: page.read(eventSection.eventPath + ".duration", 1); enabled: !eventSection.death || page.read("death_mode", "timed") !== "challenge"; onEdited: value => page.write(eventSection.eventPath + ".duration", value) }
                                    UiButton { visible: page.advanced && !eventSection.death && page.personalAvailable; Layout.alignment: Qt.AlignLeft; text: "编辑" + eventSection.modelData.label + " ASR →"; quiet: true; onClicked: page.openAsrEvent(eventSection.modelData.key) }
                                    Note { visible: page.advanced && eventSection.death; text: "死亡反馈方式" }
                                    UiChoice { objectName: eventSection.death ? "deathFeedbackMode" : ""; visible: page.advanced && eventSection.death; Layout.fillWidth: true; model: [{label:"定时反馈",value:"timed"},{label:"一次也不能死 · 重启清除",value:"challenge"}]; selectedValue: bridge.view.challengeLatched ? "challenge" : page.read("death_mode", "timed"); enabled: !bridge.view.challengeLatched; onChosen: value => page.write("death_mode", value) }
                                    Note { visible: eventSection.death && (!!bridge.view.challengeLatched || page.read("death_mode", "timed") === "challenge"); text: bridge.view.challengeLatched ? "死亡挑战已锁定，重启软件后解除。" : "死亡后保持挑战反馈，需重启软件清除。"; color: Theme.accent }
                                }
                            }
                            ColumnLayout {
                                visible: !page.vehicleCurrent
                                Layout.fillWidth: true
                                spacing: 14
                                SectionHeading { title: "雷霆压制（BETA）"; caption: "仅步兵模式" }
                                UiToggle { Layout.fillWidth: true; text: "启用雷霆识别"; checkedValue: !!page.read("suppression_enabled", false); onChanged: value => { page.write("suppression_enabled", value); if (!value) page.write("suppression_feedback_enabled", false) } }
                                SuppressionModelChoice {
                                    objectName: "drawerSuppressionModelChoice"
                                    Layout.fillWidth: true
                                    selectedModel: page.read("suppression_model", "round9_e5")
                                    suppressionEnabled: !!page.read("suppression_enabled", false)
                                    choiceEnabled: !bridge.busy && !bridge.view.pure && !bridge.view.running
                                    draftMode: true
                                    draftDirty: page.read("suppression_model", "round9_e5") !== bridge.config.suppression_model
                                    onChosen: value => page.write("suppression_model", value)
                                }
                                UiToggle { objectName: "suppressionFeedbackEnabled"; Layout.fillWidth: true; text: "压制反馈"; checkedValue: !!page.read("suppression_feedback_enabled", false); enabled: !!page.read("suppression_enabled", false); onChanged: value => page.write("suppression_feedback_enabled", value) }
                                Note { text: "压制触发确认" }
                                UiChoice {
                                    objectName: "suppressionOnsetChoice"
                                    Layout.fillWidth: true
                                    Accessible.name: "压制触发确认"
                                    model: [{label:"单帧触发（默认）", value:"single_frame"}, {label:"3 帧 2 票", value:"two_of_three"}]
                                    selectedValue: page.read("suppression_onset", "single_frame")
                                    onChosen: value => page.write("suppression_onset", value)
                                }
                                SettingNumber { objectName: "suppressionFeedbackStrength"; Layout.fillWidth: true; label: "压制目标强度"; integer: true; minimum: 0; maximum: 200; value: page.read("suppression_strength", 30); onEdited: value => page.write("suppression_strength", value) }
                                SettingWaveform { objectName: "suppressionFeedbackWaveform"; Layout.fillWidth: true; label: "压制波形"; waveforms: bridge.waveforms; value: page.read("suppression_waveform", "official_compression"); onEdited: value => page.write("suppression_waveform", value) }
                                AdvancedLink { objectName: "advancedHint_suppression"; detail: "自定义压制 ASR（BETA）"; eventKey: "suppression" }
                                UiButton { visible: page.advanced; Layout.alignment: Qt.AlignLeft; text: "编辑压制 ASR（BETA） →"; quiet: true; onClicked: page.openAsrEvent("suppression") }
                            }
                            SectionHeading { title: "本机驾驶 HUD 自用" }
                            UiToggle { Layout.fillWidth: true; text: "启用本机载具 HUD"; checkedValue: !!page.read("vehicle_local_enabled", false); enabled: !bridge.view.pure; onChanged: value => page.write("vehicle_local_enabled", value) }
                            Note { text: "步兵使用方式也可启用；载具反馈参数在载具反馈内配置。" }
                        }

                        ColumnLayout {
                            visible: page.category === "vehicle"
                            Layout.fillWidth: true
                            spacing: 12
                            SectionHeading { title: "载具反馈"; caption: "实验功能" }
                            UiToggle { Layout.fillWidth: true; text: "启用车况共享"; checkedValue: !!page.read("vehicle_share.enabled", false); onChanged: value => page.write("vehicle_share.enabled", value) }
                            UiToggle { Layout.fillWidth: true; text: "启用载具反馈"; checkedValue: !!page.read("vehicle.feedback_enabled", false); onChanged: value => page.write("vehicle.feedback_enabled", value) }
                            UiToggle { Layout.fillWidth: true; text: "本机载具 HUD 自用"; checkedValue: !!page.read("vehicle_local_enabled", false); enabled: !bridge.view.pure; onChanged: value => page.write("vehicle_local_enabled", value) }
                            UiToggle { Layout.fillWidth: true; text: "驾驶员本机人物识别"; checkedValue: !!page.read("driver_local_personal", false); enabled: !bridge.view.pure; onChanged: value => page.write("driver_local_personal", value) }
                            Note { text: "载具识别间隔为 0.2 秒。角色和纯接收方式在运行页选择。" }
                            SectionHeading { title: "启用部件"; caption: "可多选" }
                            Flow {
                                Layout.fillWidth: true
                                spacing: 8
                                PartCheck { part: "hull" }
                                PartCheck { part: "ammo" }
                                PartCheck { part: "turret" }
                                PartCheck { part: "engine" }
                                PartCheck { part: "mobility" }
                            }
                            SectionHeading { title: "配置部件" }
                            Note { text: "选择下方要编辑的部件。各部件分别保存强度、阈值、时长和波形。" }
                            UiChoice { objectName: "componentSelect"; Layout.fillWidth: true; model: page.partEntries; selectedValue: page.selectedPart; onChosen: value => page.selectedPart = value }
                            SectionHeading { title: "状态下降反馈" }
                            UiToggle { Layout.fillWidth: true; text: "下降反馈"; checkedValue: !!page.read("vehicle.components." + page.selectedPart + ".damage_enabled", false); onChanged: value => page.write("vehicle.components." + page.selectedPart + ".damage_enabled", value) }
                            SettingNumber { objectName: "componentDamageStrength"; Layout.fillWidth: true; label: "下降最大强度"; integer: true; minimum: 0; maximum: 200; value: page.read("vehicle.components." + page.selectedPart + ".damage_max_strength", 0); onEdited: value => page.write("vehicle.components." + page.selectedPart + ".damage_max_strength", value) }
                            SettingNumber { visible: page.advanced; Layout.fillWidth: true; label: "满强度下降比例点"; minimum: 1; maximum: 100; suffix: "pp"; value: page.read("vehicle.components." + page.selectedPart + ".damage_full_scale_pp", 30); onEdited: value => page.write("vehicle.components." + page.selectedPart + ".damage_full_scale_pp", value) }
                            SettingNumber { visible: page.advanced; Layout.fillWidth: true; label: "下降时长"; minimum: .1; maximum: 30; suffix: "秒"; value: page.read("vehicle.components." + page.selectedPart + ".damage_duration", 1); onEdited: value => page.write("vehicle.components." + page.selectedPart + ".damage_duration", value) }
                            SettingWaveform { Layout.fillWidth: true; label: "下降波形"; waveforms: bridge.waveforms; value: page.read("vehicle.components." + page.selectedPart + ".damage_waveform", ""); onEdited: value => page.write("vehicle.components." + page.selectedPart + ".damage_waveform", value) }
                            AdvancedLink { objectName: "advancedHint_vehicleDamage"; detail: "自定义下降幅度和反馈时长" }
                            SectionHeading { title: "低状态与持续反馈" }
                            UiToggle { Layout.fillWidth: true; text: "低状态反馈"; checkedValue: !!page.read("vehicle.components." + page.selectedPart + ".low_enabled", false); onChanged: value => page.write("vehicle.components." + page.selectedPart + ".low_enabled", value) }
                            SettingNumber { visible: page.advanced; Layout.fillWidth: true; label: "低状态阈值"; minimum: 1; maximum: 95; suffix: "%"; value: page.read("vehicle.components." + page.selectedPart + ".low_threshold_pct", 30); onEdited: value => page.write("vehicle.components." + page.selectedPart + ".low_threshold_pct", value) }
                            SettingNumber { Layout.fillWidth: true; label: "低状态持续强度"; integer: true; minimum: 0; maximum: 200; value: page.read("vehicle.components." + page.selectedPart + ".low_strength", 0); onEdited: value => page.write("vehicle.components." + page.selectedPart + ".low_strength", value) }
                            SettingWaveform { Layout.fillWidth: true; label: "持续波形"; waveforms: bridge.waveforms; value: page.read("vehicle.components." + page.selectedPart + ".low_waveform", ""); onEdited: value => page.write("vehicle.components." + page.selectedPart + ".low_waveform", value) }
                            AdvancedLink { objectName: "advancedHint_vehicleLow"; detail: "自定义低状态阈值、进入和恶化反馈" }
                            ColumnLayout {
                                visible: page.advanced
                                Layout.fillWidth: true
                                spacing: 12
                                SectionHeading { title: "进入低状态" }
                                SettingNumber { Layout.fillWidth: true; label: "进入低档强度"; integer: true; minimum: 0; maximum: 200; value: page.read("vehicle.components." + page.selectedPart + ".entry_strength", 0); onEdited: value => page.write("vehicle.components." + page.selectedPart + ".entry_strength", value) }
                                SettingNumber { Layout.fillWidth: true; label: "进入低档时长"; minimum: .1; maximum: 30; suffix: "秒"; value: page.read("vehicle.components." + page.selectedPart + ".entry_duration", 1); onEdited: value => page.write("vehicle.components." + page.selectedPart + ".entry_duration", value) }
                                SettingWaveform { Layout.fillWidth: true; label: "进入低档波形"; waveforms: bridge.waveforms; value: page.read("vehicle.components." + page.selectedPart + ".entry_waveform", ""); onEdited: value => page.write("vehicle.components." + page.selectedPart + ".entry_waveform", value) }
                                SectionHeading { title: "低状态恶化" }
                                SettingNumber { Layout.fillWidth: true; label: "恶化强度"; integer: true; minimum: 0; maximum: 200; value: page.read("vehicle.components." + page.selectedPart + ".worsen_strength", 0); onEdited: value => page.write("vehicle.components." + page.selectedPart + ".worsen_strength", value) }
                                SettingNumber { Layout.fillWidth: true; label: "恶化时长"; minimum: .1; maximum: 30; suffix: "秒"; value: page.read("vehicle.components." + page.selectedPart + ".worsen_duration", 1); onEdited: value => page.write("vehicle.components." + page.selectedPart + ".worsen_duration", value) }
                                SettingWaveform { Layout.fillWidth: true; label: "恶化波形"; waveforms: bridge.waveforms; value: page.read("vehicle.components." + page.selectedPart + ".worsen_waveform", ""); onEdited: value => page.write("vehicle.components." + page.selectedPart + ".worsen_waveform", value) }
                            }
                        }

                        ColumnLayout {
                            visible: page.category === "runtime"
                            Layout.fillWidth: true
                            spacing: 12
                            SectionHeading { title: "通道" }
                            UiChoice { Layout.fillWidth: true; model: [{label:"A 通道",value:"A"},{label:"B 通道",value:"B"},{label:"A ＋ B 通道",value:"both"}]; selectedValue: page.read("channel", "A"); onChosen: value => page.write("channel", value) }
                            Note { text: "APP 上限由 APP 回传。当前主界面数值只代表本会话最新提交，不是实体设备读数。" }
                            SectionHeading { title: "识别设备" }
                            RowLayout {
                                Layout.fillWidth: true
                                Text { text: "独立显卡 · DirectML"; color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontSmall; Layout.fillWidth: true }
                                Text { text: bridge.view.device || "尚未加载"; color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.fontSmall; elide: Text.ElideRight; Layout.maximumWidth: page.width * .45; horizontalAlignment: Text.AlignRight }
                            }
                            AdvancedLink { detail: "选择识别设备、调整间隔和置信度" }
                            UiChoice { visible: page.advanced; Layout.fillWidth: true; model: bridge.devices; selectedValue: page.read("adapter_index", -1); enabled: !bridge.view.pure; onChosen: value => page.write("adapter_index", value) }
                            UiButton { visible: page.advanced; text: "刷新显卡"; enabled: !bridge.busy && !bridge.view.pure; quiet: true; onClicked: bridge.action("refresh_devices") }
                            SettingNumber { visible: page.advanced; Layout.fillWidth: true; label: "识别间隔"; minimum: .1; maximum: 5; suffix: "秒"; value: page.read("frame_interval", .5); enabled: !bridge.view.pure; onEdited: value => page.write("frame_interval", value) }
                            SettingNumber { visible: page.advanced; Layout.fillWidth: true; label: "置信度门槛"; minimum: .01; maximum: 1; value: page.read("confidence", .85); enabled: !bridge.view.pure; onEdited: value => page.write("confidence", value) }
                            SectionHeading { title: "服务端口"; caption: "更改后重启" }
                            AdvancedLink { detail: "自定义中继、API 和共享端口" }
                            SettingNumber { visible: page.advanced; Layout.fillWidth: true; label: "中继端口"; integer: true; minimum: 1024; maximum: 65535; value: page.read("relay_port", 9999); onEdited: value => page.write("relay_port", value) }
                            SettingNumber { visible: page.advanced; Layout.fillWidth: true; label: "API 端口"; integer: true; minimum: 1024; maximum: 65535; value: page.read("api_port", 8000); onEdited: value => page.write("api_port", value) }
                            SettingNumber { visible: page.advanced; Layout.fillWidth: true; label: "共享端口"; integer: true; minimum: 1024; maximum: 65535; value: page.read("vehicle_share.port", 8766); onEdited: value => page.write("vehicle_share.port", value) }
                            SectionHeading { title: "诊断" }
                            UiButton { Layout.fillWidth: true; text: page.diagnosticExpanded ? "收起诊断" : "展开诊断"; quiet: true; onClicked: page.diagnosticExpanded = !page.diagnosticExpanded }
                            TextArea { visible: page.diagnosticExpanded; Layout.fillWidth: true; Layout.preferredHeight: 260; readOnly: true; selectByMouse: true; text: bridge.diagnostics; color: Theme.muted; font.family: Theme.mono; font.pixelSize: Theme.fontMicro; wrapMode: TextEdit.WrapAnywhere; background: Rectangle { color: Theme.panel; border.color: Theme.edge; radius: 10 } }
                            RowLayout { Layout.fillWidth: true; UiButton { text: "导出诊断"; iconName: "export"; enabled: !bridge.busy; onClicked: bridge.action("export_diagnostics") } UiButton { text: "打开数据目录"; enabled: !bridge.busy; onClicked: bridge.action("open_data_dir") } }
                        }

                        ColumnLayout {
                            visible: page.category === "interface"
                            Layout.fillWidth: true
                            spacing: 14
                            SectionHeading { title: "动画" }
                            UiChoice { Layout.fillWidth: true; model: [{label:"完整",value:"full"},{label:"简化",value:"reduced"},{label:"关闭",value:"off"}]; selectedValue: bridge.ui.motion; onChosen: value => bridge.setPreference("motion", value) }
                            UiToggle { Layout.fillWidth: true; text: "显示识别预览"; checkedValue: !!bridge.ui.preview; enabled: !bridge.view.pure; onChanged: value => bridge.setPreference("preview", value) }
                            SectionHeading { title: "只读悬浮窗" }
                            UiToggle { objectName: "miniEnabledToggle"; Layout.fillWidth: true; text: "启用悬浮窗"; checkedValue: bridge.ui.mini === true; onChanged: value => bridge.setPreference("mini", value) }
                            Text { text: "只读、点击穿透、不夺取游戏焦点；位置、显示器与透明度沿用原有路径。" ; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontSmall; wrapMode: Text.Wrap; lineHeight: 1.45; Layout.fillWidth: true }
                            UiChoice { objectName: "miniStyleChoice"; Layout.fillWidth: true; model: [{label:"常规样式 · 状态与双通道",value:"full"},{label:"精简样式 · 当前事件与强度",value:"compact"}]; selectedValue: bridge.ui.miniStyle || "full"; onChosen: value => bridge.setPreference("miniStyle", value) }
                            AdvancedLink { detail: "自定义悬浮窗位置、显示器和透明度" }
                            UiChoice { visible: page.advanced; Layout.fillWidth: true; model: [{label:"右上角",value:"top-right"},{label:"左上角",value:"top-left"},{label:"右下角",value:"bottom-right"},{label:"左下角",value:"bottom-left"}]; selectedValue: bridge.ui.miniCorner || "top-right"; onChosen: value => bridge.setPreference("miniCorner", value) }
                            SettingNumber { visible: page.advanced; Layout.fillWidth: true; label: "显示器编号"; integer: true; minimum: 0; maximum: 32; value: bridge.ui.miniMonitor; onEdited: value => bridge.setPreference("miniMonitor", value) }
                            SettingNumber { visible: page.advanced; Layout.fillWidth: true; label: "透明度"; minimum: .4; maximum: 1; value: bridge.ui.miniOpacity; onEdited: value => bridge.setPreference("miniOpacity", value) }
                            SectionHeading { title: "文件与配置" }
                            Note { text: "新界面使用独立数据目录。兼容导入保留旧配置备份，不自动开始反馈或共享。" }
                            UiButton { text: "打开数据目录"; onClicked: bridge.action("open_data_dir") }
                        }

                        ColumnLayout {
                            visible: page.category === "challenge"
                            Layout.fillWidth: true
                            spacing: 14
                            SectionHeading { title: "挑战规则"; caption: "条件、动作与重置" }
                            AdvancedLink { objectName: "challengeAdvancedLink"; detail: "编辑挑战规则" }
                            Note { visible: !page.advanced; text: "自定义规则在高级模式下生效。「一次也不能死」可在高级设置的人物反馈中选择。" }
                            Loader {
                                active: page.category === "challenge" && page.advanced
                                visible: active
                                Layout.fillWidth: true
                                sourceComponent: ChallengeEditor {
                                    rules: page.read("challenge_rules", [])
                                    waveforms: bridge.waveforms
                                    enabled: !page.awaitingSave
                                    onEdited: rules => page.write("challenge_rules", rules)
                                }
                            }
                        }

                        ColumnLayout {
                            visible: page.category === "asr"
                            Layout.fillWidth: true
                            spacing: 14
                            SectionHeading { title: "ASR 曲线"; caption: "起始 · 持续 · 释放" }
                            Note { visible: !page.activeAsrEvent; text: "当前载具角色使用驾驶员分享的车况，或可在载具反馈中启用驾驶员本机人物识别。" }
                            Note { visible: !page.advanced && !!page.activeAsrEvent; text: "ASR 可以为事件自定义起始、持续和结束时的强度变化。各事件默认关闭。" }
                            AdvancedLink { visible: !page.advanced && !!page.activeAsrEvent; detail: "自定义各事件的 ASR 曲线" }
                            Flow {
                                visible: page.advanced && page.availableAsrEvents.length > 1
                                Layout.fillWidth: true
                                spacing: 8
                                AsrEventButton { eventKey: "suppression" }
                                AsrEventButton { eventKey: "bleeding" }
                                AsrEventButton { eventKey: "incap" }
                            }
                            ColumnLayout {
                                visible: page.advanced && !!page.activeAsrEvent
                                Layout.fillWidth: true
                                spacing: 12
                                SectionHeading {
                                    title: page.activeAsrEvent === "bleeding" ? "流血" : page.activeAsrEvent === "incap" ? "濒死" : "雷霆压制（BETA）"
                                    caption: page.asrEnabled ? page.asrCanEnable ? "已开启" : "等待键盘保护" : "已关闭"
                                }
                                UiToggle {
                                    objectName: "asrGuardEnable"
                                    visible: page.personalAsr
                                    Layout.fillWidth: true
                                    text: "启用键盘保护"
                                    checkedValue: page.keyboardProtection
                                    enabled: !page.awaitingSave
                                    onChanged: value => page.write("overlay_key_guard.enabled", value)
                                }
                                Note {
                                    objectName: "asrGuardReminder"
                                    visible: page.personalAsr
                                    color: Theme.accent
                                    text: "流血和濒死 ASR 需要键盘保护。请在「反馈 → 键盘保护」按你在《Squad》里的实际设置添加地图、计分栏等会遮挡 HUD 的按键。未绑定时，键盘保护不会拦截任何按键。"
                                }
                                UiToggle {
                                    objectName: "asrCustomToggle"
                                    Layout.fillWidth: true
                                    text: "启用此事件的 ASR"
                                    checkedValue: page.asrEnabled
                                    enabled: !page.awaitingSave && (page.asrCanEnable || page.asrEnabled)
                                    onChanged: value => page.setAsrCustom(value)
                                }
                                UiButton { objectName: "resetAsrPreset"; text: "恢复内置曲线"; quiet: true; buttonHeight: 32; font.pixelSize: Theme.fontSmall; enabled: page.asrEditable; onClicked: page.resetAsrPreset() }
                                Rectangle {
                                    Layout.fillWidth: true
                                    implicitHeight: curve.implicitHeight
                                    radius: 12
                                    color: "#101315"
                                    border.color: Theme.edge
                                    border.width: 1
                                    AsrCurveEditor {
                                        id: curve
                                        objectName: "asrCurve"
                                        anchors.fill: parent
                                        anchors.margins: 1
                                        attackPeakPct: page.shownAsrNumber("attack_peak_pct")
                                        attackSeconds: page.shownAsrNumber("attack_seconds")
                                        sustainPct: page.shownAsrNumber("sustain_pct")
                                        releaseSeconds: page.shownAsrNumber("release_seconds")
                                        attackCurve: page.shownAsrCurve("attack_curve")
                                        releaseCurve: page.shownAsrCurve("release_curve")
                                        editable: page.asrEditable
                                        onEdited: (field, value) => page.setAsr(field, value)
                                    }
                                }
                                UiButton { objectName: "asrGuideToggle"; Layout.alignment: Qt.AlignLeft; text: page.asrGuideExpanded ? "收起编辑指南" : "怎么编辑 ASR 曲线"; quiet: true; buttonHeight: 32; font.pixelSize: Theme.fontSmall; onClicked: page.asrGuideExpanded = !page.asrGuideExpanded }
                                Note {
                                    visible: page.asrGuideExpanded
                                    text: "确认事件后触发峰值，回落后维持持续倍率。确认事件结束后，强度按释放曲线归零。启用该事件的 ASR 后，可用鼠标拖动峰值、回落时长、持续倍率和释放时长。最后保存并应用。"
                                }
                                Note { visible: page.asrGuideExpanded; text: "强度倍率以该事件的基础强度为基准。实际输出受全局上限和 APP 通道上限约束。" }
                                UiButton { Layout.alignment: Qt.AlignLeft; text: page.asrExactExpanded ? "收起精确数值" : "展开精确数值"; quiet: true; onClicked: page.asrExactExpanded = !page.asrExactExpanded }
                                GridLayout {
                                    visible: page.asrExactExpanded
                                    Layout.fillWidth: true
                                    columns: page.width < 1080 ? 1 : 2
                                    columnSpacing: 18
                                    rowSpacing: 8
                                    SettingNumber { objectName: "asrAttackPeak"; Layout.fillWidth: true; label: "峰值倍率"; integer: true; minimum: 0; maximum: 1000; suffix: "%"; value: page.shownAsrNumber("attack_peak_pct"); enabled: page.asrEditable; onEdited: value => page.setAsr("attack_peak_pct", value) }
                                    SettingNumber { objectName: "asrAttackSeconds"; Layout.fillWidth: true; label: "回落时长"; minimum: 0; maximum: 30; suffix: "秒"; value: page.shownAsrNumber("attack_seconds"); enabled: page.asrEditable; onEdited: value => page.setAsr("attack_seconds", value) }
                                    SettingNumber { objectName: "asrSustainPct"; Layout.fillWidth: true; label: "持续倍率"; integer: true; minimum: 0; maximum: 1000; suffix: "%"; value: page.shownAsrNumber("sustain_pct"); enabled: page.asrEditable; onEdited: value => page.setAsr("sustain_pct", value) }
                                    SettingNumber { objectName: "asrReleaseSeconds"; Layout.fillWidth: true; label: "释放时长"; minimum: 0; maximum: 30; suffix: "秒"; value: page.shownAsrNumber("release_seconds"); enabled: page.asrEditable; onEdited: value => page.setAsr("release_seconds", value) }
                                    ColumnLayout { Layout.fillWidth: true; spacing: 4; Note { text: "回落曲线" } UiChoice { Layout.fillWidth: true; model: [{label:"线性",value:"linear"},{label:"Ease in",value:"ease_in"},{label:"Ease out",value:"ease_out"},{label:"Smoothstep",value:"smoothstep"},{label:"阶跃",value:"step"}]; selectedValue: page.shownAsrCurve("attack_curve"); enabled: page.asrEditable; onChosen: value => page.setAsr("attack_curve", value) } }
                                    ColumnLayout { Layout.fillWidth: true; spacing: 4; Note { text: "释放曲线" } UiChoice { Layout.fillWidth: true; model: [{label:"线性",value:"linear"},{label:"Ease in",value:"ease_in"},{label:"Ease out",value:"ease_out"},{label:"Smoothstep",value:"smoothstep"},{label:"阶跃",value:"step"}]; selectedValue: page.shownAsrCurve("release_curve"); enabled: page.asrEditable; onChosen: value => page.setAsr("release_curve", value) } }
                                }
                                Note { visible: page.asrExactExpanded; text: "精确输入最高支持 1000% 倍率和 30 秒时长。" }
                            }
                        }
                        Item { Layout.fillWidth: true; implicitHeight: 20 }
                    }
                }
                Rectangle { Layout.fillWidth: true; height: 1; color: Theme.edge }
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.margins: 14
                    spacing: 10
                    Text {
                        Layout.fillWidth: true
                        visible: text.length > 0
                        text: page.saveMessage || (page.awaitingSave ? "正在验证并保存…" : bridge.lastError || "")
                        color: bridge.lastError ? Theme.error : page.awaitingSave ? Theme.accent : Theme.muted
                        font.family: Theme.font
                        font.pixelSize: Theme.fontSmall
                        wrapMode: Text.Wrap
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        UiButton { text: "还原草稿"; enabled: page.dirty && !bridge.busy; onClicked: page.reloadDraft() }
                        Item { Layout.fillWidth: true }
                        UiButton { objectName: "saveSettings"; text: page.awaitingSave ? "保存中…" : "保存并应用"; primary: true; enabled: page.dirty && !bridge.busy && !page.awaitingSave; onClicked: page.markAwaiting() }
                    }
                }
            }
        }
    }
}
