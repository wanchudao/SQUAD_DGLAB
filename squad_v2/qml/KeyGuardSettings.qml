import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: panel
    objectName: "keyGuardSettings"
    property var config: ({})
    property var view: ({})
    property bool expanded: false
    readonly property var guardConfig: config.overlay_key_guard || ({enabled: false, keys: []})
    readonly property var selectedKeys: guardConfig.keys || []
    readonly property var status: view.keyGuardStatus || ({installed: false, active: false, reason: "保护服务尚未运行", error: "", blocked_count: 0})
    readonly property var supportedKeys: {
        var values = []
        for (var i = 65; i <= 90; ++i) values.push(String.fromCharCode(i))
        for (var n = 0; n <= 9; ++n) values.push(String(n))
        for (var f = 1; f <= 12; ++f) values.push("F" + f)
        return values.concat(["Tab", "CapsLock", "Space", "Backspace", "Insert", "Delete", "Home", "End", "PageUp", "PageDown", "Up", "Down", "Left", "Right"])
    }
    readonly property var availableKeys: {
        var choices = []
        for (var i = 0; i < supportedKeys.length; ++i) {
            if (selectedKeys.indexOf(supportedKeys[i]) < 0)
                choices.push({label: supportedKeys[i], value: supportedKeys[i]})
        }
        return choices
    }
    readonly property string statusText: {
        if (status.error) return "失败 · " + status.error
        if (status.active) return "正在保护 · 已拦截 " + (status.blocked_count || 0) + " 次"
        if (!guardConfig.enabled) return "未运行 · 配置未启用"
        if (!selectedKeys.length) return "未运行 · 尚未绑定按键，不生效"
        if (status.installed) return "已安装 · 待保护"
        return "未运行 · 保护服务未安装"
    }

    function saveGuard(enabled, keys) {
        if (bridge.busy) return
        bridge.applyConfig({overlay_key_guard: {enabled: enabled, keys: keys}})
    }
    function addKey(key) {
        if (!key || supportedKeys.indexOf(key) < 0 || selectedKeys.indexOf(key) >= 0 || selectedKeys.length >= 8) return
        var keys = selectedKeys.slice()
        keys.push(key)
        saveGuard(guardConfig.enabled === true, keys)
    }
    function removeKey(key) {
        var keys = selectedKeys.slice()
        var index = keys.indexOf(key)
        if (index < 0) return
        keys.splice(index, 1)
        saveGuard(guardConfig.enabled === true, keys)
    }

    implicitHeight: content.implicitHeight + 48
    radius: 18
    color: Theme.surface
    border.color: Theme.edge

    component Copy: Text {
        Layout.fillWidth: true
        color: Theme.muted
        font.family: Theme.font
        font.pixelSize: Theme.fontBody
        lineHeight: 1.45
        wrapMode: Text.Wrap
    }

    ColumnLayout {
        id: content
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 24 }
        spacing: 14
        Copy { text: "流血 / 濒死时的键盘保护"; color: Theme.text; font.pixelSize: Theme.fontSection; font.weight: Font.DemiBold }
        Copy { text: "自行选择地图、计分栏等功能对应的键盘单键，最多 8 个；没有默认按键。" }
        Copy {
            objectName: "keyGuardStatus"
            text: panel.statusText
            color: panel.status.error ? Theme.error : panel.status.active ? Theme.accent : Theme.muted
        }
        Copy { visible: !!panel.status.reason; text: String(panel.status.reason || ""); color: Theme.faint }
        UiButton {
            objectName: "keyGuardExpand"
            text: panel.expanded ? "收起键盘保护设置" : "设置保护按键  →"
            font.pixelSize: Theme.fontBody; quiet: true
            onClicked: panel.expanded = !panel.expanded
        }
        ColumnLayout {
            visible: panel.expanded
            Layout.fillWidth: true
            spacing: 12
            UiToggle {
                objectName: "keyGuardEnabled"
                Layout.fillWidth: true
                text: "启用键盘保护"
                checkedValue: panel.guardConfig.enabled === true
                enabled: !bridge.busy
                onChanged: value => panel.saveGuard(value, panel.selectedKeys.slice())
            }
            Copy { text: "已选单键 · " + panel.selectedKeys.length + " / 8"; color: Theme.text }
            Copy { visible: panel.selectedKeys.length === 0; text: "尚未绑定，开启后也不会拦截任何按键。"; color: Theme.faint }
            Flow {
                Layout.fillWidth: true
                spacing: 8
                Repeater {
                    model: panel.selectedKeys
                    delegate: UiButton {
                        required property string modelData
                        objectName: "keyGuardRemove_" + modelData
                        text: modelData + "  ×"
                        hint: "移除 " + modelData
                        enabled: !bridge.busy
                        onClicked: panel.removeKey(modelData)
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                UiChoice {
                    id: keyChoice
                    objectName: "keyGuardKeyChoice"
                    Layout.fillWidth: true
                    model: panel.availableKeys
                    selectedValue: ""
                    enabled: !bridge.busy && panel.selectedKeys.length < 8
                    onChosen: value => selectedValue = value
                }
                UiButton {
                    objectName: "keyGuardAdd"
                    text: "添加单键"
                    enabled: !bridge.busy && panel.selectedKeys.length < 8 && panel.supportedKeys.indexOf(keyChoice.selectedValue) >= 0 && panel.selectedKeys.indexOf(keyChoice.selectedValue) < 0
                    onClicked: panel.addKey(keyChoice.selectedValue)
                }
            }
            Copy { text: "每次更改立即保存并暂停运行，需要手动点击开始。只有 SQUAD 位于前台，且有效识别到流血或濒死时才保护；开启配置不代表已在拦截。" }
            Copy { text: "仅支持键盘单键；Esc 和 Shift / Ctrl / Alt / Win 组合键放行，包括 Shift+Tab。游戏聊天中，所选字母也会被拦截。已经打开的地图不会自动关闭，请用 Esc 关闭。"; color: Theme.faint }
        }
    }
}
