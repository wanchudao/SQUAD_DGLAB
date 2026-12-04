import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: editor
    objectName: "challengeEditor"
    required property var rules
    required property var waveforms
    property int ruleIndex: 0
    property int actionIndex: 0
    property string conditionKey: "when"
    property string message: ""
    readonly property var rule: rules[ruleIndex] || rules[0] || null
    readonly property int currentRule: rule && ruleIndex < rules.length ? ruleIndex : 0
    readonly property var action: rule ? rule.actions[actionIndex] || rule.actions[0] : null
    readonly property int currentAction: rule && actionIndex < rule.actions.length ? actionIndex : 0
    readonly property var events: [
        {label: "流血", value: "bleeding"}, {label: "濒死", value: "incap"}, {label: "死亡", value: "death"}
    ]
    readonly property var outputEvents: events.concat([{label: "压制（BETA）", value: "suppression"}])
    readonly property var actionTypes: [
        {label: "允许／触发反馈", value: "trigger"}, {label: "禁止反馈", value: "deny"},
        {label: "增加强度", value: "increase"}, {label: "降低强度", value: "decrease"},
        {label: "切换波形", value: "waveform"}, {label: "改变规则状态", value: "set_rule"}
    ]
    readonly property var ruleChoices: rules.map(function(item, index) {
        return {label: item.id + (item.enabled ? "" : " · 已禁用"), value: index}
    })
    readonly property bool strengthAction: !!action && (action.type === "increase" || action.type === "decrease")
    signal edited(var rules)
    spacing: 12

    function clone(value) { return JSON.parse(JSON.stringify(value)) }
    function send(next) {
        message = ""
        edited(next)
    }
    function selectRule(index) {
        ruleIndex = index
        actionIndex = 0
        conditionKey = "when"
        message = ""
    }
    function newLeaf() { return {type: "start", event: "bleeding"} }
    function newAction() { return {type: "decrease", event: "bleeding", amount: 0, minimum: 0, maximum: 200} }
    function addRule() {
        var next = clone(rules)
        var number = 1
        while (next.some(function(item) { return item.id === "规则 " + number })) ++number
        next.push({id: "规则 " + number, enabled: false, priority: 0, when: newLeaf(), reset_when: null,
                   effect: {mode: "while", stack: "replace", max_stacks: 1}, actions: [newAction()]})
        send(next)
        selectRule(next.length - 1)
    }
    function renameRule(name) {
        var old = rule.id
        var newId = name.trim()
        if (newId === old) return true
        if (!newId || rules.some(function(item) { return item.id === newId })) {
            message = "请输入非空且唯一的规则名称。"
            return false
        }
        var next = clone(rules)
        next[currentRule].id = newId
        next.forEach(function(item) {
            item.actions.forEach(function(step) {
                if (step.type === "set_rule" && step.rule_id === old) step.rule_id = newId
            })
        })
        send(next)
        return true
    }
    function removeRule() {
        var id = rule.id
        var users = rules.filter(function(item) {
            return item.id !== id && item.actions.some(function(step) { return step.type === "set_rule" && step.rule_id === id })
        })
        if (users.length) {
            message = "请先修改这些规则对本规则的引用：" + users.map(function(item) { return item.id }).join("、")
            return
        }
        var next = clone(rules)
        var index = currentRule
        next.splice(index, 1)
        send(next)
        selectRule(Math.max(0, Math.min(index, next.length - 1)))
    }
    function moveRule(delta) {
        var next = clone(rules)
        var index = currentRule
        var destination = index + delta
        if (destination < 0 || destination >= next.length) return
        next.splice(destination, 0, next.splice(index, 1)[0])
        send(next)
        selectRule(destination)
    }
    function setRule(key, value) {
        var next = clone(rules)
        next[currentRule][key] = value
        send(next)
    }
    function setEffect(key, value) {
        var effect = clone(rule.effect)
        effect[key] = value
        if (effect.mode === "temporary") effect.seconds = effect.seconds || 10
        else delete effect.seconds
        if (effect.stack === "replace") effect.max_stacks = 1
        setRule("effect", effect)
    }
    function selectCondition(key) {
        conditionKey = key
    }
    function addAction() {
        var next = clone(rule.actions)
        next.push(newAction())
        setRule("actions", next)
        actionIndex = next.length - 1
    }
    function removeAction() {
        if (rule.actions.length <= 1) return
        var next = clone(rule.actions)
        var index = currentAction
        next.splice(index, 1)
        setRule("actions", next)
        actionIndex = Math.min(index, next.length - 1)
    }
    function moveAction(delta) {
        var next = clone(rule.actions)
        var index = currentAction
        var destination = index + delta
        if (destination < 0 || destination >= next.length) return
        next.splice(destination, 0, next.splice(index, 1)[0])
        setRule("actions", next)
        actionIndex = destination
    }
    function replaceAction(value) {
        var next = clone(rule.actions)
        next[currentAction] = value
        setRule("actions", next)
    }
    function setAction(key, value) {
        var next = clone(action)
        next[key] = value
        replaceAction(next)
    }
    function setActionType(type) {
        if (type === action.type) return
        var next = {type: type, event: action.event || "bleeding"}
        if (type === "increase" || type === "decrease") {
            next.amount = action.amount || 0
            next.minimum = action.minimum || 0
            next.maximum = action.maximum === undefined ? 200 : action.maximum
        } else if (type === "set_rule") {
            next = {type: type, rule_id: rule.id, state: "reset"}
        } else if (type === "waveform") {
            next.waveform = action.waveform || (waveforms.length ? waveforms[0].value : next.event)
        }
        replaceAction(next)
    }

    component Hint: Text {
        Layout.fillWidth: true
        color: Theme.muted
        font.family: Theme.font
        font.pixelSize: Theme.fontSmall
        wrapMode: Text.Wrap
    }

    Hint { text: "已保存的规则在高级模式下生效。应用规则后，按运行页提示手动开始。" }
    Flow {
        Layout.fillWidth: true
        spacing: 8
        UiButton { objectName: "challengeAddRule"; text: "新建规则"; primary: true; onClicked: editor.addRule() }
        UiButton { objectName: "challengeDeleteRule"; text: "删除当前规则"; visible: !!editor.rule; quiet: true; onClicked: editor.removeRule() }
        UiButton { text: "上移"; visible: editor.rules.length > 1; enabled: editor.currentRule > 0; quiet: true; onClicked: editor.moveRule(-1) }
        UiButton { text: "下移"; visible: editor.rules.length > 1; enabled: editor.currentRule + 1 < editor.rules.length; quiet: true; onClicked: editor.moveRule(1) }
    }
    Hint { visible: editor.message.length > 0; text: editor.message; color: Theme.accent }
    Hint { visible: !editor.rule; text: "尚无自定义规则。新建规则初始为禁用。" }
    ColumnLayout {
        visible: !!editor.rule
        Layout.fillWidth: true
        spacing: 10
        UiChoice {
            objectName: "challengeRuleSelection"
            Layout.fillWidth: true
            Accessible.name: "选择挑战规则"
            model: editor.ruleChoices
            selectedValue: editor.currentRule
            onChosen: value => editor.selectRule(value)
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: 12
            Hint { Layout.fillWidth: false; text: "规则名称" }
            UiField {
                id: ruleName
                objectName: "challengeRuleName"
                Layout.fillWidth: true
                Accessible.name: "规则名称"
                maximumLength: 128
                onEditingFinished: { if (editor.rule && !editor.renameRule(text)) text = editor.rule.id }
                Binding { target: ruleName; property: "text"; value: editor.rule ? editor.rule.id : ""; when: !ruleName.activeFocus; restoreMode: Binding.RestoreNone }
            }
        }
        UiToggle {
            objectName: "challengeRuleEnabled"
            Layout.fillWidth: true
            text: "启用此规则"
            checkedValue: !!editor.rule && editor.rule.enabled
            onChanged: value => editor.setRule("enabled", value)
        }
        SettingNumber {
            objectName: "challengePriority"
            Layout.fillWidth: true
            label: "冲突优先级（数字越大越高）"
            minimum: -10000
            maximum: 10000
            integer: true
            value: editor.rule ? editor.rule.priority : 0
            onEdited: value => editor.setRule("priority", value)
        }
        Hint { text: "强度和波形从低优先级到高优先级应用，同级按规则列表顺序。同级的允许与禁止冲突时，禁止优先。" }

        SectionHeading { title: "触发与重置条件" }
        Flow {
            Layout.fillWidth: true
            spacing: 8
            UiButton { objectName: "challengeWhenTab"; text: "触发条件"; primary: editor.conditionKey === "when"; onClicked: editor.selectCondition("when") }
            UiButton { objectName: "challengeResetTab"; text: "重置条件"; primary: editor.conditionKey === "reset_when"; onClicked: editor.selectCondition("reset_when") }
        }
        Hint { visible: editor.conditionKey === "reset_when"; text: "重置条件成立时清除当前规则效果和累积层数。它优先于同一次触发。" }
        UiToggle {
            objectName: "challengeResetEnabled"
            visible: editor.conditionKey === "reset_when"
            Layout.fillWidth: true
            text: "设置重置条件"
            checkedValue: !!editor.rule && !!editor.rule.reset_when
            onChanged: value => editor.setRule("reset_when", value ? editor.newLeaf() : null)
        }
        ChallengeConditionEditor {
            objectName: "challengeConditionEditor"
            Layout.fillWidth: true
            visible: !!condition
            condition: editor.rule ? editor.rule[editor.conditionKey] : null
            events: editor.events
            contextKey: String(editor.currentRule) + "/" + editor.conditionKey
            onEdited: value => editor.setRule(editor.conditionKey, value)
        }

        SectionHeading { title: "效果时间与叠加" }
        UiChoice {
            objectName: "challengeEffectMode"
            Layout.fillWidth: true
            Accessible.name: "效果持续方式"
            model: [{label:"条件成立期间",value:"while"},{label:"临时 · 指定时长",value:"temporary"},{label:"锁存 · 直到重置或禁用",value:"latched"}]
            selectedValue: editor.rule ? editor.rule.effect.mode : ""
            onChosen: value => editor.setEffect("mode", value)
        }
        SettingNumber {
            objectName: "challengeEffectSeconds"
            visible: !!editor.rule && editor.rule.effect.mode === "temporary"
            Layout.fillWidth: true
            label: "每层持续时间"
            suffix: "秒"
            minimum: .001
            maximum: 86400
            value: editor.rule ? editor.rule.effect.seconds : 0
            onEdited: value => editor.setEffect("seconds", value)
        }
        UiChoice {
            objectName: "challengeEffectStack"
            Layout.fillWidth: true
            Accessible.name: "多次触发如何叠加"
            model: [{label:"替换已有的一层",value:"replace"},{label:"累积多层",value:"accumulate"}]
            selectedValue: editor.rule ? editor.rule.effect.stack : ""
            onChosen: value => editor.setEffect("stack", value)
        }
        SettingNumber {
            objectName: "challengeMaxStacks"
            visible: !!editor.rule && editor.rule.effect.stack === "accumulate"
            Layout.fillWidth: true
            label: "最多累积"
            suffix: "层"
            integer: true
            minimum: 1
            maximum: 100
            value: editor.rule ? editor.rule.effect.max_stacks : 1
            onEdited: value => editor.setEffect("max_stacks", value)
        }

        SectionHeading { title: "反馈动作" }
        Flow {
            Layout.fillWidth: true
            spacing: 8
            UiButton { objectName: "challengeAddAction"; text: "添加动作"; onClicked: editor.addAction() }
            UiButton { objectName: "challengeDeleteAction"; text: "删除动作"; quiet: true; enabled: !!editor.rule && editor.rule.actions.length > 1; onClicked: editor.removeAction() }
            UiButton { text: "上移"; quiet: true; visible: !!editor.rule && editor.rule.actions.length > 1; enabled: editor.currentAction > 0; onClicked: editor.moveAction(-1) }
            UiButton { text: "下移"; quiet: true; visible: !!editor.rule && editor.rule.actions.length > 1; enabled: !!editor.rule && editor.currentAction + 1 < editor.rule.actions.length; onClicked: editor.moveAction(1) }
        }
        UiChoice {
            objectName: "challengeActionSelection"
            Layout.fillWidth: true
            Accessible.name: "选择要编辑的动作"
            model: editor.rule ? editor.rule.actions.map(function(step, i) {
                var label = editor.actionTypes.find(function(kind) { return kind.value === step.type }).label
                return {label: (i + 1) + "  " + label, value: i}
            }) : []
            selectedValue: editor.currentAction
            onChosen: value => editor.actionIndex = value
        }
        UiChoice {
            objectName: "challengeActionType"
            Layout.fillWidth: true
            Accessible.name: "动作类型"
            model: editor.actionTypes
            selectedValue: editor.action ? editor.action.type : ""
            onChosen: value => editor.setActionType(value)
        }
        UiChoice {
            objectName: "challengeActionEvent"
            visible: !!editor.action && editor.action.type !== "set_rule"
            Layout.fillWidth: true
            Accessible.name: "反馈目标事件"
            model: editor.outputEvents
            selectedValue: editor.action ? editor.action.event : ""
            onChosen: value => editor.setAction("event", value)
        }
        SettingNumber {
            objectName: "challengeActionAmount"
            Layout.fillWidth: true
            visible: editor.strengthAction
            label: "每层强度变化"
            integer: true
            value: editor.action ? editor.action.amount : 0
            onEdited: value => editor.setAction("amount", value)
        }
        SettingNumber {
            objectName: "challengeActionMinimum"
            Layout.fillWidth: true
            visible: editor.strengthAction
            label: "动作强度下限"
            integer: true
            value: editor.action ? editor.action.minimum : 0
            onEdited: value => editor.setAction("minimum", value)
        }
        SettingNumber {
            objectName: "challengeActionMaximum"
            Layout.fillWidth: true
            visible: editor.strengthAction
            label: "动作强度上限"
            integer: true
            value: editor.action ? editor.action.maximum : 200
            onEdited: value => editor.setAction("maximum", value)
        }
        UiChoice {
            objectName: "challengeActionWaveform"
            visible: !!editor.action && editor.action.type === "waveform"
            Layout.fillWidth: true
            Accessible.name: "要切换的波形"
            model: editor.waveforms
            selectedValue: editor.action ? editor.action.waveform : ""
            onChosen: value => editor.setAction("waveform", value)
        }
        UiChoice {
            objectName: "challengeActionRule"
            visible: !!editor.action && editor.action.type === "set_rule"
            Layout.fillWidth: true
            Accessible.name: "受影响的规则"
            model: editor.rules.map(function(item) { return {label: item.id, value: item.id} })
            selectedValue: editor.action ? editor.action.rule_id : ""
            onChosen: value => editor.setAction("rule_id", value)
        }
        UiChoice {
            objectName: "challengeActionState"
            visible: !!editor.action && editor.action.type === "set_rule"
            Layout.fillWidth: true
            Accessible.name: "规则状态动作"
            model: [{label:"启用目标规则",value:"enable"},{label:"禁用并清除效果",value:"disable"},{label:"清除目标规则效果",value:"reset"}]
            selectedValue: editor.action ? editor.action.state : ""
            onChosen: value => editor.setAction("state", value)
        }
        Hint { text: "反馈仍受事件开关、全局和 APP 通道上限约束。死亡反馈需由现有识别确认。" }
    }
}
