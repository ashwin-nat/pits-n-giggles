pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Window
import "../base"

OverlayWindow {
    id: root
    visible: false
    flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint

    property real scaleFactor: 1.0
    property int barWidth: 1400          // settable: controls overlay width
    property bool minOverlayStyle: false // settable: minimal overlay style
    property bool lockedMode: true        // settable: false while user is editing overlay position
    readonly property int minimalWidthFloor: 220
    readonly property int minimalWidthCeiling: 340
    // Grows to fit the minimal badge's content (long corner/straight names), clamped to a
    // sane range; beyond the ceiling the secondary label wraps instead of growing further.
    readonly property int minimalWidth: Math.max(minimalWidthFloor, Math.min(minimalWidthCeiling, Math.ceil(minimalBg.width)))
    readonly property int baseWidth: minOverlayStyle ? minimalWidth : barWidth
    readonly property int baseHeight: minOverlayStyle ? Math.max(56, Math.ceil(minimalBg.height) + 8) : 80

    width: baseWidth * scaleFactor
    height: baseHeight * scaleFactor

    // Data inputs
    property real circuitPosM: 0.0
    property real circuitLength: 1.0
    property var sectorsInfo: null    // { s1: float, s2: float } or null
    property var segmentInfo: null    // { type: str, name: str, turns: str } or null
    property color completedSector1Color: "#888888"   // settable from Python
    property color completedSector2Color: "#888888"   // settable from Python
    property var cars: []             // flat, 3 per car: lap distance (m), team colour, is ref. Empty = diamond only
    readonly property int maxCars: 24
    property var lastDist: new Array(24)   // per car index, for spotting a line crossing or a first show
    readonly property color refRingColor: "black"

    // Helper: set one sector's completed colour by number (1 or 2)
    function setCompletedSectorColor(sector, color) {
        if (sector === 1) completedSector1Color = color
        else if (sector === 2) completedSector2Color = color
    }

    // Helper: set both completed sector colours at once
    function setCompletedSectorColors(s1Color, s2Color) {
        completedSector1Color = s1Color
        completedSector2Color = s2Color
    }

    readonly property real progress: circuitLength > 0
        ? Math.min(1.0, Math.max(0.0, circuitPosM / circuitLength))
        : 0.0

    // Which sector (1/2/3) the car is currently in
    readonly property int currentSector: {
        if (!sectorsInfo || circuitLength <= 0) return 1
        if (circuitPosM < sectorsInfo.s1) return 1
        if (circuitPosM < sectorsInfo.s2) return 2
        return 3
    }

    // Fraction along the bar where the active sector starts
    readonly property real activeSectorStartFrac: {
        if (!sectorsInfo || circuitLength <= 0) return 0
        if (currentSector === 2) return sectorsInfo.s1 / circuitLength
        if (currentSector === 3) return sectorsInfo.s2 / circuitLength
        return 0
    }

    onCarsChanged: {
        const list = cars;
        // One slot per car index, so a car keeps its circle (and its animation) across overtakes.
        // Python sends the cars in paint order: the list position becomes the stacking order.
        const seen = new Array(maxCars).fill(false);
        for (let base = 0; base + 3 < list.length; base += 4) {
            const slot = carPool.itemAt(list[base]);
            if (!slot) continue;
            seen[list[base]] = true;
            // Snap on first show and on the line crossing, so the circle doesn't sweep across the bar
            slot.snap = !lastDist[list[base]] || Math.abs(list[base + 1] - lastDist[list[base]]) > circuitLength / 2;
            lastDist[list[base]] = list[base + 1];
            slot.lapDist = list[base + 1];
            slot.snap = false;
            slot.teamColor = list[base + 2];
            slot.isRef = list[base + 3];
            slot.z = base / 4;
            slot.visible = true;
        }
        for (let i = 0; i < maxCars; i++) {
            // itemAt is null until the Repeater has built its delegates, which cars can beat at startup
            const slot = carPool.itemAt(i);
            if (slot && !seen[i]) {
                slot.visible = false;
                lastDist[i] = undefined;
            }
        }
    }

    // ==========================================================
    // SCALING ROOT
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

        Rectangle {
            anchors.fill: parent
            color: "transparent"
        }

        // ==========================================================
        // SEGMENT INFO  (fades on change)
        //   primary bg   → above progress bar  (segmentInfo.above)
        //   y=36 → progress bar    (12px)        bottom=48
        //   secondary bg → below progress bar  (segmentInfo.below)
        //   baseHeight=80
        // ==========================================================
        Item {
            id: infoGroup
            anchors.fill: parent
            opacity: 1.0

            // Holds the info currently rendered — updated only after fade-out
            property var displayedInfo: null

            Connections {
                target: root
                function onSegmentInfoChanged() {
                    segFade.restart()
                }
            }

            // Fade out → swap text → fade in
            SequentialAnimation {
                id: segFade
                NumberAnimation {
                    target: infoGroup
                    property: "opacity"
                    to: 0
                    duration: 80
                    easing.type: Easing.InQuad
                }
                ScriptAction {
                    script: infoGroup.displayedInfo = root.segmentInfo
                }
                NumberAnimation {
                    target: infoGroup
                    property: "opacity"
                    to: 1
                    duration: 80
                    easing.type: Easing.OutQuad
                }
            }

            // Primary label — sits above the bar (segmentInfo.above)
            Rectangle {
                id: primaryBg
                anchors.horizontalCenter: parent.horizontalCenter
                y: progressBarArea.y - 6 - height
                width: primaryLabel.implicitWidth + 20
                height: primaryLabel.implicitHeight + 8
                color: Qt.rgba(0, 0, 0, 0.6)
                radius: 4
                visible: !root.minOverlayStyle && primaryLabel.text.length > 0

                Text {
                    id: primaryLabel
                    anchors.centerIn: parent

                    readonly property var info: infoGroup.displayedInfo

                    text: info ? (info.above || "") : ""

                    color: "white"
                    font.family: "Formula1"
                    font.pixelSize: 20
                    font.bold: false
                    visible: text.length > 0
                }
            }

            // Secondary label — sits below the bar (segmentInfo.below)
            Rectangle {
                id: secondaryBg
                anchors.horizontalCenter: parent.horizontalCenter
                y: progressBarArea.y + progressBarArea.height + 6
                width: secondaryLabel.implicitWidth + 20
                height: secondaryLabel.implicitHeight + 8
                color: Qt.rgba(0, 0, 0, 0.6)
                radius: 4
                visible: !root.minOverlayStyle && secondaryLabel.text.length > 0

                Text {
                    id: secondaryLabel
                    anchors.centerIn: parent

                    readonly property var info: infoGroup.displayedInfo

                    text: info ? (info.below || "") : ""

                    color: Qt.rgba(1, 1, 1, 0.85)
                    font.family: "Formula1"
                    font.pixelSize: 18
                    font.bold: true
                    visible: text.length > 0
                }
            }

            // ==========================================================
            // MINIMAL BADGE  (broadcast-style: turn number + corner name,
            // no progress bar)
            // ==========================================================
            Rectangle {
                id: minimalBg
                anchors.centerIn: parent
                // Label widths are already capped (see below), so this simply wraps them in padding.
                width: Math.max(minimalPrimaryLabel.width, minimalSecondaryLabel.width) + 24
                height: minimalPrimaryLabel.implicitHeight + minimalSecondaryLabel.implicitHeight + 14
                color: Qt.rgba(0, 0, 0, 0.6)
                radius: 4
                visible: root.minOverlayStyle && minimalPrimaryLabel.text.length > 0

                readonly property real maxLabelWidth: root.minimalWidthCeiling - 24

                readonly property var info: infoGroup.displayedInfo
                readonly property bool hasSegment: !!info && (
                    (info.below && info.below.length > 0) || (info.above && info.above.length > 0)
                )

                // Turn label when present (corner), else the segment name (straight).
                // Normalizes the abbreviated single-turn form ("T10") to the full
                // form ("Turn 10") so it matches "Turn N" / "Turns N-M" / straight names.
                // While unlocked (user is positioning the overlay) with no live segment,
                // fall back to placeholder text so the badge stays visible to drag/resize.
                readonly property string primaryText: {
                    if (hasSegment) {
                        let raw = (info.below && info.below.length > 0) ? info.below : (info.above || "")
                        const abbrev = raw.match(/^T(\d+)$/)
                        if (abbrev) raw = "Turn " + abbrev[1]
                        return raw.toUpperCase()
                    }
                    return root.lockedMode ? "" : "TURN 1"
                }
                readonly property string secondaryText: {
                    if (hasSegment) return (info.below && info.below.length > 0) ? (info.above || "") : ""
                    return root.lockedMode ? "" : "Sample Corner"
                }

                Column {
                    anchors.centerIn: parent
                    spacing: 2

                    Text {
                        id: minimalPrimaryLabel
                        anchors.horizontalCenter: parent.horizontalCenter
                        width: Math.min(implicitWidth, minimalBg.maxLabelWidth)
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.WordWrap
                        maximumLineCount: 2
                        elide: Text.ElideRight
                        text: minimalBg.primaryText
                        color: "white"
                        font.family: "Formula1"
                        font.pixelSize: 22
                        font.bold: true
                    }

                    Text {
                        id: minimalSecondaryLabel
                        anchors.horizontalCenter: parent.horizontalCenter
                        width: Math.min(implicitWidth, minimalBg.maxLabelWidth)
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.WordWrap
                        maximumLineCount: 2
                        elide: Text.ElideRight
                        text: minimalBg.secondaryText
                        color: Qt.rgba(1, 1, 1, 0.85)
                        font.family: "Formula1"
                        font.pixelSize: 16
                        font.bold: false
                        visible: text.length > 0
                    }
                }
            }
        }

        // ==========================================================
        // PROGRESS BAR  (y=36, height=12)
        // ==========================================================
        Item {
            id: progressBarArea
            visible: !root.minOverlayStyle
            x: 12
            y: 36
            width: parent.width - 24
            height: 12

            // Animate the right-edge position rather than the fill width, so that
            // a sector-boundary jump in activeSectorStartFrac doesn't cause the
            // width behaviour to animate from the previous sector's large value.
            property real animatedRightEdge: width * root.progress
            Behavior on animatedRightEdge {
                NumberAnimation { duration: 80; easing.type: Easing.Linear }
            }

            // Track background
            Rectangle {
                anchors.fill: parent
                color: Qt.rgba(1, 1, 1, 0.18)
                radius: 4
            }

            // Sector 1 fill — shown as completed when car is in sector 2 or 3
            Rectangle {
                anchors.top: parent.top
                anchors.bottom: parent.bottom
                anchors.left: parent.left
                color: root.completedSector1Color
                radius: 4
                visible: root.sectorsInfo !== null && root.currentSector > 1
                width: root.sectorsInfo && root.circuitLength > 0
                    ? progressBarArea.width * (root.sectorsInfo.s1 / root.circuitLength)
                    : 0
            }

            // Sector 2 fill — shown as completed when car is in sector 3
            Rectangle {
                anchors.top: parent.top
                anchors.bottom: parent.bottom
                color: root.completedSector2Color
                radius: 4
                visible: root.sectorsInfo !== null && root.currentSector > 2
                x: root.sectorsInfo && root.circuitLength > 0
                    ? progressBarArea.width * (root.sectorsInfo.s1 / root.circuitLength)
                    : 0
                width: root.sectorsInfo && root.circuitLength > 0
                    ? progressBarArea.width * ((root.sectorsInfo.s2 - root.sectorsInfo.s1) / root.circuitLength)
                    : 0
            }

            // Active sector fill — white, from current sector start to current position
            Rectangle {
                id: activeSectorFill
                anchors.top: parent.top
                anchors.bottom: parent.bottom
                color: "white"
                radius: 4
                x: progressBarArea.width * root.activeSectorStartFrac
                width: Math.max(0, progressBarArea.animatedRightEdge - x)
            }

            // Border overlay — drawn on top of all fills so the border is visible everywhere
            Rectangle {
                anchors.fill: parent
                color: "transparent"
                radius: 4
                border.color: "black"
                border.width: 1
            }

            // Sector boundary dividers (only when sectorsInfo is available)
            Repeater {
                model: root.sectorsInfo ? 2 : 0
                delegate: Rectangle {
                    id: sectorDivider
                    required property int index

                    readonly property real frac: {
                        if (!root.sectorsInfo || root.circuitLength <= 0) return 0
                        return sectorDivider.index === 0
                            ? root.sectorsInfo.s1 / root.circuitLength
                            : root.sectorsInfo.s2 / root.circuitLength
                    }

                    x: progressBarArea.width * sectorDivider.frac - 1
                    anchors.top: parent.top
                    anchors.topMargin: -3
                    anchors.bottom: parent.bottom
                    anchors.bottomMargin: -3
                    width: 2
                    color: "black"
                    radius: 1
                }
            }

            // Cars on track: a fixed pool, painted in Python's order (the ref car last, so on top)
            Repeater {
                id: carPool
                model: root.maxCars
                delegate: Rectangle {
                    id: carDot
                    required property int index

                    property real lapDist: 0
                    property bool snap: false
                    property color teamColor: "#808080"
                    property bool isRef: false

                    readonly property real frac: root.circuitLength > 0
                        ? Math.min(1.0, Math.max(0.0, lapDist / root.circuitLength))
                        : 0
                    readonly property int diameter: isRef ? 24 : 18

                    visible: false
                    width: diameter
                    height: diameter
                    radius: diameter / 2
                    x: progressBarArea.width * frac - width / 2
                    Behavior on x {
                        enabled: !carDot.snap
                        NumberAnimation { duration: 80; easing.type: Easing.Linear }
                    }
                    y: (progressBarArea.height - height) / 2
                    color: teamColor
                    border.width: isRef ? 2 : 1
                    border.color: isRef ? root.refRingColor : Qt.darker(teamColor, 1.8)
                }
            }

            // Current position marker (diamond). Replaced by the ref car's circle while cars are shown
            Canvas {
                id: positionMarker
                visible: root.cars.length === 0
                width: 14
                height: 14
                anchors.verticalCenter: parent.verticalCenter

                x: progressBarArea.width * root.progress - width / 2
                Behavior on x {
                    NumberAnimation { duration: 80; easing.type: Easing.Linear }
                }

                onPaint: {
                    var ctx = getContext("2d")
                    ctx.clearRect(0, 0, width, height)
                    ctx.beginPath()
                    ctx.moveTo(width / 2, 0)
                    ctx.lineTo(width, height / 2)
                    ctx.lineTo(width / 2, height)
                    ctx.lineTo(0, height / 2)
                    ctx.closePath()
                    ctx.fillStyle = "white"
                    ctx.fill()
                    ctx.strokeStyle = "black"
                    ctx.lineWidth = 1.5
                    ctx.stroke()
                }

                Component.onCompleted: requestPaint()
            }
        }
    }
}
