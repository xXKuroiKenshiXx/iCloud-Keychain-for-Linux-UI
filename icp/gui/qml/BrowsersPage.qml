import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

// Browsers: the autofill extension in each browser on this computer. Installed browsers show
// what is left to set up; supported browsers that aren't installed are listed, dimmed, below.
Glass {
    id: root
    function tt(text) { return icp.tr(text, icp.languageRevision) }
    readonly property var installed: icp.browsers.filter(b => b.installed)
    readonly property var missing: icp.browsers.filter(b => !b.installed)

    onVisibleChanged: if (visible) icp.refreshBrowsers()

    Flickable {
        anchors.fill: parent
        anchors.margins: 28
        contentHeight: page.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { contentItem: Rectangle { implicitWidth: 5; radius: 3; color: Theme.overlay(0.28) } }

        ColumnLayout {
            id: page
            width: parent.width
            spacing: 22

            RowLayout {
                Layout.fillWidth: true
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Text { text: root.tt("Browsers"); color: Theme.text; font.pixelSize: 26; font.weight: Font.Bold }
                    Text {
                        Layout.fillWidth: true
                        text: root.tt("Fill in passwords and verification codes from your iCloud Keychain in your browsers.")
                        wrapMode: Text.WordWrap
                        color: Theme.secondary(0.6); font.pixelSize: 13
                    }
                }
                GlassButton { compact: true; icon: "sync"; text: root.tt("Scan Again"); onClicked: icp.refreshBrowsers() }
            }

            // ------------------------------------------------------------ paired
            PageSection {
                title: root.tt("Paired Browsers")
                PageRow {
                    icon: "lock"
                    title: root.tt("Pair a browser")
                    detail: root.tt("The extension asks for a code the first time you use it. The code appears here by itself.")
                    last: icp.pairedBrowsers.length === 0
                    GlassButton { compact: true; text: root.tt("Show Code"); onClicked: icp.startPairing() }
                }
                Repeater {
                    model: icp.pairedBrowsers
                    delegate: PageRow {
                        required property var modelData
                        required property int index
                        icon: "check"
                        title: modelData.browser
                        detail: root.tt("Paired {date}").replace("{date}", new Date(modelData.paired * 1000).toLocaleDateString())
                        last: index === icp.pairedBrowsers.length - 1
                        GlassButton { compact: true; destructive: true; text: root.tt("Remove"); onClicked: icp.forgetBrowser(modelData.id) }
                    }
                }
            }

            // ------------------------------------------------------------ installed
            PageSection {
                title: root.tt("On This Computer")
                Repeater {
                    model: root.installed
                    delegate: PageRow {
                        id: browserRow
                        required property var modelData
                        required property int index
                        readonly property bool firefox: modelData.family === "firefox"
                        readonly property bool needsExtension: modelData.connected && modelData.sandboxOk && modelData.extension !== "installed"
                        icon: "globe"
                        title: modelData.name
                        detail: modelData.step
                        last: index === root.installed.length - 1

                        Rectangle {
                            implicitWidth: chip.implicitWidth + 16
                            implicitHeight: 22
                            radius: 11
                            color: modelData.ready ? Qt.rgba(0.37, 0.84, 0.56, 0.18) : Theme.overlay(0.08)
                            Text {
                                id: chip
                                anchors.centerIn: parent
                                text: modelData.ready ? root.tt("Ready") : modelData.connected ? root.tt("Connected") : root.tt("Not connected")
                                color: modelData.ready ? "#5fd68e" : Theme.secondary(0.7)
                                font.pixelSize: 11; font.weight: Font.DemiBold
                            }
                        }
                        GlassButton {
                            visible: modelData.flatpakCommand !== ""
                            compact: true
                            text: root.tt("Copy Command")
                            onClicked: icp.copyText(modelData.flatpakCommand)
                        }
                        GlassButton {
                            visible: browserRow.firefox && modelData.connected && (modelData.keep === "system" || (modelData.keep === "pref" && !modelData.unsignedOk))
                            compact: true
                            text: root.tt("Keep Installed")
                            onClicked: icp.keepInstalled(modelData.key)
                        }
                        GlassButton {
                            visible: browserRow.needsExtension && modelData.canOpen
                            compact: true
                            prominent: true
                            text: root.tt("Install Extension")
                            onClicked: icp.installExtension(modelData.key)
                        }
                        GlassButton {
                            visible: browserRow.needsExtension
                            compact: true
                            icon: "folder"
                            text: root.tt("Copy Folder")
                            onClicked: icp.copyExtensionFolder()
                        }
                        GlassButton {
                            compact: true
                            prominent: !modelData.connected
                            text: modelData.connected ? root.tt("Disconnect") : root.tt("Connect")
                            onClicked: modelData.connected ? icp.disconnectBrowser(modelData.key) : icp.connectBrowser(modelData.key)
                        }
                    }
                }
                PageRow {
                    visible: root.installed.length === 0
                    last: true
                    icon: "warn"
                    title: root.tt("No supported browsers found")
                    detail: root.tt("Install one of the browsers below, then click Scan Again.")
                }
            }

            // ------------------------------------------------------------ supported, not installed
            PageSection {
                visible: root.missing.length > 0
                title: root.tt("Also Supported")
                Repeater {
                    model: root.missing
                    delegate: PageRow {
                        required property var modelData
                        required property int index
                        opacity: 0.45
                        icon: "globe"
                        title: modelData.name
                        detail: modelData.step
                        last: index === root.missing.length - 1
                    }
                }
            }
        }
    }
}
