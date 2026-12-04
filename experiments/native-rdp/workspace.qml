// SPDX-License-Identifier: MIT
import QtQuick
import QtQuick.Controls
import Quickshell
import Quickshell.Wayland

ShellRoot {
    PanelWindow {
        anchors { top: true; left: true; right: true }
        implicitHeight: 32
        exclusiveZone: implicitHeight
        color: "#20242b"
        WlrLayershell.namespace: "oe-lab-workspace"

        Row {
            anchors.left: parent.left
            anchors.leftMargin: 8
            anchors.verticalCenter: parent.verticalCenter
            spacing: 8

            Button {
                text: "Terminal"
                height: 28
                onClicked: Quickshell.execDetached(["/usr/bin/bash", "/lab/workspace-app.sh", "terminal"])
            }
            Button {
                text: "Editor"
                height: 28
                onClicked: Quickshell.execDetached(["/usr/bin/bash", "/lab/workspace-app.sh", "editor"])
            }
        }

        Text {
            anchors.right: parent.right
            anchors.rightMargin: 12
            anchors.verticalCenter: parent.verticalCenter
            text: "Independent lab · " + Qt.formatTime(clock.date, "HH:mm")
            color: "#ffffff"
        }
        SystemClock { id: clock; precision: SystemClock.Minutes }
    }
}
