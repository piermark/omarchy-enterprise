// SPDX-License-Identifier: MIT
import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import Quickshell.Services.Greetd
import "file:///usr/share/omarchy/default/splash/ui"

// Omarchy Enterprise login screen for greetd, on Omarchy 4.6's own login screen: the same window
// (Splash.qml), field, keys, colours and layouts, imported from Omarchy, so it looks and types exactly
// like it. What it adds is the account: the field first takes the user name (local, user@domain or
// DOMAIN\user), shown in clear, then the password. The name is resolved through NSS (getent) to the
// account's canonical name before greetd's PAM service (omarchy-enterprise-login) checks it.
// Escape on the password goes back to the name. Derived from Omarchy's ui/greeter.qml (MIT).
ShellRoot {
  id: root

  readonly property var session: ["/usr/share/omarchy/default/splash/login-session"]
  readonly property bool italian: Qt.locale().name.startsWith("it")

  // Splash.qml shows the field while phase is "password", the bar while "progress".
  property string phase: "password"
  // "user" or "secret": which of the two the field is editing.
  property string step: "user"
  // Where a plain name signs in: the domain (written by `login-screen enable` into
  // /etc/omarchy-enterprise/login-screen.conf, exported by the launcher) or this computer.
  // Tab on the name, or a click on the label under the field, switches. A name with @ or \ is
  // taken as written whichever is chosen.
  readonly property string domainLabel: Quickshell.env("OE_LOGIN_DOMAIN_LABEL") ?? ""
  readonly property string domainSuffix: Quickshell.env("OE_LOGIN_DOMAIN_SUFFIX") ?? ""
  readonly property bool hasDomain: domainLabel !== "" && domainSuffix !== ""
  property bool useDomain: hasDomain && (Quickshell.env("OE_LOGIN_DEFAULT") ?? "domain") !== "local"
  readonly property string bannerTitle: Quickshell.env("OE_LOGIN_BANNER_TITLE") ?? ""
  readonly property string bannerText: (Quickshell.env("OE_LOGIN_BANNER_TEXT") ?? "").replace(/\\n/g, "\n")
  readonly property bool hasBanner: bannerText !== ""
  readonly property string targetLabel: useDomain ? domainLabel : (italian ? "Questo computer" : "This computer")
  property string user: ""
  property string pending: ""
  property real progress: 0
  property string message: userPrompt()

  function userPrompt() {
    if (!hasDomain) return italian ? "Utente" : "User"
    if (italian) return useDomain ? "Utente di dominio  ·  Tab: questo computer" : "Utente locale  ·  Tab: dominio " + domainLabel
    return useDomain ? "Domain user  ·  Tab: this computer" : "Local user  ·  Tab: domain " + domainLabel
  }

  function switchTarget() {
    if (!hasDomain || phase !== "password") return
    useDomain = !useDomain
    if (step === "secret") askUser(userPrompt())
    else message = userPrompt()
  }

  // The name is shown as typed; the eye and its timeout do not hide it.
  readonly property Password account: Password {
    editable: root.phase === "password" && root.step === "user"
    revealed: true
    revealTimeoutMs: 2147483647
    // Tab (Splash.qml: toggle reveal) switches domain / this computer; the name stays shown.
    onRevealedChanged: if (!revealed) {
      revealed = true
      root.switchTarget()
    }
  }
  readonly property Password secret: Password {
    editable: root.phase === "password" && root.step === "secret"
  }
  // What Splash.qml edits and draws.
  property Password password: account

  readonly property Layouts layouts: Layouts {
    layout: Quickshell.env("OMARCHY_SPLASH_XKBLAYOUT") ?? ""
    variant: Quickshell.env("OMARCHY_SPLASH_XKBVARIANT") ?? ""
    onIndexChanged: {
      switchLayout.command = ["hyprctl", "switchxkblayout", "all", String(index)]
      switchLayout.running = true
    }
  }

  Process {
    id: switchLayout
  }

  readonly property var colors: theme.colors

  function askUser(text) {
    step = "user"
    password = account
    secret.take()
    message = text
  }

  function askSecret(text) {
    step = "secret"
    password = secret
    message = text
  }

  function dismiss() {
    if (step === "secret") {
      askUser(userPrompt())
    } else {
      account.clear()
    }
  }

  function submit() {
    if (phase !== "password") return
    if (step === "user") {
      const typed = account.text.trim()
      if (typed === "") return
      const qualified = typed.includes("@") || typed.includes("\\")
      if (qualified || !hasDomain) {
        lookup.command = ["getent", "passwd", "--", typed]
      } else if (useDomain) {
        lookup.command = ["getent", "passwd", "--", typed + "@" + domainSuffix]
      } else {
        // This computer: local accounts only.
        lookup.command = ["getent", "-s", "files", "passwd", "--", typed]
      }
      lookup.found = ""
      lookup.running = true
      return
    }
    if (!Greetd.available) {
      refuse(italian ? "Servizio di accesso non disponibile" : "Sign-in service not available")
      return
    }
    pending = secret.take()
    phase = "progress"
    message = ""
    fakeProgress.restart()
    Greetd.createSession(user)
  }

  // The account's canonical name (field 1 of its passwd entry): pam_sss and logind then see the same
  // name whichever form was typed.
  Process {
    id: lookup
    property string found: ""
    stdout: SplitParser {
      onRead: line => lookup.found = line.split(":")[0]
    }
    onExited: (code, status) => {
      if (code === 0 && found !== "") {
        root.user = found
        root.askSecret((root.italian ? "Password di " : "Password for ") + found)
      } else {
        root.account.failed = true
        root.message = root.italian ? "Utente sconosciuto" : "Unknown user"
      }
    }
  }

  function showPointer() {
    pointerOn.running = true
  }

  Process {
    id: pointerOn
    command: ["hyprctl", "eval", "hl.config({ cursor = { invisible = false } })"]
  }

  function refuse(text) {
    pending = ""
    phase = "password"
    fakeProgress.stop()
    progress = 0
    askSecret(text)
    secret.failed = true
  }

  Connections {
    target: Greetd

    function onAuthMessage(message, error, responseRequired, echoResponse) {
      if (!responseRequired) {
        // PAM information (an expiring password, say): shown once the attempt is over.
        if (message !== "") root.message = message
        return
      }
      // PAM asks for the password once; a second question (a new password for an expired one)
      // has no answer here: the password is changed on a domain computer.
      if (root.pending === "") {
        Greetd.cancelSession()
        root.refuse(message !== "" ? message : (root.italian ? "Richiesta non gestita: cambia la password da un altro computer" : "Request not supported: change the password on another computer"))
        return
      }
      Greetd.respond(root.pending)
      root.pending = ""
    }

    function onReadyToLaunch() {
      Greetd.launch(root.session, [], true)
    }

    function onAuthFailure(message) {
      root.refuse(root.italian ? "Accesso non riuscito: utente o password errati" : "Sign-in failed: wrong user name or password")
    }

    function onError(error) {
      console.warn("greetd:", error)
      root.refuse(root.italian ? "Accesso non riuscito" : "Sign-in failed")
    }
  }

  SplashColors {
    id: theme
    path: "/var/lib/omarchy/login/colors"
  }

  NumberAnimation {
    id: fakeProgress
    target: root
    property: "progress"
    from: 0
    to: 0.7
    duration: 15000
    easing.type: Easing.OutQuad
  }

  Variants {
    model: Quickshell.screens

    Splash {
      required property var modelData
      screen: modelData
      shell: root
    }
  }

  // The sign-in target, clickable: a small layer of its own, created after Splash.qml's window so
  // it is drawn over it, without keyboard focus.
  Variants {
    model: root.hasDomain ? Quickshell.screens : []

    PanelWindow {
      required property var modelData
      screen: modelData
      visible: root.phase === "password"
      // Top-left corner: clear of the centred field and message, and of the keyboard layout
      // Splash.qml shows bottom-right, on any screen width.
      anchors.top: true
      anchors.left: true
      margins.top: 32
      margins.left: 32
      exclusionMode: ExclusionMode.Ignore
      WlrLayershell.layer: WlrLayer.Overlay
      WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
      WlrLayershell.namespace: "omarchy-enterprise-login-target"
      color: "transparent"
      implicitWidth: pill.width
      implicitHeight: pill.height

      Rectangle {
        id: pill
        width: label.implicitWidth + 32
        height: 34
        radius: 17
        color: "transparent"
        border.width: 1
        border.color: root.colors.foreground

        Text {
          id: label
          anchors.centerIn: parent
          text: (root.italian ? "Accedi a: " : "Sign in to: ") + root.targetLabel + "  ⇄"
          textFormat: Text.PlainText
          font.family: "Noto Sans Mono"
          font.pixelSize: 16
          color: root.colors.foreground
        }

        MouseArea {
          anchors.fill: parent
          cursorShape: Qt.PointingHandCursor
          onClicked: root.switchTarget()
        }
      }
    }
  }

  // Optional legal login banner: rendered only when configured via screen-lock policy.
  Variants {
    model: root.hasBanner ? Quickshell.screens : []

    PanelWindow {
      required property var modelData
      screen: modelData
      visible: root.phase === "password"
      anchors.bottom: true
      anchors.left: true
      margins.bottom: 32
      margins.left: 32
      exclusionMode: ExclusionMode.Ignore
      WlrLayershell.layer: WlrLayer.Overlay
      WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
      WlrLayershell.namespace: "omarchy-enterprise-login-banner"
      color: "transparent"
      implicitWidth: bannerBox.width
      implicitHeight: bannerBox.height

      Rectangle {
        id: bannerBox
        width: Math.min(540, Math.max(bannerCol.implicitWidth + 32, 260))
        height: bannerCol.implicitHeight + 24
        radius: 12
        color: "#cc111111"
        border.width: 1
        border.color: root.colors.foreground

        Column {
          id: bannerCol
          anchors.fill: parent
          anchors.margins: 12
          spacing: 4

          Text {
            visible: root.bannerTitle !== ""
            text: root.bannerTitle
            textFormat: Text.PlainText
            font.family: "Noto Sans Mono"
            font.pixelSize: 14
            font.bold: true
            color: root.colors.foreground
            wrapMode: Text.WordWrap
            width: parent.width
          }

          Text {
            text: root.bannerText
            textFormat: Text.PlainText
            font.family: "Noto Sans Mono"
            font.pixelSize: 13
            color: root.colors.foreground
            wrapMode: Text.WordWrap
            width: parent.width
          }
        }
      }
    }
  }
}
