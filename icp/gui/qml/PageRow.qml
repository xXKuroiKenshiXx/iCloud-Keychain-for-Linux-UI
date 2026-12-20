import QtQuick
import QtQuick.Layouts

// One row of a PageSection: icon, title with an optional description, controls on the right.
Item {
    id: row
    property string icon
    property string title
    property string detail: ""
    property bool last: false
    default property alias controls: controlRow.data
    Layout.fillWidth: true
    implicitHeight: Math.max(58, texts.implicitHeight + 26)

    Icon { id: rowIcon; name: row.icon; size: 20; color: Theme.accent; anchors.left: parent.left; anchors.leftMargin: 16; anchors.verticalCenter: parent.verticalCenter }
    ColumnLayout {
        id: texts
        anchors.left: rowIcon.right
        anchors.leftMargin: 14
        anchors.right: controlRow.left
        anchors.rightMargin: 14
        anchors.verticalCenter: parent.verticalCenter
        spacing: 2
        Text { Layout.fillWidth: true; text: row.title; color: Theme.text; font.pixelSize: 14; elide: Text.ElideRight }
        Text {
            visible: row.detail !== ""
            Layout.fillWidth: true
            text: row.detail
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            maximumLineCount: 3
            elide: Text.ElideRight
            color: Theme.secondary(0.6); font.pixelSize: 12; lineHeight: 1.15
        }
    }
    RowLayout {
        id: controlRow
        anchors.right: parent.right
        anchors.rightMargin: 14
        anchors.verticalCenter: parent.verticalCenter
        spacing: 8
    }
    Rectangle {
        visible: !row.last
        anchors.left: texts.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        height: 1
        color: Theme.overlay(0.08)
    }
}
