import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs

// Offline waveform library and direct-manipulation editor. Every edit is made
// against the real 25 ms samples; the table is only a secondary, folded view.
Popup {
    id: manager
    objectName: "waveformManager"
    parent: Overlay.overlay
    // Stay inside a 616x600 logical desktop at 125% DPI and still leave the
    // 1180x800 case roomy. The card keeps a small gutter on every side.
    readonly property real viewportWidth: parent && parent.width > 0 ? parent.width : 1024
    readonly property real viewportHeight: parent && parent.height > 0 ? parent.height : 700
    readonly property bool narrow: width < 860
    width: Math.max(300, Math.min(1180, manager.viewportWidth - 24))
    height: Math.max(260, Math.min(860, manager.viewportHeight - 24))
    x: Math.max(0, Math.round((manager.viewportWidth - width) / 2))
    y: Math.max(0, Math.round((manager.viewportHeight - height) / 2))
    padding: 0
    modal: true
    dim: true
    focus: true
    closePolicy: Popup.CloseOnEscape

    readonly property var library: bridge.waveforms || []
    readonly property int maxFrames: bridge.waveformMaxFrames
    readonly property string importHint: bridge.waveformImportHint !== undefined
                                          && bridge.waveformImportHint !== null
                                          && String(bridge.waveformImportHint).length > 0
                                          ? String(bridge.waveformImportHint)
                                          : "支持 DG-LAB 波形文件"
    property string selectedId: ""
    property string originalName: ""
    property string nameDraft: ""
    property bool creatingNew: false
    property bool selectedCustom: false
    property bool readOnly: true
    property bool dirty: false
    property bool working: false
    property int dataRevision: 0
    property int frameCount: 0
    property var rowsCache: []
    property int editMode: 0          // 0 = strength, 1 = frequency
    property real zoom: 1
    property real pan: 0
    property int hoverSample: -1
    property int dragLastSample: -1
    property real dragLastValue: 0
    property bool exactOpen: false
    property bool guideOpen: true
    property string feedbackMessage: ""
    property bool feedbackError: false
    readonly property bool builtIn: !creatingNew && !selectedCustom && selectedId.length > 0
    readonly property int sampleCount: frameCount * 4
    readonly property int visibleSamples: Math.max(4, Math.min(Math.max(1, sampleCount), Math.round(Math.max(1, sampleCount) / Math.max(1, zoom))))
    readonly property int viewStart: Math.round(pan * Math.max(0, sampleCount - visibleSamples))
    readonly property bool canPan: sampleCount > visibleSamples
    readonly property string saveLabel: working ? "保存中…"
                                       : creatingNew ? "创建并保存"
                                       : readOnly ? "复制为自定义"
                                       : "保存"
    readonly property bool canSave: !working
                                    && frameCount > 0
                                    && nameDraft.trim().length > 0
                                    && (dirty || creatingNew || readOnly)

    function showMessage(text, error) {
        feedbackMessage = String(text || "")
        feedbackError = error === true
    }
    function openManager(preferredId) {
        showMessage("", false)
        // A compact window opens with the long guide folded so the graph and
        // the save action fit without hunting; the toggle still expands it.
        guideOpen = !narrow
        open()
        if (preferredId)
            selectById(String(preferredId))
        else if (selectedId.length > 0 && !creatingNew)
            selectById(selectedId)
        else if (library.length > 0)
            selectById(String(library[0].value))
        else
            newWaveform()
    }
    function selectById(id) {
        for (var index = 0; index < library.length; ++index) {
            if (library[index].value === id) {
                loadDetails(id, library[index].label)
                return
            }
        }
        // The bridge may already have the saved item while a new
        // waveformsChanged notification has not reached this popup yet.
        loadDetails(id, id)
    }
    function selectEntry(entry) { if (entry) loadDetails(String(entry.value), entry.label) }
    function blankRow() { return {frequency: [10, 10, 10, 10], amplitude: [0, 0, 0, 0]} }
    function blankRows(count) {
        var rows = []
        for (var index = 0; index < count; ++index) rows.push(blankRow())
        return rows
    }
    function bounded(value, minimum, maximum, fallback) {
        var number = Number(value)
        if (!isFinite(number)) return fallback
        return Math.max(minimum, Math.min(maximum, Math.round(number)))
    }
    function normalizedRow(row) {
        var frequency = row && row.frequency ? row.frequency : []
        var amplitude = row && row.amplitude ? row.amplitude : []
        return {
            frequency: [
                bounded(frequency[0], 10, 240, 10), bounded(frequency[1], 10, 240, 10),
                bounded(frequency[2], 10, 240, 10), bounded(frequency[3], 10, 240, 10)
            ],
            amplitude: [
                bounded(amplitude[0], 0, 100, 0), bounded(amplitude[1], 0, 100, 0),
                bounded(amplitude[2], 0, 100, 0), bounded(amplitude[3], 0, 100, 0)
            ]
        }
    }
    function loadDetails(id, fallbackLabel) {
        if (typeof bridge.waveformDetails !== "function") {
            showMessage("当前后端尚未提供波形详情接口。", true)
            return false
        }
        var detail
        try { detail = bridge.waveformDetails(String(id)) }
        catch (error) { showMessage("读取波形失败：" + String(error), true); return false }
        if (!detail || detail.error) {
            showMessage("读取波形失败：" + String(detail && detail.error ? detail.error : "后端未返回详情"), true)
            return false
        }
        var rows = detail.rows
        if (!rows || rows.length < 1) { showMessage("该波形没有可编辑帧。", true); return false }
        selectedId = String(detail.id !== undefined ? detail.id : id)
        originalName = String(detail.name !== undefined ? detail.name : fallbackLabel || selectedId)
        nameDraft = originalName
        selectedCustom = detail.custom === true
        creatingNew = false
        readOnly = !selectedCustom
        replaceFrames(rows)
        dirty = false
        pan = 0
        zoom = 1
        showMessage(readOnly ? "内置波形只读；点“复制为自定义”后可拖动编辑。" : "已加载自定义波形。", false)
        return true
    }
    function newWaveform() {
        selectedId = ""
        originalName = ""
        nameDraft = ""
        selectedCustom = true
        creatingNew = true
        readOnly = false
        dirty = true
        replaceFrames(blankRows(12))
        showMessage("新波形草稿 · 默认 12 帧（1.2 秒），强度为 0。", false)
        nameField.forceActiveFocus()
    }
    function replaceFrames(rows) {
        rowsCache = []
        framesModel.clear()
        var frames = []
        for (var index = 0; index < rows.length; ++index) {
            var row = normalizedRow(rows[index])
            rowsCache.push(row)
            frames.push({
                f0: row.frequency[0], f1: row.frequency[1], f2: row.frequency[2], f3: row.frequency[3],
                a0: row.amplitude[0], a1: row.amplitude[1], a2: row.amplitude[2], a3: row.amplitude[3]
            })
        }
        if (frames.length > 0) framesModel.append(frames)
        frameCount = rowsCache.length
        dirty = true
        touch()
        if (frameList) frameList.positionViewAtBeginning()
    }
    function collectRows() {
        var rows = []
        for (var index = 0; index < rowsCache.length; ++index) {
            rows.push({frequency: rowsCache[index].frequency.slice(), amplitude: rowsCache[index].amplitude.slice()})
        }
        return rows
    }
    function touch() {
        dataRevision += 1
        graphCanvas.requestPaint()
    }
    function frameRole(frame, edit, slot) {
        return (edit === 0 ? "a" : "f") + slot
    }
    function setSampleValue(sample, value) {
        if (readOnly || working) return
        if (sample < 0 || sample >= sampleCount) return
        var frame = Math.floor(sample / 4)
        var slot = sample % 4
        if (!rowsCache[frame]) return
        if (editMode === 0) {
            value = Math.max(0, Math.min(100, Math.round(value)))
            if (rowsCache[frame].amplitude[slot] === value) return
            rowsCache[frame].amplitude[slot] = value
        } else {
            value = Math.max(10, Math.min(240, Math.round(value)))
            if (rowsCache[frame].frequency[slot] === value) return
            rowsCache[frame].frequency[slot] = value
        }
        if (exactOpen)
            framesModel.setProperty(frame, frameRole(frame, editMode, slot), value)
        dirty = true
        showMessage("", false)
        touch()
    }
    function setCell(index, role, value) {
        if (readOnly || working || index < 0 || index >= rowsCache.length) return
        var slot = Number(String(role).slice(1))
        var isAmplitude = String(role).charAt(0) === "a"
        var number = Math.max(isAmplitude ? 0 : 10, Math.min(isAmplitude ? 100 : 240, Math.round(Number(value))))
        if (isAmplitude) rowsCache[index].amplitude[slot] = number
        else rowsCache[index].frequency[slot] = number
        framesModel.setProperty(index, role, number)
        dirty = true
        showMessage("", false)
        touch()
    }
    function appendFrame() {
        if (readOnly || working) return
        if (frameCount >= maxFrames) { showMessage("最多 " + maxFrames + " 帧。", true); return }
        rowsCache.push(blankRow())
        framesModel.append({f0: 10, f1: 10, f2: 10, f3: 10, a0: 0, a1: 0, a2: 0, a3: 0})
        frameCount = rowsCache.length
        dirty = true
        showMessage("", false)
        touch()
        if (exactOpen) frameList.positionViewAtEnd()
    }
    function duplicateFrame(index) {
        if (readOnly || working || index < 0 || index >= frameCount) return
        if (frameCount >= maxFrames) { showMessage("最多 " + maxFrames + " 帧。", true); return }
        var row = rowsCache[index]
        var copy = {frequency: row.frequency.slice(), amplitude: row.amplitude.slice()}
        rowsCache.splice(index + 1, 0, copy)
        framesModel.insert(index + 1, {f0: copy.frequency[0], f1: copy.frequency[1], f2: copy.frequency[2], f3: copy.frequency[3], a0: copy.amplitude[0], a1: copy.amplitude[1], a2: copy.amplitude[2], a3: copy.amplitude[3]})
        frameCount = rowsCache.length
        dirty = true
        showMessage("", false)
        touch()
        if (exactOpen) frameList.positionViewAtIndex(index + 1, ListView.Contain)
    }
    function removeFrame(index) {
        if (readOnly || working || frameCount <= 1) return
        rowsCache.splice(index, 1)
        framesModel.remove(index)
        frameCount = rowsCache.length
        dirty = true
        showMessage("", false)
        touch()
    }
    function rebuildTable() {
        framesModel.clear()
        var frames = []
        for (var index = 0; index < rowsCache.length; ++index) {
            var row = rowsCache[index]
            frames.push({f0: row.frequency[0], f1: row.frequency[1], f2: row.frequency[2], f3: row.frequency[3], a0: row.amplitude[0], a1: row.amplitude[1], a2: row.amplitude[2], a3: row.amplitude[3]})
        }
        if (frames.length > 0) framesModel.append(frames)
    }
    function toggleExact() {
        exactOpen = !exactOpen
        if (exactOpen) rebuildTable()
    }
    function importFromUrl(url) {
        if (typeof bridge.importWaveform !== "function") { showMessage("当前后端尚未提供波形导入接口。", true); return }
        working = true
        var result
        try { result = bridge.importWaveform(url) }
        catch (error) { working = false; showMessage("导入失败：" + String(error), true); return }
        working = false
        if (!result || result.ok !== true) {
            showMessage("导入失败：" + String(result && result.error ? result.error : "后端未返回原因"), true)
            return
        }
        var importedId = String(result.id || "")
        if (importedId.length === 0) { showMessage("导入失败：后端没有返回波形 ID。", true); return }
        var importedCount = Number(result.count)
        if (!(importedCount > 0)) importedCount = 1
        if (loadDetails(importedId, "导入的波形")) showMessage("已导入 " + importedCount + " 个波形。", false)
    }
    function saveCurrent() {
        if (!canSave) return
        if (typeof bridge.saveWaveform !== "function") { showMessage("当前后端尚未提供波形保存接口。", true); return }
        var rows = collectRows()
        if (rows.length < 1) { showMessage("至少保留一帧。", true); return }
        var name = nameDraft.trim()
        if (name.length === 0) { showMessage("请填写波形名称。", true); return }
        if (readOnly && name === originalName) name += " 副本"
        var saveId = readOnly || creatingNew ? "" : selectedId
        working = true
        var result
        try { result = bridge.saveWaveform(saveId, name, rows) }
        catch (error) { working = false; showMessage("保存失败：" + String(error), true); return }
        working = false
        if (!result || result.ok !== true) {
            showMessage("保存失败：" + String(result && result.error ? result.error : "后端未返回原因"), true)
            return
        }
        var savedId = String(result.id || "")
        if (savedId.length === 0) { showMessage("保存失败：后端没有返回波形 ID。", true); return }
        selectedId = savedId
        nameDraft = name
        creatingNew = false
        selectedCustom = true
        readOnly = false
        dirty = false
        if (loadDetails(savedId, name)) showMessage("已保存。可在反馈页或设置中分配给事件。", false)
    }
    function sampleAtX(x) {
        if (sampleCount < 1) return -1
        var plotLeft = 52
        var plotWidth = Math.max(1, graphCanvas.width - plotLeft - 20)
        var relative = (x - plotLeft) / plotWidth
        return Math.max(0, Math.min(sampleCount - 1, Math.floor(viewStart + relative * visibleSamples)))
    }
    function sampleX(sample) {
        var plotLeft = 52
        var plotWidth = Math.max(1, graphCanvas.width - plotLeft - 20)
        return plotLeft + (sample - viewStart + .5) / visibleSamples * plotWidth
    }
    function valueAtY(y) {
        var top = 28
        var plotHeight = Math.max(1, graphCanvas.height - top - 34)
        var normalized = 1 - Math.max(0, Math.min(1, (y - top) / plotHeight))
        return editMode === 0 ? normalized * 100 : 10 + normalized * 230
    }
    function valueY(value) {
        var top = 28
        var plotHeight = Math.max(1, graphCanvas.height - top - 34)
        if (editMode === 0) return top + (1 - Math.max(0, Math.min(100, value)) / 100) * plotHeight
        return top + (1 - (Math.max(10, Math.min(240, value)) - 10) / 230) * plotHeight
    }
    function timeLabel(sample) {
        var seconds = sample * .025
        return seconds.toFixed(3) + " s"
    }
    function beginDrag(x, y) {
        if (readOnly || working) return
        dragLastSample = sampleAtX(x)
        dragLastValue = valueAtY(y)
        setSampleValue(dragLastSample, dragLastValue)
        hoverSample = dragLastSample
    }
    function paintDrag(x, y) {
        if (readOnly || working || dragLastSample < 0) return
        var sample = sampleAtX(x)
        var value = valueAtY(y)
        if (sample === dragLastSample) {
            setSampleValue(sample, value)
        } else {
            var distance = Math.abs(sample - dragLastSample)
            var direction = sample > dragLastSample ? 1 : -1
            for (var step = 1; step <= distance; ++step) {
                var fraction = step / distance
                setSampleValue(dragLastSample + direction * step, dragLastValue + (value - dragLastValue) * fraction)
            }
        }
        dragLastSample = sample
        dragLastValue = value
        hoverSample = sample
    }
    function endDrag() { dragLastSample = -1; touch() }
    function modeButton(index) { return modeRepeater.itemAt(index) }

    ListModel { id: framesModel }

    background: Rectangle { color: Theme.surface; radius: 18; border.width: 1; border.color: Theme.edge }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0
        Item {
            Layout.fillWidth: true
            implicitHeight: manager.narrow ? 52 : 64
            RowLayout {
                anchors { left: parent.left; right: parent.right; top: parent.top; bottom: parent.bottom
                          leftMargin: manager.narrow ? 14 : 22; rightMargin: manager.narrow ? 10 : 16 }
                spacing: manager.narrow ? 8 : 10
                Image { source: "assets/wave.svg"; sourceSize.width: 20; sourceSize.height: 20; Layout.preferredWidth: 20; Layout.preferredHeight: 20 }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 1
                    Text { Layout.fillWidth: true; text: "波形库与编辑器"; color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.fontSection; font.weight: Font.DemiBold; elide: Text.ElideRight }
                    Text { visible: !manager.narrow; Layout.fillWidth: true; text: "逐 25 ms 真实样本 · 直接在图内拖动，最多 " + manager.maxFrames + " 帧"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; elide: Text.ElideRight }
                }
                Rectangle {
                    visible: manager.readOnly
                    implicitWidth: readOnlyText.implicitWidth + 20; implicitHeight: 26; radius: 13
                    color: Theme.alpha(Theme.accent, .12); border.color: Theme.alpha(Theme.accent, .45)
                    Text { id: readOnlyText; anchors.centerIn: parent; text: "内置 · 只读"; color: Theme.accent; font.family: Theme.font; font.pixelSize: Theme.fontMicro }
                }
                UiButton { objectName: "closeWaveformManager"; text: "×"; quiet: true; buttonHeight: 32; hint: "关闭波形库"; onClicked: manager.close() }
            }
            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.edge }
        }
        Flickable {
            id: bodyFlick
            objectName: "waveformBodyScroll"
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 120
            clip: true
            contentWidth: width
            contentHeight: bodyRow.y + bodyRow.height
            boundsBehavior: Flickable.StopAtBounds
            flickableDirection: Flickable.VerticalFlick
            // Leave mouse dragging to the graph while retaining wheel scrolling.
            acceptedButtons: Qt.NoButton
            ScrollBar.vertical: ScrollBar {
                policy: bodyFlick.contentHeight > bodyFlick.height ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff
            }
            RowLayout {
                id: bodyRow
                x: manager.narrow ? 12 : 18
                y: manager.narrow ? 10 : 14
                width: bodyFlick.width - x * 2
                height: Math.max(bodyFlick.height - y, implicitHeight)
                spacing: 16

                ColumnLayout {
                    visible: !manager.narrow
                    Layout.preferredWidth: manager.width < 1000 ? 208 : 232
                    Layout.minimumWidth: 186
                    Layout.fillHeight: true
                    spacing: 9
                    RowLayout {
                        Layout.fillWidth: true
                        Text { text: "波形库"; color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.fontBody; font.weight: Font.DemiBold; Layout.fillWidth: true }
                        Text { text: manager.library.length + " 项"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        UiButton { objectName: "waveformNewButton"; Layout.fillWidth: true; text: "新建"; buttonHeight: 34; font.pixelSize: Theme.fontSmall; enabled: !manager.working; onClicked: manager.newWaveform() }
                        UiButton { objectName: "waveformImportButton"; Layout.fillWidth: true; text: "导入"; buttonHeight: 34; font.pixelSize: Theme.fontSmall; enabled: !manager.working; hint: manager.importHint; onClicked: waveformImportDialog.open() }
                    }
                    Rectangle {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        Layout.minimumHeight: 140
                        radius: 10
                        color: "#0f1214"
                        border.width: 1
                        border.color: Theme.edge
                        clip: true
                        ListView {
                            id: waveformList
                            objectName: "waveformLibraryList"
                            anchors.fill: parent
                            anchors.margins: 5
                            clip: true
                            spacing: 4
                            model: manager.library
                            ScrollBar.vertical: ScrollBar {}
                            delegate: Button {
                                id: libraryEntry
                                required property var modelData
                                objectName: "waveformEntry_" + String(modelData.value)
                                width: waveformList.width
                                height: 54
                                padding: 0
                                hoverEnabled: true
                                readonly property bool selected: manager.selectedId === String(modelData.value) && !manager.creatingNew
                                readonly property bool custom: modelData.custom === true
                                onClicked: manager.selectEntry(modelData)
                                contentItem: ColumnLayout {
                                    anchors { left: parent.left; right: parent.right; top: parent.top; bottom: parent.bottom; leftMargin: 11; rightMargin: 8 }
                                    spacing: 2
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 6
                                        Rectangle { visible: libraryEntry.selected; width: 4; height: 4; radius: 2; color: Theme.accent }
                                        Text { Layout.fillWidth: true; text: modelData.label || "未命名"; color: libraryEntry.selected ? Theme.text : Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontSmall; font.weight: libraryEntry.selected ? Font.DemiBold : Font.Normal; elide: Text.ElideRight }
                                    }
                                    Text { Layout.fillWidth: true; text: libraryEntry.custom ? "自定义 · 可拖动编辑" : "内置 · 只读，可复制"; color: libraryEntry.custom ? Theme.accent : Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; elide: Text.ElideRight }
                                }
                                background: Rectangle {
                                    radius: 8
                                    color: libraryEntry.selected ? Theme.alpha(Theme.accent, .12) : libraryEntry.hovered ? Theme.panel : "transparent"
                                    border.width: 1
                                    border.color: libraryEntry.selected ? Theme.alpha(Theme.accent, .55) : libraryEntry.hovered ? Theme.edge : "transparent"
                                }
                            }
                        }
                        Text { anchors.centerIn: parent; visible: manager.library.length === 0; width: parent.width - 28; text: "尚无波形。\n可以新建或导入。"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontSmall; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        UiButton { objectName: "waveformGuideToggle"; text: manager.guideOpen ? "收起怎么编辑" : "怎么编辑"; quiet: true; buttonHeight: 30; font.pixelSize: Theme.fontSmall; onClicked: manager.guideOpen = !manager.guideOpen }
                        Item { Layout.fillWidth: true }
                    }
                    ColumnLayout {
                        visible: manager.guideOpen
                        Layout.fillWidth: true
                        spacing: 4
                        GuideLines { Layout.fillWidth: true }
                    }
                    Text { Layout.fillWidth: true; text: manager.importHint; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; wrapMode: Text.Wrap; lineHeight: 1.35 }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    spacing: manager.narrow ? 6 : 8
                    // On a folded window the sidebar has no room. The same
                    // library/new/import/guide actions stay one tap away in a
                    // compact strip above the graph.
                    ColumnLayout {
                        objectName: "waveformCompactBar"
                        visible: manager.narrow
                        Layout.fillWidth: true
                        spacing: 6
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 6
                            Text { text: "波形库"; color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontMicro }
                            UiChoice {
                                objectName: "waveformCompactLibraryChoice"
                                Layout.fillWidth: true
                                Layout.minimumWidth: 110
                                Layout.preferredWidth: 260
                                model: manager.library
                                selectedValue: manager.selectedId
                                onChosen: function(value) { manager.selectById(String(value)) }
                            }
                            UiButton { objectName: "waveformCompactNewButton"; text: "新建"; buttonHeight: 32; font.pixelSize: Theme.fontSmall; enabled: !manager.working; onClicked: manager.newWaveform() }
                            UiButton { objectName: "waveformCompactImportButton"; text: "导入"; buttonHeight: 32; font.pixelSize: Theme.fontSmall; enabled: !manager.working; hint: manager.importHint; onClicked: waveformImportDialog.open() }
                            UiButton { objectName: "waveformGuideToggleCompact"; text: manager.guideOpen ? "收起指南" : "指南"; quiet: true; buttonHeight: 30; font.pixelSize: Theme.fontSmall; onClicked: manager.guideOpen = !manager.guideOpen }
                        }
                        GuideLines { Layout.fillWidth: true; visible: manager.guideOpen }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        Text { visible: manager.builtIn; text: "内置波形 · 只读"; color: Theme.accent; font.family: Theme.font; font.pixelSize: Theme.fontSmall }
                        Text { visible: !manager.builtIn; text: manager.creatingNew ? "新波形" : "自定义波形"; color: manager.creatingNew ? Theme.accent : Theme.good; font.family: Theme.font; font.pixelSize: Theme.fontSmall }
                        Item { Layout.fillWidth: true }
                        Text { visible: !manager.narrow; text: manager.dirty ? "有未保存更改" : "已载入"; color: manager.dirty ? Theme.accent : Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontSmall }
                        // The footer save button carries the same "copy as
                        // custom" action; dropping it here saves a row on narrow.
                        UiButton { visible: manager.readOnly && !manager.narrow; text: "复制为自定义"; quiet: true; buttonHeight: 32; font.pixelSize: Theme.fontSmall; enabled: manager.canSave; onClicked: manager.saveCurrent() }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        Text { text: "名称"; color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontBody }
                        UiField {
                            id: nameField
                            objectName: "waveformNameField"
                            Layout.fillWidth: true
                            text: manager.nameDraft
                            placeholderText: "输入波形名称"
                            enabled: !manager.working
                            onTextEdited: { manager.nameDraft = text; if (!manager.creatingNew) manager.dirty = true }
                        }
                        Text { text: manager.readOnly ? "另存名称" : "库项名称"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 6
                        Repeater {
                            id: modeRepeater
                            objectName: "waveformModeRepeater"
                            model: [{label:"强度",value:0},{label:"频率",value:1}]
                            delegate: Button {
                                id: modeButton
                                required property var modelData
                                objectName: "waveformMode_" + modelData.value
                                readonly property bool selected: manager.editMode === modelData.value
                                implicitWidth: 82; implicitHeight: 32; padding: 0
                                enabled: !manager.readOnly
                                onClicked: { manager.editMode = modelData.value; manager.touch() }
                                contentItem: Text { text: modeButton.modelData.label; color: modeButton.selected ? "#14100a" : Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontSmall; font.weight: modeButton.selected ? Font.DemiBold : Font.Normal; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                                background: Rectangle { radius: 8; color: modeButton.selected ? Theme.accent : Theme.panel; border.color: modeButton.selected ? Theme.accent : Theme.edge }
                            }
                        }
                        Text { text: manager.editMode === 0 ? "纵向拖动改变相对强度 0–100" : "纵向拖动改变频率编码 10–240"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.fillWidth: true; elide: Text.ElideRight }
                        Text { text: manager.hoverSample >= 0 ? ("样本 " + manager.hoverSample + " · " + manager.timeLabel(manager.hoverSample)) : "悬停查看样本"; color: manager.hoverSample >= 0 ? Theme.text : Theme.faint; font.family: Theme.mono; font.pixelSize: Theme.fontMicro }
                    }
                    Rectangle {
                        id: graphCard
                        objectName: "waveformGraphCard"
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        Layout.minimumHeight: 180
                        Layout.preferredHeight: 180
                        radius: 11
                        color: "#0d1012"
                        border.color: manager.readOnly ? Theme.edge : Theme.alpha(Theme.accent, .45)
                        border.width: 1
                        clip: true
                        Canvas {
                            id: graphCanvas
                            objectName: "waveformGraph"
                            anchors.fill: parent
                            anchors.margins: 1
                            onWidthChanged: requestPaint()
                            onHeightChanged: requestPaint()
                            onVisibleChanged: requestPaint()
                            Component.onCompleted: requestPaint()
                            onPaint: {
                                var context = getContext("2d")
                                context.clearRect(0, 0, width, height)
                                context.fillStyle = "#0d1012"
                                context.fillRect(0, 0, width, height)
                                var left = 52, right = 20, top = 28, bottom = 34
                                var plotWidth = Math.max(1, width - left - right)
                                var plotHeight = Math.max(1, height - top - bottom)
                                var total = manager.sampleCount
                                var visibleCount = manager.visibleSamples
                                var start = manager.viewStart
                                if (total < 1) {
                                    context.fillStyle = "#90979c"
                                    context.font = "13px 'Microsoft YaHei UI'"
                                    context.textAlign = "center"
                                    context.fillText("新建或导入波形后在这里拖动编辑", width / 2, height / 2)
                                    return
                                }
                                var colors = {accent: "#f0a04b", good: "#8dbb9f", blue: "#86a8c4", grid: "#2b3136", label: "#90979c"}
                                context.font = "12px 'Microsoft YaHei UI'"
                                context.textBaseline = "middle"
                                // Horizontal grid and primary axis labels.
                                for (var step = 0; step <= 4; ++step) {
                                    var fraction = step / 4
                                    var y = top + fraction * plotHeight
                                    context.strokeStyle = colors.grid
                                    context.lineWidth = 1
                                    context.beginPath(); context.moveTo(left, y); context.lineTo(left + plotWidth, y); context.stroke()
                                    context.fillStyle = colors.label
                                    context.textAlign = "right"
                                    var labelValue = manager.editMode === 0 ? Math.round(100 * (1 - fraction)) : Math.round(240 - 230 * fraction)
                                    context.fillText(String(labelValue), left - 10, y)
                                }
                                context.textAlign = "left"
                                context.fillStyle = colors.label
                                context.fillText(manager.editMode === 0 ? "相对强度 0–100" : "频率编码 10–240", left, 13)
                                context.textAlign = "right"
                                context.fillText("时间 · 25 ms/样本 · 窗口 " + (start * .025).toFixed(2) + "–" + ((start + visibleCount) * .025).toFixed(2) + " s", left + plotWidth, 13)

                                // Time grid: choose a readable interval for this window.
                                var duration = visibleCount * .025
                                var candidates = [.1, .25, .5, 1, 2, 5, 10, 20, 30, 60]
                                var tick = candidates[candidates.length - 1]
                                for (var c = 0; c < candidates.length; ++c) { if (candidates[c] >= duration / 6) { tick = candidates[c]; break } }
                                var firstTime = Math.ceil(start * .025 / tick) * tick
                                var endTime = (start + visibleCount) * .025
                                context.textAlign = "center"
                                for (var time = firstTime; time <= endTime + 1e-9; time += tick) {
                                    var tickSample = time / .025
                                    var tickX = left + (tickSample - start) / visibleCount * plotWidth
                                    context.strokeStyle = "rgba(43,49,54,.8)"
                                    context.beginPath(); context.moveTo(tickX, top); context.lineTo(tickX, top + plotHeight); context.stroke()
                                    context.fillStyle = colors.label
                                    context.fillText(time.toFixed(tick < 1 ? 2 : 0) + "s", tickX, top + plotHeight + 16)
                                }

                                // Per-sample editing is the source of truth. Drawing
                                // aggregates only when samples are denser than pixels.
                                var displayed = Math.min(visibleCount, total - start)
                                var dense = displayed > plotWidth * 1.5
                                function ampY(value) { return top + (1 - Math.max(0, Math.min(100, value)) / 100) * plotHeight }
                                function freqY(value) { return top + (1 - (Math.max(10, Math.min(240, value)) - 10) / 230) * plotHeight }
                                function drawPrimary(asFrequency) {
                                    var values = []
                                    var yValues = []
                                    for (var x = 0; x < plotWidth; ++x) {
                                        var from = Math.floor(start + x / plotWidth * visibleCount)
                                        var to = Math.floor(start + (x + 1) / plotWidth * visibleCount)
                                        to = Math.max(from + 1, to)
                                        var maximum = 0
                                        var sum = 0, n = 0
                                        for (var sample = from; sample < to && sample < total; ++sample) {
                                            var value = asFrequency ? manager.rowsCache[Math.floor(sample / 4)].frequency[sample % 4] : manager.rowsCache[Math.floor(sample / 4)].amplitude[sample % 4]
                                            maximum = Math.max(maximum, value); sum += value; n += 1
                                        }
                                        if (n === 0) continue
                                        values.push(asFrequency ? sum / n : maximum)
                                        yValues.push(asFrequency ? freqY(sum / n) : ampY(maximum))
                                    }
                                    if (asFrequency) {
                                        context.beginPath()
                                        for (var i = 0; i < yValues.length; ++i) {
                                            var px = left + (i + .5) / Math.max(1, yValues.length) * plotWidth
                                            if (i === 0) context.moveTo(px, yValues[i]); else context.lineTo(px, yValues[i])
                                        }
                                        context.strokeStyle = colors.blue
                                        context.lineWidth = 2
                                        context.stroke()
                                    } else {
                                        context.beginPath()
                                        context.moveTo(left, top + plotHeight)
                                        for (var j = 0; j < yValues.length; ++j) {
                                            var ax = left + (j + .5) / Math.max(1, yValues.length) * plotWidth
                                            context.lineTo(ax, yValues[j])
                                        }
                                        context.lineTo(left + plotWidth, top + plotHeight)
                                        context.closePath()
                                        var gradient = context.createLinearGradient(0, top, 0, top + plotHeight)
                                        gradient.addColorStop(0, "rgba(240,160,75,.35)")
                                        gradient.addColorStop(1, "rgba(240,160,75,.03)")
                                        context.fillStyle = gradient
                                        context.fill()
                                        context.strokeStyle = colors.accent
                                        context.lineWidth = 2
                                        context.stroke()
                                    }
                                }
                                if (manager.editMode === 0) {
                                    drawPrimary(false)
                                    // Secondary frequency trace for context.
                                    context.globalAlpha = .55
                                    context.beginPath()
                                    for (var s2 = 0; s2 < plotWidth; s2 += 2) {
                                        var smp = start + Math.floor(s2 / plotWidth * visibleCount)
                                        if (smp >= total) break
                                        var fy = freqY(manager.rowsCache[Math.floor(smp / 4)].frequency[smp % 4])
                                        var fx = left + s2
                                        if (s2 === 0) context.moveTo(fx, fy); else context.lineTo(fx, fy)
                                    }
                                    context.strokeStyle = "#86a8c4"; context.lineWidth = 1; context.stroke()
                                    context.globalAlpha = 1
                                } else {
                                    drawPrimary(true)
                                    context.globalAlpha = .35
                                    context.beginPath()
                                    context.moveTo(left, top + plotHeight)
                                    for (var s3 = 0; s3 < plotWidth; s3 += 2) {
                                        var smp3 = start + Math.floor(s3 / plotWidth * visibleCount)
                                        if (smp3 >= total) break
                                        context.lineTo(left + s3, ampY(manager.rowsCache[Math.floor(smp3 / 4)].amplitude[smp3 % 4]))
                                    }
                                    context.lineTo(left + plotWidth, top + plotHeight)
                                    context.closePath(); context.fillStyle = "rgba(240,160,75,.12)"; context.fill()
                                    context.globalAlpha = 1
                                }

                                // Dots at high zoom make individual 25 ms samples visible.
                                if (visibleCount <= 120) {
                                    for (var marker = start; marker < Math.min(total, start + visibleCount); ++marker) {
                                        var row = manager.rowsCache[Math.floor(marker / 4)]
                                        if (!row) continue
                                        var markerValue = manager.editMode === 0 ? row.amplitude[marker % 4] : row.frequency[marker % 4]
                                        var markerX = manager.sampleX(marker)
                                        var markerY = manager.editMode === 0 ? ampY(markerValue) : freqY(markerValue)
                                        context.beginPath(); context.arc(markerX, markerY, 2.4, 0, Math.PI * 2)
                                        context.fillStyle = manager.editMode === 0 ? colors.accent : colors.blue
                                        context.fill()
                                    }
                                }

                                // Hover/drag crosshair with the exact sample value.
                                if (manager.hoverSample >= start && manager.hoverSample < start + visibleCount) {
                                    var sampleRow = manager.rowsCache[Math.floor(manager.hoverSample / 4)]
                                    if (sampleRow) {
                                        var hv = manager.editMode === 0 ? sampleRow.amplitude[manager.hoverSample % 4] : sampleRow.frequency[manager.hoverSample % 4]
                                        var hx = manager.sampleX(manager.hoverSample)
                                        var hy = manager.editMode === 0 ? ampY(hv) : freqY(hv)
                                        context.strokeStyle = "rgba(244,245,245,.32)"; context.lineWidth = 1
                                        context.beginPath(); context.moveTo(hx, top); context.lineTo(hx, top + plotHeight); context.stroke()
                                        context.beginPath(); context.arc(hx, hy, 5, 0, Math.PI * 2); context.strokeStyle = "#ffffff"; context.stroke()
                                        var label = (manager.editMode === 0 ? "强度 " : "频率 ") + String(hv) + "  ·  " + manager.timeLabel(manager.hoverSample)
                                        context.font = "12px 'Microsoft YaHei UI'"
                                        var labelWidth = context.measureText(label).width + 16
                                        context.fillStyle = "rgba(10,12,13,.92)"
                                        context.fillRect(Math.min(width - labelWidth - 8, Math.max(8, hx + 10)), Math.max(8, hy - 30), labelWidth, 23)
                                        context.fillStyle = "#f4f5f5"; context.textAlign = "left"; context.textBaseline = "middle"
                                        context.fillText(label, Math.min(width - labelWidth - 0, Math.max(16, hx + 18)), Math.max(19, hy - 18))
                                    }
                                }
                            }
                        }
                        MouseArea {
                            id: graphMouse
                            objectName: "waveformGraphMouse"
                            anchors.fill: parent
                            anchors.margins: 1
                            hoverEnabled: true
                            preventStealing: true
                            enabled: !manager.readOnly && !manager.working
                            cursorShape: enabled ? Qt.CrossCursor : Qt.ArrowCursor
                            onPressed: function(mouse) { manager.beginDrag(mouse.x, mouse.y) }
                            onPositionChanged: function(mouse) {
                                manager.hoverSample = manager.sampleAtX(mouse.x)
                                if (pressed) manager.paintDrag(mouse.x, mouse.y)
                                else manager.touch()
                            }
                            onReleased: manager.endDrag()
                            onCanceled: manager.endDrag()
                            onExited: { manager.hoverSample = -1; if (!pressed) manager.touch() }
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 12
                        Text { text: "缩放"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro }
                        Slider {
                            id: zoomSlider
                            objectName: "waveformZoom"
                            Layout.preferredWidth: 180
                            from: 1; to: 40; stepSize: .5; value: manager.zoom
                            onMoved: { manager.zoom = value; manager.pan = Math.min(manager.pan, 1); manager.touch() }
                        }
                        Text { text: "×" + manager.zoom.toFixed(1); color: Theme.muted; font.family: Theme.mono; font.pixelSize: Theme.fontMicro; Layout.preferredWidth: 58 }
                        Text { text: manager.visibleSamples + " / " + manager.sampleCount + " 样本"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.fillWidth: true }
                        Text { text: (manager.frameCount * 100) + " ms · " + manager.frameCount + " 帧"; color: Theme.muted; font.family: Theme.mono; font.pixelSize: Theme.fontMicro }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        Text { text: "定位"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro }
                        Slider {
                            id: panSlider
                            objectName: "waveformPan"
                            Layout.fillWidth: true
                            from: 0; to: 1; stepSize: .001; value: manager.pan
                            enabled: manager.canPan
                            onMoved: { manager.pan = value; manager.hoverSample = -1; manager.touch() }
                        }
                        Text { text: manager.canPan ? (manager.viewStart * .025).toFixed(2) + "–" + ((manager.viewStart + manager.visibleSamples) * .025).toFixed(2) + " s" : "已显示全部"; color: Theme.faint; font.family: Theme.mono; font.pixelSize: Theme.fontMicro; Layout.preferredWidth: 150; horizontalAlignment: Text.AlignRight }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        Text { text: "强度 0–100 · 频率 10–240 · 每帧 100 ms（4 × 25 ms）"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.fillWidth: true; elide: Text.ElideRight }
                        UiButton { objectName: "waveformExactToggle"; text: manager.exactOpen ? "收起精确样本表" : "展开精确样本表"; quiet: true; buttonHeight: 30; font.pixelSize: Theme.fontSmall; onClicked: manager.toggleExact() }
                    }
                    Rectangle {
                        visible: manager.exactOpen
                        Layout.fillWidth: true
                        Layout.preferredHeight: manager.exactOpen ? 174 : 0
                        radius: 9
                        color: "#0f1214"
                        border.color: Theme.edge
                        border.width: 1
                        clip: true
                        ColumnLayout {
                            anchors.fill: parent
                            anchors.margins: 5
                            spacing: 3
                            RowLayout {
                                Layout.fillWidth: true
                                Layout.leftMargin: 4
                                Layout.rightMargin: 4
                                spacing: 4
                                Text { text: "帧"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.preferredWidth: 24 }
                                Text { text: "时间"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.preferredWidth: 56 }
                                Repeater {
                                    model: 4
                                    delegate: RowLayout {
                                        required property int index
                                        Layout.preferredWidth: 90
                                        spacing: 3
                                        Text { text: (index + 1) + "频"; color: "#86a8c4"; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.preferredWidth: 42 }
                                        Text { text: (index + 1) + "强"; color: Theme.accent; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.preferredWidth: 42 }
                                    }
                                }
                                Item { Layout.fillWidth: true }
                                Text { text: "操作"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontMicro; Layout.preferredWidth: 72; horizontalAlignment: Text.AlignRight }
                            }
                            ListView {
                                id: frameList
                                objectName: "waveformFrameList"
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                clip: true
                                spacing: 3
                                model: framesModel
                                ScrollBar.vertical: ScrollBar {}
                                delegate: Rectangle {
                                    id: frameRow
                                    required property int index
                                    required property int f0
                                    required property int f1
                                    required property int f2
                                    required property int f3
                                    required property int a0
                                    required property int a1
                                    required property int a2
                                    required property int a3
                                    width: frameList.width
                                    height: 38
                                    radius: 6
                                    color: frameRow.index % 2 === 0 ? "#15191c" : "#111416"
                                    RowLayout {
                                        anchors.fill: parent
                                        anchors.leftMargin: 6
                                        anchors.rightMargin: 6
                                        spacing: 4
                                        Text { text: (frameRow.index + 1 < 10 ? "0" : "") + String(frameRow.index + 1); color: Theme.muted; font.family: Theme.mono; font.pixelSize: Theme.fontMicro; Layout.preferredWidth: 24 }
                                        Text { text: (frameRow.index * 100) + " ms"; color: Theme.faint; font.family: Theme.mono; font.pixelSize: Theme.fontMicro; Layout.preferredWidth: 56 }
                                        Repeater {
                                            model: 4
                                            delegate: RowLayout {
                                                required property int index
                                                Layout.preferredWidth: 90
                                                spacing: 3
                                                FrameCell { objectName: "waveformFrame_f" + index + "_" + frameRow.index; Layout.preferredWidth: 42; minimum: 10; maximum: 240; cellValue: frameRow["f" + index]; onValueEdited: (role, number) => manager.setCell(frameRow.index, "f" + index, number) }
                                                FrameCell { objectName: "waveformFrame_a" + index + "_" + frameRow.index; Layout.preferredWidth: 42; minimum: 0; maximum: 100; cellValue: frameRow["a" + index]; onValueEdited: (role, number) => manager.setCell(frameRow.index, "a" + index, number) }
                                            }
                                        }
                                        Item { Layout.fillWidth: true }
                                        UiButton { text: "复制"; quiet: true; buttonHeight: 24; font.pixelSize: Theme.fontMicro; Layout.preferredWidth: 38; enabled: !manager.readOnly && manager.frameCount < manager.maxFrames; onClicked: manager.duplicateFrame(frameRow.index) }
                                        UiButton { text: "删除"; quiet: true; buttonHeight: 24; font.pixelSize: Theme.fontMicro; Layout.preferredWidth: 38; enabled: !manager.readOnly && manager.frameCount > 1; onClicked: manager.removeFrame(frameRow.index) }
                                    }
                                }
                                Text { anchors.centerIn: parent; visible: framesModel.count === 0; text: "没有帧"; color: Theme.faint; font.family: Theme.font; font.pixelSize: Theme.fontSmall }
                            }
                        }
                    }
                }
            }
        }
        Rectangle { Layout.fillWidth: true; height: 1; color: Theme.edge }
        RowLayout {
            id: waveformFooter
            objectName: "waveformFooter"
            Layout.fillWidth: true
            Layout.leftMargin: 19
            Layout.rightMargin: 19
            Layout.topMargin: manager.narrow ? 5 : 10
            Layout.bottomMargin: manager.narrow ? 7 : 12
            spacing: manager.narrow ? 8 : 12
            Text {
                objectName: "waveformMessage"
                Layout.fillWidth: true
                text: manager.feedbackMessage
                color: manager.feedbackError ? Theme.error : Theme.muted
                font.family: Theme.font
                font.pixelSize: Theme.fontSmall
                wrapMode: Text.Wrap
                lineHeight: 1.35
                maximumLineCount: 2
                elide: Text.ElideRight
            }
            UiButton { objectName: "waveformCloseButton"; text: "关闭"; buttonHeight: manager.narrow ? 32 : 36; onClicked: manager.close() }
            UiButton { objectName: "waveformSaveButton"; text: manager.saveLabel; primary: true; buttonHeight: manager.narrow ? 32 : 36; enabled: manager.canSave; onClicked: manager.saveCurrent() }
        }
    }

    component GuideLines: ColumnLayout {
        spacing: 4
        Text { Layout.fillWidth: true; text: "1. 新建或导入；内置波形先“复制为自定义”。"; color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontMicro; wrapMode: Text.Wrap; lineHeight: 1.4 }
        Text { Layout.fillWidth: true; text: "2. 选“强度”或“频率”，在图内按住上下拖；横向连续拖可画多个时刻。"; color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontMicro; wrapMode: Text.Wrap; lineHeight: 1.4 }
        Text { Layout.fillWidth: true; text: "3. 长波形先用缩放和底部滚动条定位；每个 25 ms 样本都能单独编辑。"; color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontMicro; wrapMode: Text.Wrap; lineHeight: 1.4 }
        Text { Layout.fillWidth: true; text: "4. 保存后到反馈页或设置里分配给事件。"; color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontMicro; wrapMode: Text.Wrap; lineHeight: 1.4 }
    }

    component FrameCell: UiField {
        id: cell
        property int cellValue: 0
        property int minimum: 0
        property int maximum: 100
        signal valueEdited(string role, int number)
        implicitHeight: 27
        leftPadding: 3
        rightPadding: 3
        topPadding: 0
        bottomPadding: 0
        horizontalAlignment: TextInput.AlignHCenter
        font.family: Theme.mono
        font.pixelSize: Theme.fontMicro
        color: Theme.text
        enabled: !manager.readOnly && !manager.working
        validator: IntValidator { bottom: cell.minimum; top: cell.maximum }
        inputMethodHints: Qt.ImhDigitsOnly
        selectByMouse: true
        onCellValueChanged: if (!activeFocus) text = String(cellValue)
        Component.onCompleted: text = String(cellValue)
        onTextEdited: if (acceptableInput && text.trim().length > 0 && Number(text) !== cellValue) cell.valueEdited("", Number(text))
        onEditingFinished: {
            var number = Number(text)
            if (text.trim().length === 0 || !isFinite(number)) { text = String(cell.cellValue); return }
            number = Math.max(cell.minimum, Math.min(cell.maximum, Math.round(number)))
            text = String(number)
            if (number !== cell.cellValue) cell.valueEdited("", number)
        }
        background: Rectangle { radius: 5; color: cell.activeFocus ? "#242b2f" : "#1a1e20"; border.width: 1; border.color: cell.activeFocus ? Theme.accent : "#2a3033" }
    }

    FileDialog {
        id: waveformImportDialog
        objectName: "waveformImportDialog"
        title: "导入 DG-LAB 波形"
        fileMode: FileDialog.OpenFile
        nameFilters: ["DG-LAB 波形文件 (*.pulse *.zip *.json *.json5 *.txt)", "所有文件 (*.*)"]
        onAccepted: manager.importFromUrl(selectedFile)
    }
}
