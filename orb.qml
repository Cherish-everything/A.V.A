import QtQuick
import QtQuick.Effects
import QtQuick.Controls

Window {
    id: mainwindow
    width: 360; height: 360
    visible: true
    color: "transparent"
    flags: Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
    opacity: 0

    Component.onCompleted: {
        generateAvaSegments()
        mainwindow.opacity = 1
        bootTimer.start()
    }

    property var avaSegments: []
    property real bootProgress: 0.0 // 0.0 -> 1.0 multi-stage cinematic boot sequence

    function generateAvaSegments() {
        var segs = []
        var angle = 0
        while (angle < Math.PI * 2) {
            var isLong = Math.random() < 0.28
            var len = isLong ? (0.2 + Math.random() * 0.4) : (0.015 + Math.random() * 0.05)
            var gap = isLong ? (0.04 + Math.random() * 0.08) : (0.01 + Math.random() * 0.04)
            
            // Scattered starting offset for assembly
            var radiusOffset = 120 + (Math.random() - 0.5) * 65
            var thick = isLong ? (2.5 + Math.random() * 4.0) : (1.0 + Math.random() * 2.2)
            var alpha = 0.5 + Math.random() * 0.5
            
            segs.push({ start: angle, end: angle + len, radius: radiusOffset, thickness: thick, opacity: alpha, long: isLong })
            angle += len + gap
        }
        avaSegments = segs
    }

    // ---------- BOOT TIMER ----------
    Timer {
        id: bootTimer
        interval: 30
        running: true
        repeat: true
        onTriggered: {
            bootProgress += 0.008
            if (bootProgress >= 1.0) {
                bootProgress = 1.0
                running = false
            }
            avaCanvas.requestPaint()
        }
    }

    // Rotational assembly
    RotationAnimation {
        id: bootRotation
        target: avaCanvas
        property: "rotation"
        from: 240; to: 0
        duration: 3500
        easing.type: Easing.OutExpo
        running: bootProgress < 1.0
    }

    // ---------- UI CONTAINER ----------
    Item {
        id: contentGroup
        width: 360; height: 360
        anchors.centerIn: parent

        Rectangle {
            id: orbShape
            width: 240; height: 240
            radius: width / 2
            anchors.centerIn: parent
            color: '#74538ff6'
            opacity: bootProgress < 0.7 ? 0.0 : (bootProgress - 0.7) / 0.3
            visible: false
        }

        MultiEffect {
            source: orbShape
            anchors.fill: orbShape
            autoPaddingEnabled: true
            opacity: orbShape.opacity
            visible: opacity > 0
            shadowEnabled: false
            shadowColor: "#7568ff"
            shadowBlur: 1.0
            shadowScale: 1.1
            shadowOpacity: orbShape.opacity
        }

        Item {
            anchors.fill: orbShape
            DragHandler {
                target: null
                onActiveChanged: if (active) mainwindow.startSystemMove()
            }
        }

        // A.V.A Core Canvas: Multi-stage assembly (Fragments -> Rim Draw -> Background Fade)
        Canvas {
            id: avaCanvas
            width: 360; height: 360
            anchors.centerIn: parent
            transformOrigin: Item.Center

            onPaint: {
                var ctx = getContext("2d")
                ctx.clearRect(0, 0, width, height)
                ctx.save()
                ctx.translate(width / 2, height / 2)

                // Stage 1: Fragments piece together (bootProgress 0.0 to 0.5)
                var assembleProgress = Math.min(1.0, bootProgress / 0.5)
                
                if (bootProgress < 0.85) {
                    for (var i = 0; i < avaSegments.length; i++) {
                        var s = avaSegments[i]
                        var currentRadius = s.radius + (120 - s.radius) * assembleProgress

                        ctx.beginPath()
                        ctx.lineWidth = s.thickness
                        // Fade out fragments cleanly as the rim takes over
                        var segAlpha = s.opacity * (1.0 - Math.max(0, (bootProgress - 0.55) / 0.3))
                        if (segAlpha <= 0) continue;

                        ctx.strokeStyle = (i % 4 === 0) ? "rgba(255, 255, 255, " + segAlpha + ")" 
                                                        : "rgba(0, 136, 255, " + segAlpha + ")"
                        ctx.arc(0, 0, currentRadius, s.start, s.end)
                        ctx.stroke()
                    }
                }

                // Stage 2: Glow rim draws itself around the circle (bootProgress 0.4 to 0.85)
                if (bootProgress >= 0.35 && bootProgress < 1.0) {
                    var rimProgress = Math.min(1.0, (bootProgress - 0.35) / 0.5)
                    var drawAngle = rimProgress * Math.PI * 2
                    ctx.lineCap = "round"

                    // Cyan outer glow trace
                    ctx.beginPath()
                    ctx.lineWidth = 6.0
                    ctx.strokeStyle = "rgba(0, 136, 255, 0.15)"
                    ctx.arc(0, 0, 120, -Math.PI / 2, -Math.PI / 2 + drawAngle)
                    ctx.stroke()

                    // mid glow layer
                    ctx.lineWidth = 6
                    ctx.strokeStyle = "rgba(0, 136, 255, 0.5)"
                    ctx.stroke()

                    // White core rim draw
                    ctx.beginPath()
                    ctx.lineWidth = 2.5
                    ctx.strokeStyle = "#FFFFFF"
                    ctx.arc(0, 0, 120, -Math.PI / 2, -Math.PI / 2 + drawAngle)
                    ctx.stroke()

                }

                // Stage 3 & Steady State: Solid permanent clean rim
                if (bootProgress >= 1.0) {
                    ctx.beginPath()
                    ctx.lineWidth = 2.5
                    ctx.strokeStyle = "#FFFFFF"
                    ctx.arc(0, 0, 120, 0, Math.PI * 2)
                    ctx.stroke()
                }

                ctx.restore()
            }
        }

        // Circular waveform visualizer (fades in with background)
        Canvas {
            id: waveformCanvas
            width: 360; height: 360
            anchors.centerIn: parent
            opacity: bootProgress < 0.7 ? 0.0 : (bootProgress - 0.7) / 0.3
            
            property real targetAudioLevel: 0
            property real audioLevel: 0
            property int segments: 128
            property real baseRadius: 120
            property real maxAmplitude: 45
            property real animationTime: 0

            Behavior on audioLevel {
                NumberAnimation { duration: 100; easing.type: Easing.OutQuad }
            }

            onTargetAudioLevelChanged: {
                audioLevel = targetAudioLevel
            }

            onAudioLevelChanged: requestPaint()

            onPaint: {
                var ctx = getContext("2d")
                ctx.clearRect(0, 0, width, height)
                ctx.save()
                ctx.translate(width / 2, height / 2)

                var level = audioLevel
                var baseR = waveformCanvas.baseRadius

                ctx.beginPath()

                if (level < 0.01) {
                    ctx.arc(0, 0, baseR, 0, Math.PI * 2)
                } else {
                    var segs = waveformCanvas.segments
                    var maxAmp = waveformCanvas.maxAmplitude
                    var animTime = waveformCanvas.animationTime * 0.002

                    for (var i = 0; i <= segs; i++) {
                        var angle = (i / segs) * Math.PI * 2
                        
                        var noise1 = Math.sin(i * 0.3 + animTime * 4.0)
                        var noise2 = Math.cos(i * 0.7 - animTime * 3.0)
                        var noise3 = Math.sin(i * 1.2 + animTime * 5.5)
                        
                        var combinedNoise = (noise1 + noise2 + noise3 + 3) / 6.0
                        var spike = Math.pow(combinedNoise, 1.6) * maxAmp * Math.max(0.15, level)
                        
                        var r = baseR + spike
                        var x = Math.cos(angle) * r
                        var y = Math.sin(angle) * r
                        
                        if (i === 0) ctx.moveTo(x, y)
                        else ctx.lineTo(x, y)
                    }
                    ctx.closePath()
                }

                // 1. Outer soft bloom
                ctx.lineWidth = 14
                ctx.strokeStyle = "rgba(0, 136, 255, 0.15)"
                ctx.stroke()

                // 2. Mid glow layer
                ctx.lineWidth = 6
                ctx.strokeStyle = "rgba(0, 136, 255, 0.5)"
                ctx.stroke()

                // 3. Core bright line
                ctx.lineWidth = 2.5
                ctx.strokeStyle = "#FFFFFF"
                ctx.stroke()

                ctx.restore()
            }

            Timer {
                interval: 33
                running: waveformCanvas.audioLevel > 0.01
                repeat: true
                onTriggered: {
                    waveformCanvas.animationTime += 33
                    waveformCanvas.requestPaint()
                }
            }
        }

        // Inner UI text & textfield fade in during final stage
        Column {
            anchors.centerIn: orbShape
            spacing: 8
            opacity: bootProgress < 0.7 ? 0.0 : (bootProgress - 0.7) / 0.3

            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                text: "A.V.A"
                font.pixelSize: 15; font.bold: true
                color: "white"
            }

            Text {
                id: resultText
                anchors.horizontalCenter: parent.horizontalCenter
                width: 170
                height: 90
                wrapMode: Text.Wrap
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
                fontSizeMode: Text.Fit
                minimumPixelSize: 9
                font.pixelSize: 14
                elide: Text.ElideRight
                color: '#c8e6fe'
                text: "Listening..."
            }

            // Rounded TextField
            TextField {
                id: inputField
                anchors.horizontalCenter: parent.horizontalCenter
                width: 160
                height: 32
                color: "black"
                placeholderText: "Enter text"
                placeholderTextColor: '#6375ad'
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
                
                background: Rectangle {
                    color: '#d1d4ff'
                    radius: 16
                    border.width: 0
                    anchors.bottomMargin: 20
                }
                
                onAccepted: mainwindow.send()
            }
        }

        // Screen-tone dot gradient that follows the cursor while dragging over the orb
        Canvas {
            id: dragOverlayCanvas
            width: 240; height: 240
            anchors.centerIn: orbShape
            visible: dropArea.containsDrag
            opacity: bootProgress < 0.7 ? 0.0 : (bootProgress - 0.7) / 0.3

            property real cursorX: width / 2
            property real cursorY: height / 2
            property real toneRadius: 115
            property real gridStep: 7
            property real maxDotR: 2.6

            onCursorXChanged: requestPaint()
            onCursorYChanged: requesbtPaint()
            onVisibleChanged: if (visible) requestPaint()

            onPaint: {
                var ctx = getContext("2d")
                ctx.clearRect(0, 0, width, height)

                ctx.save()
                ctx.beginPath()
                ctx.arc(width / 2, height / 2, width / 2, 0, Math.PI * 2)
                ctx.clip()

                for (var y = gridStep / 2; y < height; y += gridStep) {
                    var rowShift = (Math.floor(y / gridStep) % 2 === 1) ? (gridStep * 0.5) : 0
                    for (var x = gridStep / 2 + rowShift; x < width; x += gridStep) {
                        var dx = x - cursorX
                        var dy = y - cursorY
                        var dist = Math.sqrt(dx * dx + dy * dy)
                        if (dist >= toneRadius) continue

                        var falloff = Math.pow(1.0 - (dist / toneRadius), 1.45)
                        var r = falloff * maxDotR
                        if (r < 0.35) continue

                        ctx.beginPath()
                        ctx.arc(x, y, r, 0, Math.PI * 2)
                        ctx.fillStyle = "rgba(172, 240, 255, " + (0.22 + falloff * 0.65) + ")"
                        ctx.fill()
                    }
                }

                ctx.restore()
            }
        }

        Rectangle {
            id: dropBurst
            width: 240; height: 240
            radius: width / 2
            anchors.centerIn: orbShape
            color: "transparent"
            border.width: 4
            border.color: "#FFFFFF"
            opacity: 0
            scale: 1.0
        }

        ParallelAnimation {
            id: dropSuccessAnim
            NumberAnimation {
                target: dropBurst
                property: "scale"
                from: 1.0; to: 1.38
                duration: 450
                easing.type: Easing.OutCubic
            }
            SequentialAnimation {
                NumberAnimation { target: dropBurst; property: "opacity"; from: 0.0; to: 0.95; duration: 80 }
                NumberAnimation { target: dropBurst; property: "opacity"; from: 0.95; to: 0.0; duration: 370; easing.type: Easing.OutQuad }
            }
            SequentialAnimation {
                NumberAnimation { target: contentGroup; property: "scale"; to: 0.95; duration: 90; easing.type: Easing.OutQuad }
                NumberAnimation { target: contentGroup; property: "scale"; to: 1.0; duration: 260; easing.type: Easing.OutBack }
            }
        }

        DropArea {
            id: dropArea
            anchors.fill: orbShape
            keys: ["text/uri-list"]

            onEntered: function(drag) {
                dragOverlayCanvas.cursorX = drag.x
                dragOverlayCanvas.cursorY = drag.y
            }

            onPositionChanged: function(drag) {
                dragOverlayCanvas.cursorX = drag.x
                dragOverlayCanvas.cursorY = drag.y
            }

            onDropped: function(drop) {
                if (drop.hasUrls && drop.urls.length > 0) {
                    backend.handle_dropped_file(drop.urls[0].toString())
                    resultText.text = "File staged in sandbox."
                    dropSuccessAnim.start()
                    drop.acceptProposedAction()
                }
            }
        }
    }

    function send() {
        var text = inputField.text
        if (text.trim() === "") return
        inputField.text = ""
        resultText.text = "thinking..."
        backend.process_data(text)
    }

    Connections {
        target: backend
        function onReplyReady(text) { resultText.text = text }
        function onLevelChanged(level) { waveformCanvas.audioLevel = level }
    }

    Shortcut {
        sequence: "Escape"
        onActivated: Qt.quit()
    }
}