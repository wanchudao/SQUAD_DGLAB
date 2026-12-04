import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Editable schematic of the backend suppression ASR envelope. The sustain
// section is intentionally open-ended: the real phase ends only after two
// confirmed negative samples, never after a graph duration.
Item {
    id: root
    objectName: "asrCurveEditor"
    property real attackPeakPct: 200
    property real attackSeconds: .7
    property real sustainPct: 100
    property real releaseSeconds: .4
    property string attackCurve: "linear"
    property string releaseCurve: "linear"
    property bool editable: true
    // The graph expands instead of hiding values above the common presets. The
    // backend still validates its own 0–1000% / 0–30 s limits and the output
    // remains clamped by global_strength_limit.
    readonly property real amplitudeMaximum: Math.max(300, Math.ceil(Math.max(attackPeakPct, sustainPct, 1) / 100) * 100)
    readonly property real durationMaximum: Math.max(5, Math.ceil(Math.max(attackSeconds, releaseSeconds, .01)))
    property string activeField: ""
    readonly property int leftPad: 58
    readonly property int rightPad: 22
    readonly property int topPad: 26
    readonly property int bottomPad: 52
    readonly property real plotLeft: leftPad
    readonly property real plotTop: topPad
    readonly property real plotWidth: Math.max(180, width - leftPad - rightPad)
    readonly property real plotHeight: Math.max(130, height - topPad - bottomPad)
    readonly property real plotBottom: plotTop + plotHeight
    readonly property real attackWidth: plotWidth * .34
    readonly property real sustainWidth: plotWidth * .33
    readonly property real releaseWidth: plotWidth * .25
    readonly property real attackStartX: plotLeft
    readonly property real attackTrackEndX: attackStartX + Math.max(1, attackWidth - 22)
    readonly property real attackEndX: attackStartX + Math.min(1, Math.max(0, attackSeconds / durationMaximum)) * Math.max(1, attackWidth - 22)
    readonly property real sustainStartX: plotLeft + attackWidth + 8
    readonly property real sustainEndX: sustainStartX + sustainWidth
    readonly property real releaseTrackStartX: sustainEndX + 18
    readonly property real releaseTrackEndX: releaseTrackStartX + Math.max(1, releaseWidth - 18)
    readonly property real releaseEndX: releaseTrackStartX + Math.min(1, Math.max(0, releaseSeconds / durationMaximum)) * Math.max(1, releaseWidth - 18)
    readonly property real peakY: valueY(attackPeakPct)
    readonly property real sustainY: valueY(sustainPct)
    property real hoverX: -1
    property real hoverY: -1
    implicitHeight: 322
    implicitWidth: 620
    Accessible.role: Accessible.Canvas
    Accessible.name: "ASR 曲线编辑器"

    function curveValue(name, position) {
        var t = Math.max(0, Math.min(1, position))
        if (name === "ease_in") return t * t
        if (name === "ease_out") return 1 - Math.pow(1 - t, 2)
        if (name === "smoothstep") return t * t * (3 - 2 * t)
        if (name === "step") return t >= 1 ? 1 : 0
        return t
    }
    function valueY(value) {
        return plotBottom - Math.max(0, Math.min(amplitudeMaximum, value)) / amplitudeMaximum * plotHeight
    }
    function yValue(y) {
        return Math.max(0, Math.min(amplitudeMaximum, (plotBottom - y) / plotHeight * amplitudeMaximum))
    }
    function durationValue(x, start, end) {
        return Math.max(0, Math.min(durationMaximum, (x - start) / Math.max(1, end - start) * durationMaximum))
    }
    function pointPosition(field) {
        if (field === "attack_peak_pct") return Qt.point(attackStartX + 2, peakY)
        if (field === "attack_seconds") return Qt.point(attackEndX, plotBottom - 10)
        if (field === "sustain_pct") return Qt.point((sustainStartX + sustainEndX) / 2, sustainY)
        if (field === "release_seconds") return Qt.point(releaseEndX, plotBottom - 10)
        return Qt.point(0, 0)
    }
    function nearestField(x, y) {
        if (!editable) return ""
        var fields = ["attack_peak_pct", "attack_seconds", "sustain_pct", "release_seconds"]
        var best = ""
        var bestDistance = 22
        for (var index = 0; index < fields.length; ++index) {
            var point = pointPosition(fields[index])
            var distance = Math.sqrt(Math.pow(point.x - x, 2) + Math.pow(point.y - y, 2))
            if (distance < bestDistance) {
                bestDistance = distance
                best = fields[index]
            }
        }
        return best
    }
    function applyPointer(x, y) {
        if (!editable || activeField.length === 0) return
        if (activeField === "attack_peak_pct")
            root.edited("attack_peak_pct", Math.round(yValue(y)))
        else if (activeField === "sustain_pct")
            root.edited("sustain_pct", Math.round(yValue(y)))
        else if (activeField === "attack_seconds")
            root.edited("attack_seconds", Math.round(durationValue(x, attackStartX, attackTrackEndX) * 100) / 100)
        else if (activeField === "release_seconds")
            root.edited("release_seconds", Math.round(durationValue(x, releaseTrackStartX, releaseTrackEndX) * 100) / 100)
    }
    onAttackPeakPctChanged: canvas.requestPaint()
    onAttackSecondsChanged: canvas.requestPaint()
    onSustainPctChanged: canvas.requestPaint()
    onReleaseSecondsChanged: canvas.requestPaint()
    onAttackCurveChanged: canvas.requestPaint()
    onReleaseCurveChanged: canvas.requestPaint()
    onWidthChanged: canvas.requestPaint()
    onHeightChanged: canvas.requestPaint()

    signal edited(string field, real value)

    Canvas {
        id: canvas
        objectName: "asrCurveCanvas"
        anchors.fill: parent
        renderTarget: Canvas.FramebufferObject
        onPaint: {
            var context = getContext("2d")
            context.reset()
            context.clearRect(0, 0, width, height)
            var grid = "#2b3136"
            var label = "#9aa1a6"
            var accent = Theme.accent
            var good = Theme.good
            var sustainY = root.sustainY
            var peakY = root.peakY
            var plotBottom = root.plotBottom

            // Y grid and readable percentage labels.
            context.font = "12px 'Microsoft YaHei UI'"
            context.textAlign = "right"
            context.textBaseline = "middle"
            var divisions = root.amplitudeMaximum <= 500
                             ? Math.max(3, Math.round(root.amplitudeMaximum / 100)) : 4
            for (var step = 0; step <= divisions; ++step) {
                var value = root.amplitudeMaximum * step / divisions
                var y = root.valueY(value)
                context.strokeStyle = grid
                context.lineWidth = 1
                context.beginPath()
                context.moveTo(root.plotLeft, y)
                context.lineTo(root.plotLeft + root.plotWidth, y)
                context.stroke()
                context.fillStyle = label
                context.fillText(String(Math.round(value)) + "%", root.plotLeft - 10, y)
            }
            context.textAlign = "left"
            context.fillStyle = label
            context.fillText("相对强度倍率 · 最终受全局上限", root.plotLeft, 12)

            // Sustain is an open-ended interval. The hatched band communicates
            // that the width is schematic, not a real timer.
            context.fillStyle = "rgba(141,187,159,.06)"
            context.fillRect(root.sustainStartX, root.plotTop, root.sustainEndX - root.sustainStartX, root.plotHeight)
            context.strokeStyle = "rgba(141,187,159,.32)"
            context.setLineDash([4, 5])
            context.beginPath()
            context.moveTo(root.sustainStartX, root.plotTop)
            context.lineTo(root.sustainStartX, plotBottom)
            context.moveTo(root.sustainEndX, root.plotTop)
            context.lineTo(root.sustainEndX, plotBottom)
            context.stroke()
            context.setLineDash([])

            // Envelope path uses the same curve modes as the backend. Attack
            // starts at the peak and falls toward Sustain; Sustain is drawn
            // open-ended; Release falls from the current Sustain level to zero.
            var curveSteps = 30
            var gradient = context.createLinearGradient(0, root.plotTop, 0, plotBottom)
            gradient.addColorStop(0, "rgba(240,160,75,.30)")
            gradient.addColorStop(1, "rgba(240,160,75,.02)")
            context.beginPath()
            context.moveTo(root.attackStartX, plotBottom)
            for (var attackPoint = 0; attackPoint <= curveSteps; ++attackPoint) {
                var attackT = attackPoint / curveSteps
                var attackValue = root.attackPeakPct + (root.sustainPct - root.attackPeakPct)
                                  * root.curveValue(root.attackCurve, attackT)
                var attackX = root.attackStartX + attackT * (root.attackEndX - root.attackStartX)
                context.lineTo(attackX, root.valueY(attackValue))
            }
            context.lineTo(root.sustainEndX, sustainY)
            for (var releasePoint = 0; releasePoint <= curveSteps; ++releasePoint) {
                var releaseT = releasePoint / curveSteps
                var releaseValue = root.sustainPct * (1 - root.curveValue(root.releaseCurve, releaseT))
                var releaseX = root.sustainEndX + releaseT * (root.releaseEndX - root.sustainEndX)
                context.lineTo(releaseX, root.valueY(releaseValue))
            }
            context.lineTo(root.releaseEndX, plotBottom)
            context.closePath()
            context.fillStyle = gradient
            context.fill()

            context.beginPath()
            for (var attackStroke = 0; attackStroke <= curveSteps; ++attackStroke) {
                var strokeT = attackStroke / curveSteps
                var strokeValue = root.attackPeakPct + (root.sustainPct - root.attackPeakPct)
                                  * root.curveValue(root.attackCurve, strokeT)
                var strokeX = root.attackStartX + strokeT * (root.attackEndX - root.attackStartX)
                if (attackStroke === 0) context.moveTo(strokeX, root.valueY(strokeValue))
                else context.lineTo(strokeX, root.valueY(strokeValue))
            }
            context.lineTo(root.sustainEndX, sustainY)
            context.strokeStyle = accent
            context.lineWidth = 3
            context.stroke()
            context.beginPath()
            for (var releaseStroke = 0; releaseStroke <= curveSteps; ++releaseStroke) {
                var releaseStrokeT = releaseStroke / curveSteps
                var releaseStrokeValue = root.sustainPct * (1 - root.curveValue(root.releaseCurve, releaseStrokeT))
                var releaseStrokeX = root.sustainEndX + releaseStrokeT * (root.releaseEndX - root.sustainEndX)
                if (releaseStroke === 0) context.moveTo(releaseStrokeX, root.valueY(releaseStrokeValue))
                else context.lineTo(releaseStrokeX, root.valueY(releaseStrokeValue))
            }
            context.strokeStyle = good
            context.lineWidth = 3
            context.stroke()

            // Attack duration handle and its rail.
            context.strokeStyle = "rgba(240,160,75,.45)"
            context.setLineDash([3, 4])
            context.beginPath()
            context.moveTo(root.attackEndX, root.plotTop + 4)
            context.lineTo(root.attackEndX, plotBottom - 20)
            context.stroke()
            context.setLineDash([])
            context.fillStyle = accent
            context.beginPath()
            context.arc(root.attackEndX, plotBottom - 10, 7, 0, Math.PI * 2)
            context.fill()

            // Release duration handle and rail.
            context.strokeStyle = "rgba(141,187,159,.5)"
            context.setLineDash([3, 4])
            context.beginPath()
            context.moveTo(root.releaseEndX, root.plotTop + 4)
            context.lineTo(root.releaseEndX, plotBottom - 20)
            context.stroke()
            context.setLineDash([])
            context.fillStyle = good
            context.beginPath()
            context.arc(root.releaseEndX, plotBottom - 10, 7, 0, Math.PI * 2)
            context.fill()

            // Peak and sustain handles.
            context.fillStyle = "#14100a"
            context.strokeStyle = accent
            context.lineWidth = 3
            context.beginPath()
            context.arc(root.attackStartX + 2, peakY, 8, 0, Math.PI * 2)
            context.fill()
            context.stroke()
            context.fillStyle = accent
            context.beginPath()
            context.arc(root.attackStartX + 2, peakY, 3, 0, Math.PI * 2)
            context.fill()

            var sustainX = (root.sustainStartX + root.sustainEndX) / 2
            context.fillStyle = "#101514"
            context.strokeStyle = good
            context.lineWidth = 3
            context.beginPath()
            context.arc(sustainX, sustainY, 8, 0, Math.PI * 2)
            context.fill()
            context.stroke()
            context.fillStyle = good
            context.beginPath()
            context.arc(sustainX, sustainY, 3, 0, Math.PI * 2)
            context.fill()

            // Crosshair while dragging.
            if (root.activeField.length > 0) {
                context.strokeStyle = "rgba(244,245,245,.25)"
                context.lineWidth = 1
                context.beginPath()
                context.moveTo(root.plotLeft, root.hoverY)
                context.lineTo(root.plotLeft + root.plotWidth, root.hoverY)
                context.moveTo(root.hoverX, root.plotTop)
                context.lineTo(root.hoverX, plotBottom)
                context.stroke()
            }

            // X labels stay textual because the middle interval is unbounded.
            context.font = "12px 'Microsoft YaHei UI'"
            context.textBaseline = "top"
            context.fillStyle = label
            context.textAlign = "left"
            context.fillText("0 s", root.attackStartX, plotBottom + 9)
            context.fillStyle = accent
            var attackText = "回落 " + root.attackSeconds.toFixed(2) + " s"
            if (root.attackEndX < root.attackStartX + 92) {
                context.textAlign = "left"
                context.fillText(attackText, root.attackEndX + 10, plotBottom + 9)
            } else {
                context.textAlign = "center"
                context.fillText(attackText, root.attackEndX, plotBottom + 9)
            }
            context.fillStyle = good
            context.textAlign = "center"
            context.fillText("持续至两次有效阴性确认", (root.sustainStartX + root.sustainEndX) / 2, plotBottom + 9)
            context.fillStyle = "#a7b7ad"
            var releaseText = "释放 " + root.releaseSeconds.toFixed(2) + " s"
            if (root.releaseEndX > root.plotLeft + root.plotWidth - 92) {
                context.textAlign = "right"
                context.fillText(releaseText, root.releaseEndX - 8, plotBottom + 9)
            } else {
                context.textAlign = "center"
                context.fillText(releaseText, root.releaseEndX, plotBottom + 9)
            }
            context.fillStyle = label
            context.textAlign = "left"
            context.fillText("峰值 " + Math.round(root.attackPeakPct) + "%", root.attackStartX + 14, Math.max(root.plotTop + 2, peakY - 22))
            context.fillStyle = good
            context.fillText("Sustain " + Math.round(root.sustainPct) + "%", sustainX + 14, Math.max(root.plotTop + 2, sustainY - 22))
        }
    }

    MouseArea {
        id: interaction
        objectName: "asrCurveMouseArea"
        anchors.fill: parent
        hoverEnabled: true
        acceptedButtons: Qt.LeftButton
        cursorShape: root.activeField === "attack_seconds" || root.activeField === "release_seconds"
                     ? Qt.SizeHorCursor
                     : root.activeField.length > 0 ? Qt.SizeVerCursor
                     : root.editable ? Qt.CrossCursor : Qt.ArrowCursor
        onPressed: function(mouse) {
            if (!root.editable) {
                root.activeField = ""
                return
            }
            root.activeField = root.nearestField(mouse.x, mouse.y)
            root.hoverX = mouse.x
            root.hoverY = mouse.y
            if (root.activeField.length > 0)
                root.applyPointer(mouse.x, mouse.y)
            canvas.requestPaint()
        }
        onPositionChanged: function(mouse) {
            root.hoverX = mouse.x
            root.hoverY = mouse.y
            if (pressed && root.activeField.length > 0)
                root.applyPointer(mouse.x, mouse.y)
            else if (!pressed)
                root.activeField = root.nearestField(mouse.x, mouse.y)
            canvas.requestPaint()
        }
        onReleased: {
            root.activeField = ""
            canvas.requestPaint()
        }
        onCanceled: {
            root.activeField = ""
            canvas.requestPaint()
        }
    }

    Rectangle {
        anchors.centerIn: parent
        visible: !root.editable
        implicitWidth: hintText.implicitWidth + 24
        implicitHeight: hintText.implicitHeight + 16
        radius: 9
        color: Theme.alpha(Theme.background, .9)
        border.color: Theme.edge
        border.width: 1
        Text {
            id: hintText
            anchors.centerIn: parent
            text: "开启此事件的 ASR 后可拖动曲线控制点"
            color: Theme.muted
            font.family: Theme.font
            font.pixelSize: Theme.fontSmall
        }
    }
}
