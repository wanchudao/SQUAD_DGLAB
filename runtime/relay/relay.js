'use strict';
// DG-LAB SOCKET v2: UUID bind/200, break/209, strength, clear, pulse and heartbeat.
// Only this application may act as controller; each phone is tied to its scanned UUID.
const {WebSocketServer, WebSocket} = require('ws');
const {randomUUID, timingSafeEqual} = require('node:crypto');
const {performance} = require('node:perf_hooks');
const port=Number(process.env.SQUAD_RELAY_PORT || 9999);
const secret=process.env.SQUAD_RELAY_SECRET;
if (!secret || secret.length<32) throw new Error('Missing controller secret');
let controller=null, phone=null, caps=null, closing=false, deviceEpoch=0;
const tasks=new Map(); let generation=0;
let controlSession=null, controlEpoch=-1;
const retiredTasks=new Set();
const MAX_WAVEFORM_FRAMES=3000;
const MAX_PACKET_FRAMES=10;
const FRAME_MS=100;
function guard(m){
  if(typeof m.session_id!=='string'||m.session_id.length!==32||!Number.isSafeInteger(m.control_epoch)||m.control_epoch<0)return false;
  if(controlSession===null)controlSession=m.session_id;
  if(controlSession!==m.session_id||m.control_epoch<controlEpoch)return false;
  if(m.control_epoch>controlEpoch)retiredTasks.clear();
  controlEpoch=m.control_epoch;return true;
}
function send(ws,m) {if(!ws || ws.readyState!==WebSocket.OPEN) return false; ws.send(JSON.stringify(m)); return true;}
function packet(message) {return {type:'msg',clientId:controller?.id||'',targetId:phone?.id||'',message};}
function reportApplied(ch,requested,value,updated=false,cleared=false){
  send(controller,{type:'applied',channel:ch,requested_strength:requested,target_strength:value,
    device_epoch:deviceEpoch,control_epoch:controlEpoch,updated,cleared,delivery:'submitted_to_app'});
}
function clear(ch) {
  const old=tasks.get(ch); if(old) {clearTimeout(old.delay);clearTimeout(old.end);clearTimeout(old.repeat);tasks.delete(ch);if(old.id)retiredTasks.add(old.id);}
  send(phone,packet(`clear-${ch==='A'?1:2}`));
  const submitted=send(phone,packet(`strength-${ch==='A'?1:2}+2+0`));
  if(submitted&&caps)reportApplied(ch,0,0,false,true);
}
function clearAll(){clear('A');clear('B');generation++;}
function status(){send(controller,{type:'status',paired:!!phone,ready:!!phone&&!!caps,caps,device_epoch:deviceEpoch});}
function acknowledge(m,ok,error=''){const effective={};for(const ch of (m.channel==='both'?['A','B']:[m.channel]))if(caps&&['A','B'].includes(ch)&&Number.isInteger(m.strength))effective[ch]=Math.min(m.strength,caps[ch]);send(controller,{type:'ack',request_id:m.request_id,success:ok,error,delivery:'relay_accepted',effective_strength:effective});}
function validStrength(value){return Number.isInteger(value)&&value>=0&&value<=200;}
function readyDevice(m){return phone&&phone.readyState===WebSocket.OPEN&&caps&&m.device_epoch===deviceEpoch;}
function validTask(m){
  return typeof m.task_id==='string'&&m.task_id.length===32
    &&Number.isSafeInteger(m.generation)&&m.generation>=0;
}
function applied(task,ch,updated=false){
  const value=Math.min(task.strength,caps[ch]);
  if(task.effective===value)return true;
  if(!send(phone,packet(`strength-${ch==='A'?1:2}+2+${value}`)))return false;
  task.effective=value;
  reportApplied(ch,task.strength,value,updated);
  return true;
}
function extendLease(ch,task){
  clearTimeout(task.end);
  task.end=setTimeout(()=>{if(tasks.get(ch)===task)clear(ch);},600);
}
function validFrame(frame){
  if(typeof frame!=='string'||!/^[0-9A-F]{16}$/.test(frame))return false;
  const bytes=Buffer.from(frame,'hex');
  return bytes.subarray(0,4).every(n=>n>=10&&n<=240)&&bytes.subarray(4).every(n=>n<=100);
}
function streamPulse(task,owner,ch,frames,alive){
  // Limit what can remain queued in the APP if the link drops before a clear.
  const leadMs=frames.length>MAX_PACKET_FRAMES?75:0;
  let offset=0;
  let deadline=performance.now();
  const pushChunk=()=>{
    if(!alive())return;
    const chunk=frames.slice(offset,offset+MAX_PACKET_FRAMES);
    if(!send(owner,packet(`pulse-${ch}:${JSON.stringify(chunk)}`)))return;
    offset=(offset+chunk.length)%frames.length;
    deadline=Math.max(deadline,performance.now())+chunk.length*FRAME_MS;
    task.repeat=setTimeout(pushChunk,Math.max(0,deadline-performance.now()-leadMs));
  };
  pushChunk();
}
function action(m,continuous=false){
  if(!guard(m))return acknowledge(m,false,'控制会话或代次已失效');
  if(!readyDevice(m)) return acknowledge(m,false,'手机未配对、强度上限缺失或设备会话已失效');
  if(!['A','B','both'].includes(m.channel) || !validStrength(m.strength) || (!continuous&&(!Number.isFinite(m.duration)||m.duration<.1||m.duration>30)) || !Array.isArray(m.pulse) || m.pulse.length<1 || m.pulse.length>MAX_WAVEFORM_FRAMES || !m.pulse.every(validFrame) || (continuous&&(m.lease_ms!==600||!validTask(m)||(m.envelope!==undefined&&typeof m.envelope!=='boolean')))) return acknowledge(m,false,'参数无效');
  if(continuous&&retiredTasks.has(m.task_id))return acknowledge(m,false,'已结束的任务不能重新开始');
  if(continuous&&[...tasks.values()].some(t=>t.id===m.task_id))return acknowledge(m,true);
  const owner=phone; const channels=m.channel==='both'?['A','B']:[m.channel];
  for(const ch of channels){
    clear(ch);
    const task={generation:++generation,owner,id:continuous?m.task_id:null,channels,sourceGeneration:m.generation,strength:m.strength,effective:null,started:false}; tasks.set(ch,task);
    const alive=()=>tasks.get(ch)===task && phone===owner && owner.readyState===WebSocket.OPEN;
    if(continuous)extendLease(ch,task);
    // The replacement delay belongs to the same cancellable task as its repeat/end timers.
    const start=()=>{
      if(!alive()) return;
      if(!applied(task,ch))return clear(ch);task.started=true;
      // Strength updates and lease renewals do not restart pulse playback.
      streamPulse(task,owner,ch,m.pulse,alive);
      if(!continuous)task.end=setTimeout(()=>{if(alive()) clear(ch);},m.duration*1000);
    };
    // ASR needs its peak at onset. Leave the timed-action delay in place.
    if(continuous&&m.envelope===true)start();
    else task.delay=setTimeout(start,150);
  }
  acknowledge(m,true);
}
function maintain(m,update=false){
  if(!guard(m)||m.lease_ms!==600||!readyDevice(m))return acknowledge(m,false,'持续任务会话已失效');
  if(!validTask(m))return acknowledge(m,false,'持续任务参数无效');
  if(update&&!validStrength(m.strength))return acknowledge(m,false,'持续任务强度无效');
  const found=[...tasks.entries()].filter(([,t])=>t.id===m.task_id&&t.sourceGeneration===m.generation);
  if(!found.length||found.length!==found[0][1].channels.length)
    return acknowledge(m,false,'持续任务已结束，更新不能重新创建任务');
  if(update){
    for(const [ch,t] of found){
      t.strength=m.strength;
      if(t.started&&!applied(t,ch,true)){
        for(const [channel] of found)clear(channel);
        return acknowledge(m,false,'持续任务强度未向APP提交');
      }
    }
  }
  for(const [ch,t] of found)extendLease(ch,t);
  acknowledge(m,true);
}
const server=new WebSocketServer({port,host:'0.0.0.0',maxPayload:65536,perMessageDeflate:false});
server.on('error',e=>{process.stderr.write(`Relay startup/error: ${e.code||e.message}\n`); shutdown(1);});
server.on('listening',()=>process.stdout.write(JSON.stringify({ready:true,port})+'\n'));
server.on('connection',(ws,req)=>{
  const url=new URL(req.url,'http://localhost');
  const provided=Buffer.from(url.searchParams.get('token')||''); const wanted=Buffer.from(secret);
  const local=['127.0.0.1','::1','::ffff:127.0.0.1'].includes(req.socket.remoteAddress);
  const isController=url.pathname==='/control' && local && provided.length===wanted.length && timingSafeEqual(provided,wanted);
  if(url.pathname==='/control' && !isController){ws.close(1008,'Unauthorized');return;}
  if(isController ? !!controller : (!controller || url.pathname!=='/'+controller.id || !!phone)){ws.close(1008,'Session unavailable');return;}
  ws.id=randomUUID();ws.role=isController?'controller':'phone';ws.alive=true;ws.pendingController=controller?.id;
  if(isController) controller=ws;
  send(ws,{type:'bind',clientId:ws.id,targetId:'',message:'targetId'});
  ws.on('pong',()=>{ws.alive=true;});
  ws.on('error',()=>{});
  ws.on('message',raw=>{
    try{
      if(ws.role==='phone'&&raw.length>16384){ws.close(1009,'Message too large');return;}
      const m=JSON.parse(raw.toString()); if(!m || typeof m!=='object' || Array.isArray(m)) throw Error('format');
      ws.alive=true;
      if(ws.role==='controller'){
        if(m.type==='action') return action(m);
        if(m.type==='continuous_begin')return action(m,true);
        if(m.type==='continuous_renew')return maintain(m);
        if(m.type==='continuous_update')return maintain(m,true);
        if(m.type==='continuous_cancel'){
          if(!guard(m))return acknowledge(m,false,'取消会话已失效');
          for(const [ch,t] of tasks)if(t.id===m.task_id)clear(ch);
          return acknowledge(m,true);
        }
        if(m.type==='stop'){if(!guard(m))return acknowledge(m,false,'停止会话已失效');clearAll(); return acknowledge(m,true);}
        if(m.type==='status') return status();
        return acknowledge(m,false,'不支持的控制消息');
      }
      if(m.type==='bind'){
        if(phone || !controller || ws.pendingController!==controller.id || m.clientId!==controller.id || m.targetId!==ws.id){send(ws,{type:'bind',clientId:m.clientId||'',targetId:ws.id,message:'402'});return;}
        phone=ws;caps=null;deviceEpoch++;
        const bound={type:'bind',clientId:controller.id,targetId:phone.id,message:'200'};
        send(controller,bound);send(phone,bound);clearAll();status();return;
      }
      if(ws!==phone || !controller || m.clientId!==controller.id || m.targetId!==phone.id) return;
      if(m.type==='break'){clearAll();ws.close();return;}
      if(m.type==='msg' && typeof m.message==='string'){
        const match=/^strength-(\d+)\+(\d+)\+(\d+)\+(\d+)$/.exec(m.message);
        if(match){
          const values=match.slice(1).map(Number);
          if(values.every(validStrength)){
            caps={A:values[2],B:values[3]};
            for(const [ch,t] of tasks)if(t.started&&!applied(t,ch))clear(ch);
          } else if(caps){
            clearAll();caps=null;deviceEpoch++;
          }
          status();
        }
        send(controller,m);
      }
    }catch(e){send(ws,{type:'error',clientId:'',targetId:'',message:'403'});}
  });
  ws.on('close',()=>{
    if(ws===phone){clearAll();phone=null;caps=null;deviceEpoch++;send(controller,{type:'break',clientId:controller?.id||'',targetId:ws.id,message:'209',device_epoch:deviceEpoch});status();}
    if(ws===controller){clearAll();controlSession=null;controlEpoch=-1;retiredTasks.clear();const old=phone;controller=null;phone=null;caps=null;deviceEpoch++;if(old){send(old,{type:'break',clientId:ws.id,targetId:old.id,message:'209'});old.close();}}
  });
  if(isController) status();
});
const heartbeat=setInterval(()=>{
  for(const ws of server.clients){if(!ws.alive){ws.terminate();continue;}ws.alive=false;ws.ping();send(ws,{type:'heartbeat',clientId:controller?.id||'',targetId:phone?.id||'',message:'200'});}
},15000);
function shutdown(code=0){
  if(closing)return;closing=true;clearInterval(heartbeat);clearAll();
  for(const ws of server.clients)ws.close(); server.close();setTimeout(()=>process.exit(code),200);
}
process.stdin.resume();process.stdin.on('end',()=>shutdown());
process.on('SIGTERM',()=>shutdown());process.on('SIGINT',()=>shutdown());
