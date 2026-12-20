import QtQuick
import QtQuick.Layouts

// A titled group of PageRows on a rounded inset card (Settings and Browsers).
ColumnLayout {
    id: section
    property string title
    default property alias rows: inner.data
    Layout.fillWidth: true
    spacing: 8
    Text {
        text: section.title
        color: Theme.secondary(0.6); font.pixelSize: 12; font.weight: Font.DemiBold
        font.capitalization: Font.AllUppercase; font.letterSpacing: 0.6
        Layout.leftMargin: 4
    }
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: inner.implicitHeight
        radius: 16
        color: Theme.inset(0.28)
        border.width: 1
        border.color: Theme.overlay(0.10)
        ColumnLayout { id: inner; width: parent.width; spacing: 0 }
    }
}
