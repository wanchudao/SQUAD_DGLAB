import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: editor
    required property var condition
    required property var events
    property string contextKey: ""
    property var path: []
    readonly property var selection: at(condition, path) ? path : []
    readonly property var node: at(condition, selection)
    readonly property var parentNode: selection.length ? at(condition, selection.slice(0, -1)) : null
    readonly property var nodes: flatten(condition, [])
    readonly property var types: [
        {label: "事件开始", value: "start"}, {label: "事件处于发生状态", value: "active"},
        {label: "时间窗口内的次数", value: "count"}, {label: "持续发生满指定时间", value: "duration"},
        {label: "持续未发生满指定时间", value: "absence"}, {label: "全部子条件成立", value: "all"},
        {label: "任一子条件成立", value: "any"}, {label: "单个条件取反", value: "not"}
    ]
    readonly property var comparisons: [
        {label: "至少 ≥", value: ">="}, {label: "多于 >", value: ">"}, {label: "等于 =", value: "=="},
        {label: "不等于 ≠", value: "!="}, {label: "至多 ≤", value: "<="}, {label: "少于 <", value: "<"}
    ]
    signal edited(var condition)
    onContextKeyChanged: path = []
    spacing: 8

    function clone(value) { return JSON.parse(JSON.stringify(value)) }
    function group(value) { return !!value && (value.type === "all" || value.type === "any") }
    function children(value) {
        if (!value) return []
        if (group(value)) return value.conditions
        return value.type === "not" ? [value.condition] : []
    }
    function at(root, indices) {
        var current = root
        for (var i = 0; current && i < indices.length; ++i) current = children(current)[indices[i]]
        return current || null
    }
    function label(options, value) {
        var entry = options.find(function(option) { return option.value === value })
        return entry ? entry.label : ""
    }
    function flatten(root, indices) {
        if (!root) return []
        var descriptor = label(types, root.type)
        if (root.event) descriptor = label(events, root.event) + " · " + descriptor
        var numbering = [1].concat(indices.map(function(i) { return i + 1 })).join(".")
        var result = [{label: numbering + "  " + descriptor, value: indices}]
        var descendants = children(root)
        for (var i = 0; i < descendants.length; ++i) {
            result = result.concat(flatten(descendants[i], indices.concat([i])))
        }
        return result
    }
    function defaultLeaf() { return {type: "start", event: "bleeding"} }
    function depth(value) {
        var nested = children(value)
        return nested.length ? 1 + Math.max.apply(null, nested.map(depth)) : 0
    }
    function replaceNode(value) {
        if (!selection.length) {
            edited(value)
            return
        }
        var next = clone(condition)
        var parent = at(next, selection.slice(0, -1))
        if (parent.type === "not") parent.condition = value
        else parent.conditions[selection[selection.length - 1]] = value
        edited(next)
    }
    function setField(key, value) {
        var next = clone(node)
        next[key] = value
        replaceNode(next)
    }
    function setType(type) {
        if (type === node.type) return
        var next = {type: type}
        if (group(next)) {
            next.conditions = group(node) || node.type === "not" ? clone(children(node)) : [clone(node)]
        } else if (type === "not") {
            next.condition = clone(node)
        } else {
            next.event = node.event || "bleeding"
            if (["count", "duration", "absence"].indexOf(type) >= 0) next.seconds = node.seconds || 10
            if (type === "count") {
                next.count = node.count === undefined ? 1 : node.count
                next.operator = node.operator || ">="
            }
        }
        if (selection.length + depth(next) <= 16) replaceNode(next)
    }
    function addChild() {
        if (!group(node) || selection.length >= 16) return
        var next = clone(node)
        var childPath = selection.concat([next.conditions.length])
        next.conditions.push(defaultLeaf())
        replaceNode(next)
        path = childPath
    }
    function removeChild() {
        if (!group(parentNode) || parentNode.conditions.length <= 1) return
        var next = clone(condition)
        var parentPath = selection.slice(0, -1)
        at(next, parentPath).conditions.splice(selection[selection.length - 1], 1)
        path = parentPath
        edited(next)
    }

    UiChoice {
        objectName: "challengeConditionPath"
        Layout.fillWidth: true
        Accessible.name: "选择要编辑的条件节点"
        model: editor.nodes
        selectedValue: editor.selection
        onChosen: value => editor.path = value
    }
    UiChoice {
        objectName: "challengeConditionType"
        Layout.fillWidth: true
        Accessible.name: "条件类型"
        model: editor.types.filter(function(entry) {
            if (!editor.node) return false
            var remaining = 16 - editor.selection.length
            if (entry.value === "not") return editor.node.type === "not" || editor.depth(editor.node) < remaining
            if (entry.value === "all" || entry.value === "any")
                return editor.group(editor.node) || editor.node.type === "not" || remaining > 0
            return true
        })
        selectedValue: editor.node ? editor.node.type : ""
        onChosen: value => editor.setType(value)
    }
    UiChoice {
        objectName: "challengeConditionEvent"
        visible: !!editor.node && !!editor.node.event
        Layout.fillWidth: true
        Accessible.name: "条件事件"
        model: editor.events
        selectedValue: editor.node ? editor.node.event : ""
        onChosen: value => editor.setField("event", value)
    }
    SettingNumber {
        objectName: "challengeConditionSeconds"
        visible: !!editor.node && editor.node.seconds !== undefined
        Layout.fillWidth: true
        label: editor.node && editor.node.type === "count" ? "回看时间窗口" : "所需持续时间"
        suffix: "秒"
        minimum: .001
        maximum: 86400
        value: editor.node ? editor.node.seconds : 0
        onEdited: value => editor.setField("seconds", value)
    }
    UiChoice {
        objectName: "challengeCountOperator"
        visible: !!editor.node && editor.node.type === "count"
        Layout.fillWidth: true
        Accessible.name: "比较事件次数"
        model: editor.comparisons
        selectedValue: editor.node ? editor.node.operator : ""
        onChosen: value => editor.setField("operator", value)
    }
    SettingNumber {
        objectName: "challengeCountValue"
        visible: !!editor.node && editor.node.type === "count"
        Layout.fillWidth: true
        label: "确认开始的次数"
        suffix: "次"
        integer: true
        maximum: 1000000
        value: editor.node ? editor.node.count : 0
        onEdited: value => editor.setField("count", value)
    }
    Flow {
        Layout.fillWidth: true
        spacing: 8
        UiButton { objectName: "challengeAddCondition"; text: "添加子条件"; visible: editor.group(editor.node); enabled: editor.selection.length < 16; onClicked: editor.addChild() }
        UiButton {
            objectName: "challengeRemoveCondition"
            text: "移除此子条件"
            visible: editor.group(editor.parentNode)
            enabled: visible && editor.parentNode.conditions.length > 1
            onClicked: editor.removeChild()
        }
    }
}
