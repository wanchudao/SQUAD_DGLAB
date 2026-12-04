import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
ColumnLayout {
    id: root
    property var view: ({})
    property var config: ({})
    property string selectedAddress: config.lan_ip || ""
    property bool revealCode: false
    property var sharingEdit: null
    property var addressEdit: null
    property var codeEdit: null
    readonly property var sharedSettings: config.vehicle_share || ({})
    readonly property string role: config.vehicle_role || "local"
    readonly property bool vehicleMode: config.operation_mode === "vehicle"
    readonly property bool receiver: vehicleMode && role === "gunner"
    readonly property bool driver: vehicleMode && role === "driver"
    readonly property bool appliedSharing: sharedSettings.enabled === true
    readonly property bool sharingEnabled: sharingEdit === null ? appliedSharing : sharingEdit
    readonly property bool sharingDirty: sharingEnabled !== appliedSharing
    readonly property string savedAddress: sharedSettings.peer_address || ""
    readonly property string savedCode: sharedSettings.pair_code || ""
    readonly property string peerAddress: addressEdit === null ? savedAddress : addressEdit
    readonly property string enteredCode: codeEdit === null ? savedCode : codeEdit
    readonly property bool credentialsFilled: peerAddress.trim().length > 0 && enteredCode.trim().length > 0
    readonly property bool credentialsDirty: peerAddress.trim() !== savedAddress || enteredCode.trim() !== savedCode
    readonly property bool shareRunning: view.shareRunning === true
    readonly property bool shareConnected: view.shareConnected === true
    readonly property string driverAddress: driver && shareRunning ? view.shareAddress || "" : ""
    readonly property string driverCode: driver && shareRunning ? view.shareCode || "" : ""
    readonly property bool canStartSharing: (driver || receiver) && appliedSharing && !sharingDirty
                                            && !bridge.busy && !shareRunning
                                            && (!receiver || (credentialsFilled && !credentialsDirty))
    signal runPageRequested()
    spacing: Theme.pageGap
    onConfigChanged: {
        selectedAddress = config.lan_ip || ""
        if (!sharingDirty) sharingEdit = null
        if (peerAddress.trim() === savedAddress) addressEdit = null
        if (enteredCode.trim() === savedCode) codeEdit = null
    }
    onRoleChanged: revealCode = false
    onVehicleModeChanged: revealCode = false
    onDriverCodeChanged: revealCode = false
    onVisibleChanged: if (!visible) revealCode = false

    function nextShareStep() {
        if (!vehicleMode) return "先切到载具模式，再到「运行」页选择并应用载具角色。"
        if (!driver && !receiver) return "请在「运行」页选择「驾驶员分享」或「炮手接收」，再点「应用角色」。"
        if (bridge.busy) return "正在处理，请稍候。"
        if (sharingDirty) return "点「应用共享开关」保存当前设置。"
        if (!appliedSharing) return "先打开「启用车况共享」，再点「应用共享开关」。"
        if (shareConnected) {
            const fresh = typeof view.shareAge === "number" && view.shareAge <= 1
            if (!fresh) return receiver ? "已连接驾驶员，等待有效 HUD。" : "炮手已连接，等待本机有效 HUD。"
            return receiver ? "已连接驾驶员，车况来自驾驶员端。" : "炮手已连接，车况正在共享。"
        }
        if (shareRunning) {
            if (view.shareError === "protocol_mismatch") return "两端的车况共享协议版本不兼容。请在两台电脑上使用相同版本。"
            if (view.shareError === "pair_code_rejected") {
                return receiver ? "驾驶员拒绝了配对码。请填写并保存驾驶员当前的配对码。" : "有炮手提交了无效配对码。请把本次配对码发给炮手。"
            }
            if (receiver && view.shareError === "peer_busy") return "驾驶员已被另一个炮手占用。请断开对方的共享连接后重试。"
            if (receiver && view.shareError === "handshake_rejected") return "驾驶员拒绝了连接。请确认两端版本相同、配对码正确，并且没有其他炮手连接。"
            if (receiver) return "正在连接驾驶员。请确认驾驶员已经开始共享。"
            if (!driverAddress) return "未找到共享地址。请在「APP 配对」中选择本机的局域网地址，再重新开始共享。"
            if (!driverCode) return "正在生成本次共享的配对信息。"
            return "把下面的共享地址和本次配对码发给炮手。"
        }
        if (receiver && !credentialsFilled) return "填入驾驶员提供的共享地址和本次配对码。"
        if (receiver && credentialsDirty) return "先点「保存接收信息」，再连接驾驶员。"
        return receiver ? "接收信息已保存，可以连接驾驶员。" : "现在可以开始共享。开始后会显示地址和配对码。"
    }

    component ShareCopy: Text {
        color: Theme.muted
        font.family: Theme.font
        font.pixelSize: Theme.fontSmall
        Layout.fillWidth: true
        wrapMode: Text.WrapAtWordBoundaryOrAnywhere
        lineHeight: 1.4
    }

    GridLayout {
        Layout.fillWidth: true
        columns: root.width < 820 ? 1 : 2
        columnSpacing: Theme.pageGap; rowSpacing: Theme.pageGap
        Rectangle {
            Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
            implicitHeight: appPair.implicitHeight + 48
            color: Theme.surface; radius:Theme.cardRadius
            ColumnLayout {
                id: appPair; x:24; y:24; width:parent.width-48; spacing:16
                RowLayout {
                    Layout.fillWidth:true
                    Text { text:"APP 配对"; color:Theme.text; font.family:Theme.font; font.pixelSize:Theme.fontSection; font.weight:Font.DemiBold; Layout.fillWidth:true }
                    Text { text:root.view.connectionLabel || "等待连接"; color:root.view.phoneReady ? Theme.good : Theme.muted; font.family:Theme.font; font.pixelSize:Theme.fontMicro }
                }
                Text { text:"手机与电脑连接同一局域网，在郊狼 APP 内扫码。"; color:Theme.muted; font.family:Theme.font; font.pixelSize:Theme.fontBody; Layout.fillWidth:true; wrapMode:Text.Wrap; lineHeight:1.4 }
                Rectangle {
                    Layout.alignment:Qt.AlignHCenter; Layout.preferredWidth:202; Layout.preferredHeight:202; color:root.view.qrUrl ? "#ffffff" : "#101416"; border.color:Theme.edge; radius:3
                    Image { objectName:"pairQr"; anchors.fill:parent; anchors.margins:8; source:root.view.qrUrl || ""; cache:false; fillMode:Image.PreserveAspectFit; smooth:false }
                    Text { anchors.centerIn:parent; visible:!root.view.qrUrl; text:"等待中继就绪"; color:Theme.faint; font.family:Theme.font; font.pixelSize:Theme.fontSmall }
                }
                Text { text:"局域网地址"; color:Theme.muted; font.family:Theme.font; font.pixelSize:Theme.fontBody }
                UiChoice { objectName:"lanAddress"; Layout.fillWidth:true; model:(bridge.addresses || []).map(function(entry) { return typeof entry === "string" ? {label:entry,value:entry} : entry }); selectedValue:root.selectedAddress; onChosen:value => root.selectedAddress=String(value) }
                UiButton { text:"应用局域网地址"; Layout.fillWidth:true; enabled:!bridge.busy && root.selectedAddress.length > 0 && root.selectedAddress !== root.config.lan_ip; onClicked:bridge.applyConfig({lan_ip:root.selectedAddress}) }
                Text { text:"二维码随实际中继与所选地址生成。APP 连接和车况共享独立显示。"; color:Theme.faint; font.family:Theme.font; font.pixelSize:Theme.fontSmall; Layout.fillWidth:true; wrapMode:Text.Wrap; lineHeight:1.5 }
            }
        }
        Rectangle {
            Layout.fillWidth:true; Layout.alignment:Qt.AlignTop
            implicitHeight:sharing.implicitHeight+48
            color:Theme.surface; radius:Theme.cardRadius
            ColumnLayout {
                id:sharing; x:24; y:24; width:parent.width-48; spacing:16
                RowLayout {
                    Layout.fillWidth:true
                    Text { text:"车况共享"; color:Theme.text; font.family:Theme.font; font.pixelSize:Theme.fontSection; font.weight:Font.DemiBold; Layout.fillWidth:true }
                    Text { text:root.receiver ? "炮手接收" : root.driver ? "驾驶员分享" : root.vehicleMode ? "本机驾驶" : "步兵模式"; color:Theme.accent; font.family:Theme.font; font.pixelSize:Theme.fontSmall }
                }
                ShareCopy {
                    text: root.driver
                          ? "驾驶员和炮手的电脑需在可互通的局域网。应用共享开关后开始共享，再把地址和配对码给炮手。仅共享车况时，驾驶员可不连接手机 APP。"
                          : root.receiver
                            ? "应用共享开关后，填写并保存驾驶员给你的地址和配对码，然后连接驾驶员。" + (root.config.gunner_receive_only ? "当前为纯接收，车况由驾驶员端提供。" : "如需纯接收，可在「运行」页选择并应用，无需在本机启动游戏。")
                            : "驾驶员可以共享本机车况，炮手用驾驶员给的地址和配对码接收。"
                }
                UiToggle {
                    objectName: "vehicleShareEnable"
                    Layout.fillWidth: true
                    text: "启用车况共享"
                    checkedValue: root.sharingEnabled
                    enabled: (root.driver || root.receiver) && !bridge.busy
                    onChanged: value => root.sharingEdit = value
                }
                UiButton {
                    objectName: "vehicleShareApply"
                    Layout.fillWidth: true
                    text: "应用共享开关"
                    visible: (root.driver || root.receiver) && root.sharingDirty
                    enabled: !bridge.busy
                    onClicked: bridge.applyConfig({vehicle_share: {enabled: root.sharingEnabled}})
                }
                ShareCopy {
                    objectName: "vehicleShareStatus"
                    visible: root.driver || root.receiver
                    text: root.view.shareLabel || "共享未启动"
                    color: root.shareConnected ? Theme.good : Theme.muted
                }
                Text { visible: root.driver || root.receiver; text:root.receiver ? "驾驶员共享地址" : "本机共享地址"; color:Theme.muted; font.family:Theme.font; font.pixelSize:Theme.fontBody }
                UiField {
                    objectName: "vehicleSharePeerAddress"
                    visible: root.driver || root.receiver
                    Layout.fillWidth: true
                    readOnly: !root.receiver
                    maximumLength: 512
                    placeholderText: root.receiver ? "粘贴驾驶员提供的共享地址" : "开始共享后显示"
                    text: root.receiver ? root.peerAddress : root.driverAddress
                    onTextEdited: root.addressEdit = text
                }
                UiButton { visible:root.driver; text:"复制共享地址"; quiet:true; buttonHeight:34; enabled:root.driverAddress.length > 0; onClicked:bridge.action("copy_share_address") }
                RowLayout {
                    visible: root.driver || root.receiver
                    Layout.fillWidth:true
                    Text { text:"配对码"; color:Theme.muted; font.family:Theme.font; font.pixelSize:Theme.fontBody; Layout.fillWidth:true }
                    UiButton { text:root.revealCode ? "隐藏" : "显示"; quiet:true; buttonHeight:34; enabled:(root.receiver ? root.enteredCode : root.driverCode).length > 0; onClicked:root.revealCode=!root.revealCode }
                }
                UiField {
                    objectName: "pairCode"
                    visible: root.driver || root.receiver
                    Layout.fillWidth: true
                    readOnly: !root.receiver
                    maximumLength: 512
                    inputMethodHints: Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
                    placeholderText: root.receiver ? "粘贴本次会话配对码" : "开始共享后显示"
                    echoMode: root.revealCode ? TextInput.Normal : TextInput.Password
                    text: root.receiver ? root.enteredCode : root.driverCode
                    onTextEdited: root.codeEdit = text
                }
                UiButton { visible:root.driver; text:"复制配对码"; quiet:true; buttonHeight:34; enabled:root.driverCode.length > 0; onClicked:bridge.action("copy_pair_code") }
                ShareCopy { visible: root.driver || root.receiver; text:"配对码仅用于本次会话，默认遮蔽。"; color: Theme.faint }
                UiButton {
                    objectName: "vehicleShareSaveCredentials"
                    visible: root.receiver
                    text: "保存接收信息"
                    Layout.fillWidth: true
                    enabled: !bridge.busy && root.appliedSharing && !root.sharingDirty && root.credentialsFilled && root.credentialsDirty
                    onClicked: {
                        bridge.applyConfig({vehicle_share: {peer_address: root.peerAddress.trim(), pair_code: root.enteredCode.trim()}})
                        root.revealCode = false
                    }
                }
                ShareCopy {
                    objectName: "vehicleShareNextStep"
                    text: root.nextShareStep()
                    color: root.shareConnected ? Theme.good : Theme.accent
                }
                Flow {
                    Layout.fillWidth:true
                    spacing:10
                    UiButton {
                        objectName: "vehicleShareStart"
                        text: root.receiver ? "连接驾驶员" : "开始共享"
                        primary: root.driver || root.receiver
                        enabled: root.canStartSharing
                        onClicked: bridge.action("share_start")
                    }
                    UiButton { visible: root.driver || root.receiver; text:"停止共享"; onClicked:bridge.action("share_stop") }
                    UiButton { visible: !root.driver && !root.receiver; text:"去运行页"; primary:true; onClicked:root.runPageRequested() }
                }
            }
        }
    }
    Rectangle {
        Layout.fillWidth:true; implicitHeight:permissions.implicitHeight+48
        color:Theme.surface; radius:Theme.cardRadius
        ColumnLayout {
            id:permissions; x:24; y:24; width:parent.width-48; spacing:16
            RowLayout {
                Layout.fillWidth:true
                Text { text:"局域网连接权限"; color:Theme.text; font.family:Theme.font; font.pixelSize:Theme.fontSection; font.weight:Font.DemiBold; Layout.fillWidth:true }
                UiButton { text:"检查状态"; quiet:true; buttonHeight:34; enabled:!bridge.busy; onClicked:bridge.action("permissions_status") }
            }
            Text { text:bridge.permissionState || "尚未检查"; color:Theme.muted; font.family:Theme.font; font.pixelSize:Theme.fontSmall; Layout.fillWidth:true; wrapMode:Text.Wrap; lineHeight:1.5 }
            Text { text:"仅管理本程序已有范围内的网络规则。点击操作后由 Windows 请求授权；程序不会自动修改防火墙或网络类型。"; color:Theme.faint; font.family:Theme.font; font.pixelSize:Theme.fontSmall; Layout.fillWidth:true; wrapMode:Text.Wrap; lineHeight:1.5 }
            Flow {
                Layout.fillWidth:true
                spacing:10
                UiButton { text:"添加本程序规则…"; enabled:!bridge.busy; onClicked:bridge.action("permissions_install") }
                UiButton { text:"移除本程序规则…"; enabled:!bridge.busy; onClicked:bridge.action("permissions_remove") }
            }
            Text { text:"车况共享 · TCP " + (root.config.vehicle_share ? root.config.vehicle_share.port : 8766) + " · 专用网络"; color:Theme.muted; font.family:Theme.font; font.pixelSize:Theme.fontMicro }
            Flow {
                Layout.fillWidth:true
                spacing:10
                UiButton { text:"检查共享权限"; enabled:!bridge.busy; onClicked:bridge.action("permissions_vehicle_status") }
                UiButton { text:"添加共享规则…"; enabled:!bridge.busy; onClicked:bridge.action("permissions_vehicle_install") }
                UiButton { text:"移除共享规则…"; enabled:!bridge.busy; onClicked:bridge.action("permissions_vehicle_remove") }
            }
            Text { text:"更改权限前请暂停本机反馈并停止共享，完成后手动重新开始。"; color:Theme.faint; font.family:Theme.font; font.pixelSize:Theme.fontSmall; Layout.fillWidth:true; wrapMode:Text.Wrap }
        }
    }
}
