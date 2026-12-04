import QtQuick
import QtQuick.Window
import QtQuick.Controls
import QtQuick.Layouts
ApplicationWindow {
    id: window
    objectName: "mainWindow"
    visible: true
    color: Theme.background
    property var view: bridge.view || ({})
    property var config: bridge.config || ({})
    property string page: "run"
    property string displayedPage: "run"
    property string displayedMode: view.mode || "infantry"
    property bool closingNow: false
    property bool completed: false
    property real flashProgress: 0
    readonly property real availableWidth: Screen.desktopAvailableWidth > 0 ? Screen.desktopAvailableWidth : 1366
    readonly property real availableHeight: Screen.desktopAvailableHeight > 0 ? Screen.desktopAvailableHeight : 768
    width: Math.min(bridge.ui.mainWidth || 1200, availableWidth - 24)
    height: Math.min(bridge.ui.mainHeight || 820, availableHeight - 40)
    minimumWidth: Math.min(1000, availableWidth - 24)
    minimumHeight: Math.min(680, availableHeight - 40)
    font.family: Theme.font
    font.pixelSize: Theme.fontBody
    font.hintingPreference: Font.PreferFullHinting
    palette.window: Theme.background
    palette.windowText: Theme.text
    palette.text: Theme.text
    palette.buttonText: Theme.text
    palette.button: Theme.panel
    palette.mid: Theme.edge
    palette.light: Theme.track
    palette.dark: Theme.background
    palette.base: Theme.surface
    palette.highlight: Theme.accent
    palette.highlightedText: "#14100a"
    function pageIndex(name) { return name === "feedback" ? 1 : name === "pair" ? 2 : name === "logs" ? 3 : name === "settings" ? 4 : 0 }
    function pageTitle(name) { return name === "feedback" ? "本机反馈" : name === "pair" ? "配对与连接" : name === "logs" ? "运行日志" : name === "settings" ? "设置" : "运行控制台" }
    function pageSubtitle(name) {
        if (name === "feedback") return "事件、强度、波形库与输出通道"
        if (name === "pair") return "手机 APP 配对与驾驶员车况共享"
        if (name === "logs") return "本机运行记录、筛选、暂停与错误定位"
        if (name === "settings") return "反馈参数草稿、界面偏好与 ASR 曲线"
        return view.pure ? "接收驾驶员车况 · 不运行本机识别" : "本机识别状态、反馈与本次运行读数"
    }
    function openSettings(category, part) {
        settings.openSection(category || "personal", part || "")
        window.navigate("settings")
    }
    function waveformLabel(key) { var choices=bridge.waveforms || []; for(var n=0;n<choices.length;n++) if(choices[n].value===key) return choices[n].label; return "—" }
    function navigate(next) { if(!pageAnimation.running && !closingNow) page=next }
    function reportVisibility() { bridge.setWindowVisible(visible && visibility!==Window.Minimized) }
    function resetCurrentScroll() {
        if (displayedPage === "run" && runScroll.contentItem) runScroll.contentItem.contentY = 0
        else if (displayedPage === "feedback" && feedbackScroll.contentItem) feedbackScroll.contentItem.contentY = 0
        else if (displayedPage === "pair" && pairScroll.contentItem) pairScroll.contentItem.contentY = 0
    }
    function stopNow() {
        modeAnimation.stop(); pageAnimation.stop(); flashProgress=0
        displayedMode=view.mode || "infantry"; Theme.vehicle=displayedMode==="vehicle"
        displayedPage=page; pageSurface.opacity=1; pageShift.y=0
        bridge.action("stop")
    }
    // A close requests asynchronous cleanup. Python exits the event loop only
    // after shutdownComplete; Qt.quit() here would be vetoed by these windows.
    onClosing: close => { close.accepted=false; if(!closingNow){closingNow=true;bridge.setPreviewVisible(false);modeAnimation.stop();pageAnimation.stop();bridge.shutdown()} }
    onVisibleChanged: reportVisibility()
    onVisibilityChanged: reportVisibility()
    onWidthChanged: if(completed && visibility===Window.Windowed) geometrySave.restart()
    onHeightChanged: if(completed && visibility===Window.Windowed) geometrySave.restart()
    onXChanged: if(completed && visibility===Window.Windowed) geometrySave.restart()
    onYChanged: if(completed && visibility===Window.Windowed) geometrySave.restart()
    onPageChanged: { if(!completed || Theme.motion==="off") displayedPage=page; else pageAnimation.restart() }
    onDisplayedPageChanged: { resetCurrentScroll(); bridge.setPreviewVisible(displayedPage === "run" && !closingNow) }
    onViewChanged: {
        if(view.mode && view.mode!==displayedMode && !closingNow && !modeAnimation.running){
            if(Theme.motion==="off"){displayedMode=view.mode;Theme.vehicle=displayedMode==="vehicle"} else modeAnimation.restart()
        }
    }
    Component.onCompleted: {
        Theme.vehicle=displayedMode==="vehicle"; Theme.motion=bridge.ui.motion || "full"
        if(bridge.ui.mainX!==undefined && bridge.ui.mainX!==null) x=Math.max(Screen.virtualX,Math.min(bridge.ui.mainX,Screen.virtualX+availableWidth-100))
        if(bridge.ui.mainY!==undefined && bridge.ui.mainY!==null) y=Math.max(Screen.virtualY,Math.min(bridge.ui.mainY,Screen.virtualY+availableHeight-80))
        completed=true; bridge.setPreviewVisible(displayedPage === "run"); reportVisibility()
    }
    Connections {
        target: bridge
        function onCommandFinished(name){if(name==="shutdown" && bridge.lastError) window.closingNow=false}
        function onUiChanged(){
            Theme.motion=bridge.ui.motion || "full"
            if(Theme.motion==="off"){
                modeAnimation.stop();pageAnimation.stop();window.flashProgress=0
                window.displayedMode=window.view.mode || "infantry";Theme.vehicle=window.displayedMode==="vehicle"
                window.displayedPage=window.page;pageSurface.opacity=1;pageShift.y=0
            }
        }
    }
    function persistGeometry() {
        if (window.visibility !== Window.Windowed || window.closingNow) return
        var widthNow = Math.round(window.width)
        var heightNow = Math.round(window.height)
        var preferredWidth = Number(bridge.ui.mainWidth) || 1200
        var preferredHeight = Number(bridge.ui.mainHeight) || 820
        // A screen-forced shrink must not be persisted as the user's window
        // preference: on a 125% DPI 616x600 viewport the natural width is 592,
        // below UiPreferences' 640 minimum. Keep the previous preference so a
        // larger screen reopens at a valid size and no preference error fires.
        if (widthNow >= 640 && availableWidth - 24 >= preferredWidth
                && widthNow !== preferredWidth)
            bridge.setPreference("mainWidth", widthNow)
        if (heightNow >= 480 && availableHeight - 40 >= preferredHeight
                && heightNow !== preferredHeight)
            bridge.setPreference("mainHeight", heightNow)
        bridge.setPreference("mainX", Math.round(window.x))
        bridge.setPreference("mainY", Math.round(window.y))
    }
    Timer { id:geometrySave; interval:500; onTriggered: window.persistGeometry() }
    SequentialAnimation {
        id:pageAnimation
        ParallelAnimation {
            NumberAnimation {target:pageSurface;property:"opacity";to:0;duration:Theme.motion==="full"?130:60}
            NumberAnimation {target:pageShift;property:"y";to:-6;duration:Theme.motion==="full"?130:60}
        }
        ScriptAction {script:{window.displayedPage=window.page;pageShift.y=10}}
        ParallelAnimation {
            NumberAnimation {target:pageSurface;property:"opacity";to:1;duration:Theme.motion==="full"?260:110;easing.type:Easing.OutCubic}
            NumberAnimation {target:pageShift;property:"y";to:0;duration:Theme.motion==="full"?260:110;easing.type:Easing.OutCubic}
        }
    }
    SequentialAnimation {
        id:modeAnimation
        PropertyAction {target:window;property:"flashProgress";value:0.001}
        NumberAnimation {target:window;property:"flashProgress";to:.25;duration:Theme.motion==="full"?220:70}
        ScriptAction {script:{window.displayedMode=window.view.mode || "infantry";Theme.vehicle=window.displayedMode==="vehicle"}}
        NumberAnimation {target:window;property:"flashProgress";to:1;duration:Theme.motion==="full"?680:110}
        PropertyAction {target:window;property:"flashProgress";value:0}
    }
    Item {
        anchors.fill:parent
        Rectangle {
            id: topbar
            anchors.top: parent.top; anchors.left: parent.left; anchors.right: parent.right
            height: 68; color:Theme.background
            RowLayout { anchors.fill:parent;anchors.leftMargin:22;anchors.rightMargin:22;spacing:12
                Image {
                    objectName: "programBrandIcon"
                    Layout.preferredWidth: 40
                    Layout.preferredHeight: 40
                    source: "assets/squad_x_dglab_program_icon.png"
                    sourceSize.width: 80
                    sourceSize.height: 80
                    fillMode: Image.PreserveAspectFit
                }
                ColumnLayout { spacing:0
                    Text {objectName:"programBrandName";text:"SQUAD X DGLAB";color:Theme.text;font.pixelSize:Theme.fontBody;font.weight:Font.DemiBold;font.letterSpacing:.8}
                    Text {text:bridge.version || "";color:Theme.faint;font.pixelSize:Theme.fontMicro}
                }
                UiButton {objectName:"modeSwitch";text:window.displayedMode==="vehicle"?"载具模式":"步兵模式";iconName:window.displayedMode==="vehicle"?"vehicle":"soldier";buttonHeight:34;font.pixelSize:Theme.fontSmall;enabled:!bridge.busy && !modeAnimation.running && !window.closingNow;hint:"切换模式会停止旧任务，之后需手动开始";onClicked:bridge.switchMode(window.view.mode==="vehicle"?"infantry":"vehicle")}
                Item {Layout.fillWidth:true}
                Rectangle {width:7;height:7;radius:4;color:window.view.phoneReady?Theme.good:Theme.faint}
                Text {text:window.view.connectionLabel || "正在连接中继";color:window.view.phoneReady?Theme.muted:Theme.faint;font.pixelSize:Theme.fontSmall;Layout.maximumWidth:230;elide:Text.ElideRight}
                UiButton {text:"悬浮窗";iconName:"mini";buttonHeight:34;font.pixelSize:Theme.fontSmall;quiet:true;hint:bridge.ui.mini?"隐藏只读悬浮窗":"显示只读悬浮窗";onClicked:bridge.setPreference("mini",!bridge.ui.mini)}
            }
            Rectangle {anchors.bottom:parent.bottom;width:parent.width;height:1;color:Theme.edge}
        }
        RowLayout {
            anchors.top: topbar.bottom; anchors.bottom: actionbar.top
            anchors.left: parent.left; anchors.right: parent.right
            spacing:0
            Rectangle {
                id:sidebar;objectName:"sidebar";Layout.preferredWidth:94;Layout.fillHeight:true;color:Theme.background
                Rectangle {anchors.right:parent.right;width:1;height:parent.height;color:Theme.edge}
                Column {anchors.top:parent.top;anchors.topMargin:16;width:parent.width;spacing:7
                    Repeater {
                        model:[
                            {key:"run", label:"运行", icon:"gauge"},
                            {key:"feedback", label:"反馈", icon:"wave"},
                            {key:"pair", label:"配对", icon:"link"},
                            {key:"logs", label:"日志", icon:"log"},
                            {key:"settings", label:"设置", icon:"settings"}
                        ]
                        delegate:Button {
                            id:nav;required property var modelData
                            objectName:"nav_"+modelData.key
                            readonly property bool selected:window.displayedPage===modelData.key
                            width:78;height:64;x:8;hoverEnabled:true
                            Accessible.name: modelData.label
                            onClicked: window.navigate(modelData.key)
                            background:Rectangle {radius:13;color:nav.selected?Theme.alpha(Theme.accent,.12):nav.hovered?Theme.panel:"transparent";border.width:nav.activeFocus?1:0;border.color:Theme.accent
                                Rectangle {visible:nav.selected;width:3;height:30;x:-8;anchors.verticalCenter:parent.verticalCenter;color:Theme.accent;radius:2}
                            }
                            contentItem:Column {spacing:6
                                Image {anchors.horizontalCenter:parent.horizontalCenter;source:"assets/"+nav.modelData.icon+(nav.selected?(Theme.vehicle?"-blue":"-orange"):"")+".svg";sourceSize.width:22;sourceSize.height:22}
                                Text {anchors.horizontalCenter:parent.horizontalCenter;text:nav.modelData.label;color:nav.selected?Theme.accent:Theme.muted;font.pixelSize:Theme.fontSmall;font.family:Theme.font}
                            }
                        }
                    }
                }
            }
            ColumnLayout {
                id: contentColumn
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.minimumWidth: 0
                Layout.minimumHeight: 0
                spacing: 0
                Item {
                    id: pageHeader
                    visible: window.displayedPage !== "settings"
                    Layout.fillWidth: true
                    implicitHeight: visible ? 76 : 0
                    ColumnLayout {
                        anchors.left: parent.left; anchors.right: parent.right; anchors.leftMargin: 28; anchors.rightMargin: 28
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: 3
                        Text { text: window.pageTitle(window.displayedPage); color: Theme.text; font.family: Theme.font; font.pixelSize: Theme.fontPage; font.weight: Font.Bold; Layout.fillWidth: true; elide: Text.ElideRight }
                        Text { text: window.pageSubtitle(window.displayedPage); color: Theme.muted; font.family: Theme.font; font.pixelSize: Theme.fontSmall; Layout.fillWidth: true; wrapMode: Text.Wrap }
                    }
                }
                StackLayout {
                    id: pageSurface
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.minimumWidth: 0
                    Layout.minimumHeight: 0
                    currentIndex: window.pageIndex(window.displayedPage)
                    transform: Translate { id: pageShift }
                    ScrollView {
                        id: runScroll
                        objectName: "runScroll"
                        Layout.fillWidth: true; Layout.fillHeight: true
                        clip: true
                        contentWidth: availableWidth
                        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                        ColumnLayout {
                            width: runScroll.availableWidth
                            spacing: 18
                            Item { Layout.fillWidth: true; implicitHeight: 16 }
                            Rectangle {
                                id:statusStrip;objectName:"statusStrip";Layout.fillWidth:true;Layout.leftMargin:28;Layout.rightMargin:28
                                readonly property bool compactStatus: width < 850
                                implicitHeight: compactStatus ? 300 : 184
                                radius:Theme.cardRadius;color:Theme.surface;border.color:Theme.edge
                                GridLayout { anchors.fill:parent;anchors.margins:24;columnSpacing:22;rowSpacing:14
                                    columns: statusStrip.compactStatus ? 2 : 3
                                    ColumnLayout {Layout.fillWidth:true;Layout.minimumWidth:220;spacing:10
                                        Text {text:"当前状态";color:Theme.faint;font.pixelSize:Theme.fontMicro}
                                        RowLayout {Layout.fillWidth:true;spacing:12
                                            Rectangle {width:10;height:10;radius:5;color:window.view.error?Theme.error:window.view.running?Theme.accent:Theme.faint}
                                            Text {objectName:"statusText";text:window.closingNow?"正在停止并退出…":window.view.status || "正在初始化…";color:Theme.text;font.pixelSize:window.width<1120?23:30;font.weight:Font.DemiBold;Layout.fillWidth:true;wrapMode:Text.Wrap;maximumLineCount:2;lineHeight:1.05}
                                        }
                                        Text {text:(window.view.tags || []).join(" · ") || "等待有效识别状态";color:Theme.muted;font.pixelSize:Theme.fontSmall;Layout.fillWidth:true;elide:Text.ElideRight}
                                    }
                                    ColumnLayout {Layout.fillWidth:true;Layout.preferredWidth:220;Layout.minimumWidth:170;spacing:6
                                        Text {text:"当前目标强度";color:Theme.faint;font.pixelSize:Theme.fontMicro}
                                        RowLayout {Text {objectName:"strengthText";text:window.view.strength===null || window.view.strength===undefined?"—":String(window.view.strength);color:Theme.text;font.family:Theme.mono;font.pixelSize:48;font.weight:Font.Medium} Text{text:"/ 200";color:Theme.faint;font.pixelSize:Theme.fontMicro;Layout.alignment:Qt.AlignBottom;Layout.bottomMargin:10}}
                                        Rectangle {Layout.fillWidth:true;height:7;radius:4;color:Theme.track; Rectangle{height:parent.height;radius:4;width:parent.width*Math.min(200,Math.max(0,Number(window.view.strength)||0))/200;color:Theme.accent}}
                                        Text {text:window.view.strengthExplanation || "请求目标 · 非实体设备实测";color:Theme.faint;font.pixelSize:Theme.fontMicro;Layout.fillWidth:true;wrapMode:Text.Wrap;maximumLineCount:2;lineHeight:1.3}
                                    }
                                    ColumnLayout {Layout.fillWidth:true;Layout.columnSpan:statusStrip.compactStatus?2:1;Layout.preferredWidth:208;Layout.minimumWidth:160;spacing:12
                                        Text {text:"A / B 通道";color:Theme.faint;font.pixelSize:Theme.fontMicro}
                                        Repeater {model:[{name:"A",value:window.view.channelA},{name:"B",value:window.view.channelB}]
                                            delegate:RowLayout {required property var modelData;Layout.fillWidth:true;spacing:10
                                                Text {text:modelData.name;color:Theme.muted;font.pixelSize:Theme.fontSmall;Layout.preferredWidth:16}
                                                Rectangle {Layout.fillWidth:true;height:7;radius:4;color:Theme.track;Rectangle {height:7;radius:4;width:parent.width*Math.min(200,Math.max(0,Number(modelData.value)||0))/200;color:Theme.accent}}
                                                Text {text:modelData.value===undefined || modelData.value===null?"待确认":String(modelData.value);color:Theme.text;font.pixelSize:Theme.fontSmall;Layout.preferredWidth:48;horizontalAlignment:Text.AlignRight}
                                            }
                                        }
                                        Text {text:"本会话最新提交 · 非设备执行确认";color:Theme.faint;font.pixelSize:Theme.fontMicro;Layout.fillWidth:true;wrapMode:Text.Wrap}
                                    }
                                }
                            }
                            Rectangle {visible:!!window.view.error || !!bridge.lastError;Layout.fillWidth:true;Layout.leftMargin:28;Layout.rightMargin:28;implicitHeight:err.implicitHeight+24;radius:12;color:"#2b1e1d";border.color:"#5a3733"
                                Text {id:err;x:16;y:12;width:parent.width-32;text:window.view.error || bridge.lastError || "";color:Theme.error;font.pixelSize:Theme.fontSmall;wrapMode:Text.Wrap}
                            }
                            RunPage {objectName:"runPage";Layout.fillWidth:true;Layout.leftMargin:28;Layout.rightMargin:28;view:window.view;config:window.config;vehicle:window.displayedMode==="vehicle";onSettingsRequested:(category,part)=>window.openSettings(category,part);onPairingRequested:window.navigate("pair")}
                            UiButton {visible:window.displayedPage==="run";Layout.fillWidth:true;Layout.leftMargin:28;Layout.rightMargin:28;text:"运行日志 · 查看记录与定位错误  →";buttonHeight:50;onClicked:window.navigate("logs")}
                            Item {Layout.fillWidth:true;implicitHeight:18}
                        }
                    }
                    ScrollView {
                        id: feedbackScroll
                        objectName: "feedbackScroll"
                        Layout.fillWidth: true; Layout.fillHeight: true
                        clip: true
                        contentWidth: availableWidth
                        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                        ColumnLayout {
                            width: feedbackScroll.availableWidth
                            spacing: 0
                            Item { Layout.fillWidth: true; implicitHeight: 18 }
                            FeedbackPage { objectName:"feedbackPage"; Layout.fillWidth:true; Layout.leftMargin:28; Layout.rightMargin:28; view:window.view; config:window.config; onSettingsRequested:(category,part)=>window.openSettings(category,part) }
                            Item { Layout.fillWidth: true; implicitHeight: 18 }
                        }
                    }
                    ScrollView {
                        id: pairScroll
                        objectName: "pairScroll"
                        Layout.fillWidth: true; Layout.fillHeight: true
                        clip: true
                        contentWidth: availableWidth
                        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                        ColumnLayout {
                            width: pairScroll.availableWidth
                            spacing: 0
                            Item { Layout.fillWidth: true; implicitHeight: 18 }
                            PairPage { objectName:"pairPage"; Layout.fillWidth:true; Layout.leftMargin:28; Layout.rightMargin:28; view:window.view; config:window.config; onRunPageRequested: window.navigate("run") }
                            Item { Layout.fillWidth: true; implicitHeight: 18 }
                        }
                    }
                    LogsPage { objectName:"logsPage"; active: window.displayedPage==="logs" }
                    SettingsPage { id: settings }
                }
            }
        }
        Rectangle {
            id:actionbar;objectName:"actionbar"
            anchors.bottom: parent.bottom; anchors.left: parent.left; anchors.right: parent.right
            height: 76; color:Theme.background;z:50
            Rectangle {width:parent.width;height:1;color:Theme.edge}
            RowLayout {anchors.fill:parent;anchors.leftMargin:22;anchors.rightMargin:22;spacing:10
                UiButton {objectName:"startButton";text:window.view.canArmFeedback?"开始本机反馈":window.view.pure?"开始接收反馈":"开始识别";iconName:"run";primary:true;buttonHeight:44;enabled:!window.closingNow && !modeAnimation.running && !bridge.busy && !!window.view.canStart && (!window.view.running || !!window.view.canArmFeedback);onClicked:bridge.action("start")}
                UiButton {objectName:"pauseButton";text:"暂停";iconName:"pause";buttonHeight:44;enabled:!window.closingNow && !!window.view.running;onClicked:bridge.action("pause")}
                UiButton {objectName:"stopButton";text:window.view.pure?"停止接收反馈":"停止本机反馈";iconName:"stop";danger:true;buttonHeight:44;enabled:!window.closingNow;onClicked:window.stopNow()}
                Rectangle {width:6;height:6;radius:3;color:window.view.running?Theme.accent:Theme.faint}
                Text {text:window.closingNow?"正在安全退出…":bridge.busy?"正在处理…":window.view.running?"采集／接收运行中":"本机反馈未启动";color:Theme.muted;font.pixelSize:Theme.fontSmall;Layout.maximumWidth:window.width<900?120:260;elide:Text.ElideRight}
                Item {Layout.fillWidth:true}
                Text {visible:window.width>=900;text:window.view.pure?"纯接收 · 无本机识别":"只读状态 · 不自动开始";color:Theme.faint;font.pixelSize:Theme.fontMicro;Layout.maximumWidth:260;elide:Text.ElideRight}
            }
        }
    }
    Item {
        id:flash;objectName:"modeFlash";anchors.fill:parent;anchors.bottomMargin:76;z:30;visible:window.flashProgress>0;clip:true
        readonly property color targetColor:window.view.mode==="vehicle"?"#86b4d8":"#f0a04b"
        readonly property real progress:window.flashProgress
        Rectangle {
            width:parent.width*1.4;height:parent.height*1.5;x:-parent.width*.2
            y:(flash.progress<.19?1-flash.progress/.19:flash.progress<.67?0:-(flash.progress-.67)/.33)*parent.height*1.6-parent.height*.25
            color:window.view.mode==="vehicle"?"#101b24":"#20170e"
            transform:Matrix4x4 {matrix:Qt.matrix4x4(1,0,0,0,-.14,1,0,0,0,0,1,0,0,0,0,1)}
            Rectangle {width:parent.width;height:1;color:flash.targetColor}
        }
        Column {anchors.centerIn:parent;spacing:14
            opacity:Math.min(1,Math.max(0,(flash.progress-.1)/.19))*Math.min(1,Math.max(0,(.85-flash.progress)/.2))
            transform:Translate {x:-120*Math.max(0,1-(flash.progress-.1)/.43)}
            Image {anchors.horizontalCenter:parent.horizontalCenter;source:"assets/"+(window.view.mode==="vehicle"?"vehicle-blue":"soldier-orange")+".svg";width:44;height:44;sourceSize.width:44;sourceSize.height:44}
            Text {anchors.horizontalCenter:parent.horizontalCenter;text:"切换模式";color:flash.targetColor;font.pixelSize:Theme.fontSmall;font.letterSpacing:3}
            Text {anchors.horizontalCenter:parent.horizontalCenter;text:window.view.mode==="vehicle"?"载具模式":"步兵模式";color:Theme.text;font.pixelSize:42;font.weight:Font.DemiBold;font.letterSpacing:3}
            Text {anchors.horizontalCenter:parent.horizontalCenter;text:window.view.mode==="vehicle"?"本机 · 驾驶员发送 · 炮手接收":"人物识别 · 雷霆压制（BETA）";color:Theme.muted;font.pixelSize:Theme.fontBody}
            Rectangle {anchors.horizontalCenter:parent.horizontalCenter;width:90;height:2;color:flash.targetColor}
        }
    }
    MiniWindow {objectName:"miniWindow"}
    LogWindow {objectName:"logWindow"}
}
