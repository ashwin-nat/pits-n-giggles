import QtQuick
import QtQuick.Window
import QtQuick.Layouts
import "../base"

OverlayWindow {
    id: root
    visible: false

    property real scaleFactor: 1.0
    readonly property int pastWidth: 450        // window width when not expanded
    readonly property real lookAheadFrac: 1/3   // strip width as a fraction of pastWidth
    readonly property int stripWidth: Math.round(pastWidth * lookAheadFrac)
    readonly property int baseWidth: pastWidth + (expanded ? stripWidth : 0)
    readonly property int tagHeaderHeight: 24   // strip above the chart for the reference tag, only when expanded
    readonly property int deltaFooterHeight: 22 // strip below the chart for the delta, only when expanded
    readonly property int baseHeight: 120 + (expanded ? tagHeaderHeight + deltaFooterHeight : 0)

    width: baseWidth * scaleFactor
    height: baseHeight * scaleFactor
    flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint


    // ----------------------------------------------------------
    // COLORS
    // ----------------------------------------------------------
    property color throttleColor: "#76FF03"
    property color brakeColor:    "#FF1744"
    property color steeringColor: "#2979FF"

    // Telemetry values (0–100)
    //
    property real throttleSmoothed: 0
    property real brakeSmoothed:    0
    property real steeringSmoothed: 0
    property real revLightsSmoothed: 0
    property real smoothingFactor:  0.2

    // Reference lap ghost (NaN = no ghost sample)
    property bool referenceEnabled: false
    // Room for the tag header, look-ahead strip and delta. Set from Python, which moves the window to match
    property bool expanded: false
    property string refTag: ""
    property bool tagFlashing: false
    property real ghostAlpha: 0.5
    property real ghostLineWidth: 1.5
    property real ghostThrottleSmoothed: NaN
    property real ghostBrakeSmoothed:    NaN
    property real ghostSteeringSmoothed: NaN
    property string deltaText: "---"    // set from Python, formatted as the lap timer's
    property color deltaColor: "#FFFFFF"

    // Look-ahead: the reference's inputs on a uniform time grid, one sample per overlay frame.
    // aheadIdx is the fractional index of "now" in them (NaN = nothing to draw)
    property var aheadThrottle: null
    property var aheadBrake:    null
    property var aheadSteering: null
    property real aheadIdx: NaN


    // ----------------------------------------------------------
    // HISTORY - fixed-size circular buffer (Float32Array x 3)
    // historyHead is the next write slot and always points at the oldest entry
    // once full; reading starts at historyHead and wraps via % maxHistoryLength.
    // ----------------------------------------------------------
    property var throttleHistory: null
    property var brakeHistory:    null
    property var steeringHistory: null
    property var ghostThrottleHistory: null
    property var ghostBrakeHistory:    null
    property var ghostSteeringHistory: null
    property int maxHistoryLength: 175
    property int historyHead:  0
    property int historyCount: 0

    function _resetHistory() {
        throttleHistory = new Float32Array(maxHistoryLength)
        brakeHistory    = new Float32Array(maxHistoryLength)
        steeringHistory = new Float32Array(maxHistoryLength)
        ghostThrottleHistory = new Float32Array(maxHistoryLength).fill(NaN)
        ghostBrakeHistory    = new Float32Array(maxHistoryLength).fill(NaN)
        ghostSteeringHistory = new Float32Array(maxHistoryLength).fill(NaN)
        historyHead  = 0
        historyCount = 0
    }

    function clearGhost() {
        if (ghostThrottleHistory) {
            ghostThrottleHistory.fill(NaN)
            ghostBrakeHistory.fill(NaN)
            ghostSteeringHistory.fill(NaN)
        }
        ghostThrottleSmoothed = NaN
        ghostBrakeSmoothed    = NaN
        ghostSteeringSmoothed = NaN
        _clearLookAhead()
        canvas.requestPaint()
    }

    function setLookAhead(throttle, brake, steering) {
        aheadThrottle = new Float32Array(throttle)
        aheadBrake    = new Float32Array(brake)
        aheadSteering = new Float32Array(steering)
        stripCanvas.requestPaint()
    }

    function _clearLookAhead() {
        aheadThrottle = null
        aheadBrake    = null
        aheadSteering = null
        aheadIdx      = NaN
        stripCanvas.requestPaint()
    }

    // Horizontal grid shared by the past graph and the look-ahead strip
    function drawGrid(ctx, w, h) {
        ctx.strokeStyle = "#1a1a1a"
        ctx.lineWidth = 1
        for (let i = 1; i < 4; i++) {
            let y = h * i / 4
            ctx.beginPath()
            ctx.moveTo(0, y)
            ctx.lineTo(w, y)
            ctx.stroke()
        }

        ctx.strokeStyle = "#2a2a2a"
        ctx.beginPath()
        ctx.moveTo(0, h / 2)
        ctx.lineTo(w, h / 2)
        ctx.stroke()
    }

    // New session: empty trace, no ghost, no tag
    function resetAll() {
        _resetHistory()
        throttleSmoothed  = 0
        brakeSmoothed     = 0
        steeringSmoothed  = 0
        revLightsSmoothed = 0
        ghostThrottleSmoothed = NaN
        ghostBrakeSmoothed    = NaN
        ghostSteeringSmoothed = NaN
        _clearLookAhead()
        tagTimer.stop()
        tagFlashing = false
        canvas.requestPaint()
    }

    // Big tag in the middle of the graph, shrinking into the header strip after 2 s
    function flashTag() {
        tagFlashing = true
        tagTimer.restart()
    }

    // EMA that restarts after a gap: a NaN sample resets it, the next valid one starts fresh
    function _ghostEma(prev, x) {
        if (isNaN(x)) return NaN
        if (isNaN(prev)) return x
        return prev * smoothingFactor + x * (1 - smoothingFactor)
    }

    Component.onCompleted:     _resetHistory()
    onMaxHistoryLengthChanged: _resetHistory()

    function updateTelemetry(throttle, brake, steering, revPct, ghostThrottle, ghostBrake, ghostSteering, aheadIndex) {
        throttleSmoothed = throttleSmoothed * smoothingFactor + throttle * (1 - smoothingFactor)
        brakeSmoothed    = brakeSmoothed    * smoothingFactor + brake * (1 - smoothingFactor)
        steeringSmoothed = steeringSmoothed * smoothingFactor + steering * (1 - smoothingFactor)
        revLightsSmoothed = revLightsSmoothed * smoothingFactor + revPct * (1 - smoothingFactor)
        ghostThrottleSmoothed = _ghostEma(ghostThrottleSmoothed, ghostThrottle)
        ghostBrakeSmoothed    = _ghostEma(ghostBrakeSmoothed, ghostBrake)
        ghostSteeringSmoothed = _ghostEma(ghostSteeringSmoothed, ghostSteering)

        throttleHistory[historyHead] = throttleSmoothed
        brakeHistory[historyHead]    = brakeSmoothed
        steeringHistory[historyHead] = steeringSmoothed
        ghostThrottleHistory[historyHead] = ghostThrottleSmoothed
        ghostBrakeHistory[historyHead]    = ghostBrakeSmoothed
        ghostSteeringHistory[historyHead] = ghostSteeringSmoothed
        historyHead = (historyHead + 1) % maxHistoryLength
        if (historyCount < maxHistoryLength) historyCount++
        aheadIdx = aheadIndex

        canvas.requestPaint()
        if (referenceEnabled) stripCanvas.requestPaint()
    }



    // ==========================================================
    // GLOBAL SCALING ROOT
    // ==========================================================
    Item {
        id: scaledRoot
        anchors.centerIn: parent
        width: root.baseWidth
        height: root.baseHeight

        transform: Scale {
            xScale: root.scaleFactor
            yScale: root.scaleFactor
            origin.x: root.baseWidth / 2
            origin.y: root.baseHeight / 2
        }

        // ======================================================
        // BACKGROUND CONTAINER
        // ======================================================
        Rectangle {
            id: container
            x: 6
            y: 6
            width: root.baseWidth - 12
            height: root.baseHeight - 12
            radius: 6
            color: "#000000"


            // ==================================================
            // MAIN LAYOUT USING RowLayout (NO CLIPPING)
            // ==================================================
            RowLayout {
                id: mainLayout
                anchors.fill: parent
                anchors.margins: 8
                anchors.topMargin: 8 + (root.expanded ? root.tagHeaderHeight : 0)
                anchors.bottomMargin: 8 + (root.expanded ? root.deltaFooterHeight : 0)
                spacing: 10   // tighter spacing between chart and bars

            //----------------------------------------------------------------
            // TRACE: past graph | look-ahead strip, joined at "now"
            //----------------------------------------------------------------
                RowLayout {
                    id: traceRow
                    Layout.fillHeight: true
                    spacing: 0

                    Item {
                        id: graphArea
                        // Fixed at the unexpanded width, so the window's growth all goes to the strip
                        Layout.preferredWidth: (root.pastWidth - 12 - 2 * mainLayout.anchors.margins
                                                - mainLayout.spacing - bars.Layout.preferredWidth)
                        Layout.fillHeight: true

                        // top gradient strip (rev lights)
                        Rectangle {
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            height: 3
                            gradient: Gradient {
                                orientation: Gradient.Horizontal
                                GradientStop { position: 0.0; color: "transparent" }
                                GradientStop { position: 0.3; color: Qt.rgba(root.brakeColor.r, root.brakeColor.g, root.brakeColor.b, root.revLightsSmoothed / 100) }
                                GradientStop { position: 0.7; color: Qt.rgba(root.throttleColor.r, root.throttleColor.g, root.throttleColor.b, root.revLightsSmoothed / 100) }
                                GradientStop { position: 1.0; color: "transparent" }
                            }
                        }

                        Canvas {
                            id: canvas
                            anchors.fill: parent
                            renderStrategy: Canvas.Threaded

                            onPaint: {
                                let ctx = getContext("2d")
                                ctx.clearRect(0, 0, width, height)
                                root.drawGrid(ctx, width, height)

                                if (!root.throttleHistory || root.historyCount < 2)
                                    return

                                let len   = root.historyCount
                                let start = (root.historyHead - len + root.maxHistoryLength) % root.maxHistoryLength
                                let spacing = width / (root.maxHistoryLength - 1)

                                // Throttle tint fill
                                let gradT = ctx.createLinearGradient(0, height, 0, 0)
                                gradT.addColorStop(0, Qt.rgba(root.throttleColor.r, root.throttleColor.g, root.throttleColor.b, 0.15))
                                gradT.addColorStop(1, Qt.rgba(root.throttleColor.r, root.throttleColor.g, root.throttleColor.b, 0))
                                ctx.fillStyle = gradT
                                ctx.beginPath()
                                ctx.moveTo(0, height)
                                for (let t=0; t<len; t++) {
                                    let yT = height - (root.throttleHistory[(start + t) % root.maxHistoryLength] / 100) * height
                                    ctx.lineTo(t * spacing, yT)
                                }
                                ctx.lineTo((len-1)*spacing, height)
                                ctx.closePath()
                                ctx.fill()

                                // Brake tint fill
                                let gradB = ctx.createLinearGradient(0, height, 0, 0)
                                gradB.addColorStop(0, Qt.rgba(root.brakeColor.r, root.brakeColor.g, root.brakeColor.b, 0.15))
                                gradB.addColorStop(1, Qt.rgba(root.brakeColor.r, root.brakeColor.g, root.brakeColor.b, 0))
                                ctx.fillStyle = gradB
                                ctx.beginPath()
                                ctx.moveTo(0, height)
                                for (let b=0; b<len; b++) {
                                    let yB = height - (root.brakeHistory[(start + b) % root.maxHistoryLength] / 100) * height
                                    ctx.lineTo(b*spacing, yB)
                                }
                                ctx.lineTo((len-1)*spacing, height)
                                ctx.closePath()
                                ctx.fill()

                                // y = base - v * k. A NaN sample lifts the pen; the next valid one starts a new path
                                function strokeSeries(hist, color, alpha, lineWidth, base, k) {
                                    ctx.strokeStyle = Qt.rgba(color.r, color.g, color.b, alpha)
                                    ctx.lineWidth = lineWidth
                                    ctx.beginPath()
                                    let penDown = false
                                    for (let i = 0; i < len; i++) {
                                        let v = hist[(start + i) % root.maxHistoryLength]
                                        if (isNaN(v)) {
                                            penDown = false
                                            continue
                                        }
                                        let y = base - v * k
                                        if (penDown) ctx.lineTo(i * spacing, y)
                                        else ctx.moveTo(i * spacing, y)
                                        penDown = true
                                    }
                                    ctx.stroke()
                                }
                                let pedalK = height / 100        // 0..100 from the bottom edge
                                let steerK = height / 200        // -100..100 around the centre line

                                // --- GHOST LINES (reference lap, behind the live ones) ---
                                strokeSeries(root.ghostBrakeHistory,    root.brakeColor,    root.ghostAlpha, root.ghostLineWidth, height, pedalK)
                                strokeSeries(root.ghostThrottleHistory, root.throttleColor, root.ghostAlpha, root.ghostLineWidth, height, pedalK)
                                strokeSeries(root.ghostSteeringHistory, root.steeringColor, root.ghostAlpha, root.ghostLineWidth, height / 2, steerK)

                                // --- LIVE LINES ---
                                strokeSeries(root.throttleHistory, root.throttleColor, 1, 2, height, pedalK)
                                strokeSeries(root.brakeHistory,    root.brakeColor,    1, 2, height, pedalK)
                                strokeSeries(root.steeringHistory, root.steeringColor, 1, 2, height / 2, steerK)
                            }
                        }
                    }

                    // Upcoming reference inputs, at the past graph's pixels per sample
                    Rectangle {
                        id: lookAheadStrip
                        visible: root.expanded
                        Layout.preferredWidth: root.stripWidth
                        Layout.fillHeight: true
                        color: "#0d0d0d"

                        Canvas {
                            id: stripCanvas
                            anchors.fill: parent
                            renderStrategy: Canvas.Threaded

                            onPaint: {
                                let ctx = getContext("2d")
                                ctx.clearRect(0, 0, width, height)
                                root.drawGrid(ctx, width, height)

                                let n = root.aheadThrottle ? root.aheadThrottle.length : 0
                                if (n < 2 || isNaN(root.aheadIdx) || root.maxHistoryLength < 2)
                                    return

                                let spacing = canvas.width / (root.maxHistoryLength - 1)
                                let i0 = Math.floor(root.aheadIdx)
                                let frac = root.aheadIdx - i0
                                let count = Math.ceil(width / spacing) + 2   // past both edges; the canvas clips

                                // No smoothing here: the past ghost's EMA lags about one sample, so the join at "now" holds
                                function strokeAhead(arr, color, base, k) {
                                    ctx.strokeStyle = Qt.rgba(color.r, color.g, color.b, root.ghostAlpha)
                                    ctx.lineWidth = root.ghostLineWidth
                                    ctx.beginPath()
                                    for (let j = 0; j < count; j++) {
                                        let x = (j - frac) * spacing
                                        let y = base - arr[(i0 + j) % n] * k
                                        if (j === 0) ctx.moveTo(x, y)
                                        else ctx.lineTo(x, y)
                                    }
                                    ctx.stroke()
                                }
                                strokeAhead(root.aheadBrake,    root.brakeColor,    height,     height / 100)
                                strokeAhead(root.aheadThrottle, root.throttleColor, height,     height / 100)
                                strokeAhead(root.aheadSteering, root.steeringColor, height / 2, height / 200)
                            }
                        }

                        // "Now"
                        Rectangle {
                            width: 1
                            height: parent.height
                            color: "#C0C0C0"
                        }
                    }
                }

                // ------------------------------------------------
                // VERTICAL BARS (fixed width)
                // ------------------------------------------------
                RowLayout {
                    id: bars
                    Layout.preferredWidth: 60
                    Layout.fillHeight: true
                    spacing: 6

                    // --- BRAKE BAR ---
                    Rectangle {
                        Layout.preferredWidth: 22
                        Layout.fillHeight: true
                        radius: 3
                        color: "#202020"
                        border.color: root.brakeColor
                        clip: true

                        // Reference level, behind the live fill
                        Rectangle {
                            visible: !isNaN(root.ghostBrakeSmoothed)
                            anchors.bottom: parent.bottom
                            width: parent.width
                            height: isNaN(root.ghostBrakeSmoothed) ? 0 : (root.ghostBrakeSmoothed / 100) * parent.height
                            color: Qt.rgba(root.brakeColor.r, root.brakeColor.g, root.brakeColor.b, root.ghostAlpha)
                        }

                        Rectangle {
                            anchors.bottom: parent.bottom
                            width: parent.width
                            height: (root.brakeSmoothed / 100) * parent.height
                            color: root.brakeColor
                        }

                        Text {
                            anchors.horizontalCenter: parent.horizontalCenter
                            anchors.bottom: parent.bottom
                            anchors.bottomMargin: 2
                            text: Math.round(root.brakeSmoothed)
                            font.pixelSize: 10
                            color: root.brakeSmoothed > 10 ? "#000000" : root.brakeColor
                        }
                    }

                    // --- THROTTLE BAR ---
                    Rectangle {
                        Layout.preferredWidth: 22
                        Layout.fillHeight: true
                        radius: 3
                        color: "#202020"
                        border.color: root.throttleColor
                        clip: true

                        // Reference level, behind the live fill
                        Rectangle {
                            visible: !isNaN(root.ghostThrottleSmoothed)
                            anchors.bottom: parent.bottom
                            width: parent.width
                            height: isNaN(root.ghostThrottleSmoothed) ? 0 : (root.ghostThrottleSmoothed / 100) * parent.height
                            color: Qt.rgba(root.throttleColor.r, root.throttleColor.g, root.throttleColor.b, root.ghostAlpha)
                        }

                        Rectangle {
                            anchors.bottom: parent.bottom
                            width: parent.width
                            height: (root.throttleSmoothed / 100) * parent.height
                            color: root.throttleColor
                        }

                        Text {
                            anchors.horizontalCenter: parent.horizontalCenter
                            anchors.bottom: parent.bottom
                            anchors.bottomMargin: 2
                            text: Math.round(root.throttleSmoothed)
                            font.pixelSize: 10
                            color: root.throttleSmoothed > 10 ? "#000000" : root.throttleColor
                        }
                    }
                }
            }

            // Border around the past graph and the look-ahead strip, just outside so it doesn't cover the lines at 0 and 100
            Rectangle {
                x: mainLayout.x + traceRow.x - 1
                y: mainLayout.y + traceRow.y - 1
                width: traceRow.width + 2
                height: traceRow.height + 2
                color: "transparent"
                border.color: "#C0C0C0"
                border.width: 1
            }

            // Reference tag: large at the chart's mid height while flashing, then small in the header strip.
            // Centred on the window's full width. Hidden after the flash when the reference is off.
            Text {
                id: refTagText
                readonly property real flashCentreY: mainLayout.y + traceRow.y + graphArea.y + graphArea.height / 2
                readonly property real headerCentreY: (mainLayout.y - 2) / 2
                text: root.refTag
                font.pixelSize: 20
                font.bold: true
                font.family: "Formula1"
                color: "#E0E0E0"
                style: Text.Outline
                styleColor: "#000000"
                transformOrigin: Item.Center
                scale: root.tagFlashing ? 1.0 : 0.8
                anchors.horizontalCenter: parent.horizontalCenter
                y: (root.tagFlashing || !root.referenceEnabled ? flashCentreY : headerCentreY) - height / 2
                opacity: root.refTag !== "" && (root.tagFlashing || root.referenceEnabled) ? 1 : 0
                visible: opacity > 0

                Behavior on scale   { NumberAnimation { duration: 200; easing.type: Easing.OutCubic } }
                Behavior on y       { NumberAnimation { duration: 200; easing.type: Easing.OutCubic } }
                Behavior on opacity { NumberAnimation { duration: 200 } }
            }

            // Delta to the reference, in the footer strip, centred on the window's full width
            Text {
                id: deltaLabel
                visible: root.expanded
                text: root.deltaText
                font.pixelSize: 16
                font.bold: true
                font.family: "Formula1"
                color: root.deltaColor
                anchors.horizontalCenter: parent.horizontalCenter
                y: mainLayout.y + mainLayout.height + (parent.height - mainLayout.y - mainLayout.height - height) / 2
            }

            Timer {
                id: tagTimer
                interval: 2000
                onTriggered: root.tagFlashing = false
            }
        }
    }
}
