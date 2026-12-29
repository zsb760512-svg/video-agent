/* Frame-driven drawing shared by HTML and the offline renderer. All data is declarative. */
// Colour words have many non-visual senses. Prefer neutral ink to a guess.
function literalPalette(labels,accent){
 const tones={'红':'#ff5e62','蓝':'#519cff','绿':'#4ddd95','黄':'#ffdc53','橙':'#ff943c','紫':'#b98aff','粉':'#ff98c8','白':'#fafbff','黑':'#161a21','灰':'#98a0aa','青':'#46d4dd','棕':'#bc8259'};
 const faint='#c2ccda';
 const tokens=labels.map(s=>s.match(/^([红蓝绿黄橙紫粉白黑灰青棕])(?:色的?|的)?([\u3400-\u9fff]{1,6})?$/u));
 const sameObject=tokens.length>1&&tokens.every(q=>q&&q[2]&&q[2]===tokens[0][2])&&new Set(tokens.map(q=>q[1])).size>1;
 const explicit=labels.map((s,i)=>{
  if(/不|否|无|没|别|非|不是|并非|排除|除外|避免|未|禁止|拒绝|不能/u.test(s))return null;
  const all=s.match(/[红蓝绿黄橙紫粉白黑灰青棕]/gu)||[];
  if(all.length!==1)return null;
  if(/^(?:.*(?:是|变为|改成|变成|换成|涂成|用|呈|显示为|为))?[红蓝绿黄橙紫粉白黑灰青棕]色(?:的?[\u3400-\u9fff]{0,6})?$/u.test(s)||
     (sameObject&&!/^(?:利|图|海|皮书|名单|马|客|话|领|市|牙|眼|包|点|金|脸)$/u.test(tokens[i][2])))return tones[all[0]];
  return null
 });
 return labels.some(s=>/[红蓝绿黄橙紫粉白黑灰青棕]|颜色|配色/u.test(s))
        ?explicit.map(v=>v||faint):labels.map((_,i)=>accent[i%accent.length])
}

function drawScene(c,d,frame,media){
 const W=d.width,H=d.height,wide=W>=H,uw=wide?1280:720,uh=wide?720:1280;
 const t=frame/d.fps,now=d.start+t,len=d.frames/d.fps,p=t/len,PI=Math.PI;
 const ink='#f4f6f5',mint='#55ebc1',amber='#ffda69',red='#ff6a67',violet='#b597ff',muted='#90a5b6';
 const font='"PingFang SC", "Lantinghei SC", "Heiti SC", "Noto Sans CJK SC", "Microsoft YaHei", sans-serif';
 const mono='Menlo, Consolas, monospace';
 const cl=x=>Math.max(0,Math.min(x,1)),ease=x=>1-Math.pow(1-cl(x),3),sm=x=>(x=cl(x),x*x*(3-2*x));
 const at=(i,f=.5)=>d.actions[i]?d.actions[i].at-d.start:len*f;
 const alpha=(a,fn)=>{c.save();c.globalAlpha*=cl(a);fn();c.restore()};
 const fx=(x,y,s,fn)=>{c.save();c.translate(x,y);c.scale(s,s);fn();c.restore()};
 const glow=(col,blur,fn)=>{c.save();c.shadowColor=col;c.shadowBlur=blur*W/uw;fn();c.restore()};
 function grad(x,y,a,b,...cols){let g=c.createLinearGradient(x,y,a,b);cols.forEach((v,i)=>g.addColorStop(i/(cols.length-1),v));return g}
 function halo(x,y,r,col){let g=c.createRadialGradient(x,y,0,x,y,r);g.addColorStop(0,col);g.addColorStop(1,col.slice(0,7)+'00');c.fillStyle=g;c.fillRect(x-r,y-r,r*2,r*2)}
 function rr(x,y,w,h,r,col,border,lw=1){
  if(w<=0||h<=0)return;
  c.beginPath();c.roundRect(x,y,w,h,Math.min(w/2,h/2,r));
  if(col){c.fillStyle=col;c.fill()}
  if(border){c.strokeStyle=border;c.lineWidth=lw;c.stroke()}
 }
 function clip(x,y,w,h,r,fn){c.save();rr(x,y,w,h,r);c.clip();fn();c.restore()}
 function dot(x,y,r,col,border,lw=1){c.beginPath();c.arc(x,y,r,0,PI*2);if(col){c.fillStyle=col;c.fill()}if(border){c.strokeStyle=border;c.lineWidth=lw;c.stroke()}}
 function line(x,y,xx,yy,col,w=2){c.beginPath();c.moveTo(x,y);c.lineTo(xx,yy);c.lineWidth=w;c.strokeStyle=col;c.stroke()}
 function poly(points,col){c.beginPath();points.forEach(([x,y],i)=>i?c.lineTo(x,y):c.moveTo(x,y));c.closePath();c.fillStyle=col;c.fill()}
 function text(s,x,y,sz,col,weight=600,align='left',max=650,f=font){
  if(!s)return;c.fillStyle=col;c.textAlign=align;c.textBaseline='middle';c.font=weight+' '+sz+'px '+f;
  c.fillText(String(s),x,y,max)
 }
 function fitted(s,x,y,sz,col,bw,n=2){
  let a=Array.from(s||'');sz=Math.min(sz,bw/Math.ceil(a.length/n));
  let l=Math.ceil(a.length/Math.max(1,Math.ceil(a.length/Math.floor(bw/sz))));
  const rows=[];for(let i=0;i<a.length;i+=l)rows.push(a.slice(i,i+l).join(''));
  for(let i=0;i<rows.length;i++)text(rows[i],x,y+(i-(rows.length-1)/2)*sz*1.32,sz,col,700,'center',bw)
 }
 function ruler(x,y,w,n,bright){
  for(let i=0;i<=n;i++){let dx=x+w*i/n;line(dx,y,dx,y+(i%5===0?12:5),i%5===0?bright:'#53637788',i%5===0?2:1)}
 }
 function timecode(time){let f=Math.max(0,Math.floor(time*d.fps+.001));return [Math.floor(f/(60*d.fps)),Math.floor(f/d.fps)%60,f%d.fps].map(n=>('0'+n).slice(-2)).join(':')}
 function board(x,y,w,h,r=26){
  c.save();c.shadowColor='#01050ea8';c.shadowBlur=25;c.shadowOffsetY=14;
  rr(x,y,w,h,r,grad(x,y,x+w*.34,y+h,'#213041','#101a27'));c.restore();
  rr(x,y,w,h,r,null,grad(x,y,x+w,y+h,'#566576','#293d51','#243445'),1.5)
 }
 function icon(x,y,color,ok){
  dot(x,y,21,color+'19',color,2.4);
  if(ok){line(x-10,y,x-3,y+7,color,4);line(x-3,y+7,x+11,y-8,color,4)}
  else {line(x-8,y-8,x+8,y+8,color,4);line(x+8,y-8,x-8,y+8,color,4)}
 }
 function bg(){
  c.fillStyle=grad(0,0,uw*.3,uh,'#101d2b','#0a101a','#080c14');c.fillRect(0,0,uw,uh);
  halo(uw*(.15+.065*p),uh*.08,uw*.88,'#21565c48');
  halo(uw*.96,uh*.64,uw*.65,'#28326530');
  let step=36;for(let j=0;j<uh;j+=step)for(let i=0;i<uw;i+=step)dot(i+6,j+5,1.12,'#a9c6e215');
  for(let i=0;i<uw+uh;i+=22)line(0,uh-i,i,uh,'#7a99bb05',1)
 }
 function header(title,tag,color){
  const top=wide?56:104,x=wide?62:48;
  fx(x,top,1,()=>{
   for(let i=0;i<5;i++){let h=[10,24,34,19,12][i]*(.86+.14*Math.sin(t*7+i));rr(i*8,-h/2,4.5,h,2,color)}
   text(tag,55,0,wide?20:24,color,600);
   text(timecode(now),uw-x*2,0,wide?20:23,muted,500,'right',215,mono);
   line(0,wide?30:40,uw-x*2,wide?30:40,'#60768b56',1.4);
   text(title,0,(wide?83:108)+10*(1-ease(t/.24)),wide?46:62,ink,800,'left',uw-x*2-60)
  })
 }
 function scissors(x,y,scale,col,shut){
  // Pivoted blades and enamel handles, each side rotates about the same pin.
  fx(x,y,scale,()=>{
   c.save();c.shadowColor='#020713d9';c.shadowBlur=14;c.shadowOffsetY=6;
   for(let sign of [-1,1]){
    c.save();c.rotate(sign*(.08+.36*(1-shut)));
    let steel=grad(-8,0,10,0,'#647788','#fcffff','#8da4b8','#e5f2f6');
    poly([[-sign*7,-10],[sign*7,-6],[sign*5,50],[-sign*1,75],[-sign*6,17]],steel);
    line(-sign*3,8,-sign*1,64,'#ffffffb0',1.5);
    line(0,0,sign*12,-37,'#708596',12);line(0,0,sign*12,-37,steel,8);
    dot(sign*18,-52,18,'#111d2a','#07101b',15);dot(sign*18,-52,18,null,col,10);
    c.beginPath();c.arc(sign*18,-52,21,PI*1.08,PI*1.84);c.strokeStyle='#ffffffa8';c.lineWidth=2;c.stroke();
    c.restore()
   }
   c.restore();dot(0,0,10,'#dbe8ee','#627b8a',2);dot(0,0,5,'#4b586d');line(-2,2,2,-2,'#b2c5cb',2)
  })
 }
 function compareWave(){
  header('剪在哪里？','人声剪辑',mint);
  const vals=d.wave, n=vals.length;
  for(let row=0;row<2;row++){
   const good=/错|错误/.test(d.actions[0].label)?row===1:row===0,col=good?mint:red,dt=t-at(row,good?.4:.8);
   const aim=good?d.gap:d.peak;
   const active=cl((dt+.18)/.19),impact=dt>=0?Math.exp(-dt*9):0;
   const alphaCard=good?1:.82+.18*ease((dt+.42)/.33);
   const x=wide?60+row*596:46,y=wide?193:298+row*338;
   const w=wide?566:628,h=wide?305:309;
   alpha(alphaCard,()=>fx(x,y+(1-ease((t+.025-row*.04)/.21))*14,1,()=>{
    board(0,0,w,h,29);
    rr(0,0,w,h,29,null,col+(dt<0?'22':'9b'),dt<0?1.5:2.4);
    const xs=28, ww=w-xs*2,base=185;
    const move=(good?-1:1)*(1-sm((dt+.46)/.46))*ww*.18;
    const pen=xs+(aim+.5)*ww/n+move;
    icon(47,48,col,good);text(good?'字间留白':'切进波峰',86,47,35,ink,700);
    let step=ww/n;
    rr(xs-6,90,ww+12,185,15,'#08121ee6','#293748',1.5);
    clip(xs-6,90,ww+12,185,15,()=>{
     halo(pen,base,145,col+(dt<0?'16':'35'));
     for(let f=0;f<5;f++)line(xs,base+(f-2)*34,w-xs,base+(f-2)*34,'#91abb926',1);
     ruler(xs+3,98,ww-6,40,'#5e7287');
     if(!good&&dt>=-.035){rr(pen,90,w-pen,185,0,'#ff64552a');for(let k=-160;k<w;k+=15)line(pen+Math.max(0,k),k<0?90-k:90,pen+k+185,275,'#ef565515',2)}
     if(good)rr(xs+step*(aim+.5)-13,91,26,183,2,mint+'18');
     for(let i=0;i<n;i++){
       let xx=xs+(i+.5)*step;
       let hh=2+vals[i]*122;
       let cc=good?mint:(i>=aim&&dt>=-.02?red:'#8db5c9');
       let delta=i>=aim&&!good?ease(dt/.13)*8:0;
       rr(xx-step*.33+delta,base-hh/2+delta,step*.66,hh,2.3,cc)
     }
     if(dt>=-.08){glow(col,12,()=>line(pen,92,pen,276,col,3.5))}
     if(dt>=0&&dt<.36)alpha(1-dt/.36,()=>dot(pen,base,15+dt*175,null,col,3))
    });
    line(pen,125,pen,base+86,col,2.2);
    poly([[pen-8,258],[pen+8,258],[pen,248]],col);
    const xx=pen, yy=96+38*sm((dt+.19)/.19)-18*(1-impact)*cl(dt/.26);
    const shut=sm((dt+.13)/.13)*(1-.50*sm(dt/.25));
    scissors(xx,yy,.96+impact*.09,col,shut);
    alpha(ease(dt/.08),()=>{for(let k=0;k<7;k++){
       let a=(k-3)*.85+.8,r=18+(.34-impact*.34)*156;
       alpha(impact,()=>line(xx+r*Math.cos(a),base+r*Math.sin(a),xx+(r+13)*Math.cos(a),base+(r+13)*Math.sin(a),col,3))
    }});
   }))
  }
 }
 function cover(img,x,y,w,h,z=1,anchor=.49){
  if(!img)return;
  let s=Math.max(w/img.width,h/img.height)*z;
  let sw=w/s,sh=h/s;
  c.drawImage(img,(img.width-sw)/2,(img.height-sh)*anchor,sw,sh,x,y,w,h)
 }
 function speaker(x,y,col){fx(x,y,1,()=>{
   poly([[-14,-6],[-7,-6],[2,-14],[2,14],[-7,6],[-14,6]],col);
   for(let r of [10,16]){c.beginPath();c.arc(-1,0,r,-.7,.7);c.strokeStyle=col;c.lineWidth=2.6;c.stroke()}
 })}
 function spark(x,y,r,col){poly([[x,y-r],[x+r*.28,y-r*.26],[x+r,y],[x+r*.28,y+r*.26],[x,y+r],[x-r*.28,y+r*.26],[x-r,y],[x-r*.28,y-r*.26]],col)}
 function monitor(x,y,w,h,boost){
  board(x-9,y-9,w+18,h+18,24);
  clip(x,y,w,h,18,()=>{
   rr(x,y,w,h,0,'#0f1b27');
   if(d.kind==='timeline' && !wide){
    const box=336, ox=x+(w-box)*.5;
    clip(ox,y,box,h,0,()=>cover(media.preview,ox,y,box,h,1+.125*boost,.485));
    for(let side of [-1,1]){
     const L=side<0?x:ox+box,B=(w-box)/2;
     rr(L,y,B,h,0,grad(L,y,L,y+h,'#131f2e','#0d1420'));
     line(side<0?ox:ox+box,y,side<0?ox:ox+box,y+h,'#415467',1.5);
     if(side<0){
      speaker(L+B*.5,y+44,mint);
      for(let i=0;i<2;i++){
       let power=.13+.86*d.wave[Math.min(d.wave.length-1,Math.floor(p*(d.wave.length-3))+i)];
       for(let k=0;k<24;k++){
        let cc=k<17?mint:k<21?amber:red;
        rr(L+42+30*i,y+238-7*k,22,4.5,1,k/24<power?cc:'#2f4050')
       }
      }
      text('原声',L+B*.5,y+271,22,ink,600,'center')
     }else{
      spark(L+B*.5,y+45,15,violet);spark(L+B*.5+14,y+32,6,violet);
      let cx=L+B*.5,cy=y+h*.46;
      dot(cx,cy,43,'#1b2437','#475370',5);
      c.beginPath();c.arc(cx,cy,43,-PI/2,PI*(.3+boost*1.12));c.lineWidth=5;c.strokeStyle=violet;c.stroke();
      for(let x0 of [-1,1])for(let y0 of [-1,1]){
       let a=(16+boost*8),u=cx+a*x0,v=cy+a*y0;
       line(u,v,u-x0*10,v,ink,3);line(u,v,u,v-y0*10,ink,3)
      }
      text((100+Math.round(boost*12.5))+'%',cx,y+222,24,violet,600,'center',104,mono);
      text('缩放',cx,y+271,22,ink,600,'center')
     }
    }
   }else cover(media.preview,x,y,w,h,1+.115*boost,.47);
   rr(x,y,w,h,0,grad(x,y+h*.77,x,y+h,'#060a1000','#060a104d'));
   if(boost>0){
    rr(x,y,w,h,0,'#bf9aff20');
    const f=cl((t-at(1,.8)+.08)/.42);
    const xx=x-w*.4+w*1.8*f;
    alpha(boost,()=>{rr(x,y,w,h,0,grad(xx-w*.30,y,xx+w*.20,y+h*.34,'#fcdfff00','#fff4ed6b','#fffbff00'))})
   }
   if(wide||d.kind!=='timeline')for(let i of [0,1])for(let j of [0,1]){
     let sx=i?-1:1,sy=j?-1:1,xx=x+w*i+sx*20,yy=y+h*j+sy*20;
     line(xx,yy,xx+23*sx,yy,'#ffffffe6',2);line(xx,yy,xx,yy+sy*23,'#ffffffe6',2)
   }
   if(wide||d.kind!=='timeline')text(timecode(now),x+w-42,y+h-34,21,ink,600,'right',180,mono)
  });
  if(boost>0)alpha(boost,()=>glow(violet,22,()=>rr(x,y,w,h,18,null,'#dbcaff',5)));
 }
 function timeline(){
  const duration=d.frames/d.fps;
  const soundIndex=d.actions.findIndex(a=>/音|乐|声|旁白|混响|降噪/.test(a.label));
  const fxIndex=d.actions.findIndex(a=>/效|动|滤镜|转场|调色|关键帧/.test(a.label)&&!/音/.test(a.label));
  const sound=t-at(soundIndex>=0?soundIndex:0,.50), visual=t-at(fxIndex>=0?fxIndex:1,.80);
  const impact=sm((visual+.095)/.145)*(1-sm((visual-.06)/.47));
  const appear=sm((sound+.055)/.49);
  header('剪辑时间线','画面与声音',amber);
  if(wide)monitor(62,205,458,305,impact);else monitor(56,302,608,309,impact);
  const x=wide?555:42,y=wide?184:661,w=wide?666:636;
  fx(x,y,wide?1:1,()=>{
   board(0,0,w,wide?351:319);
   const l=91,r=w-20,tw=r-l;const xx=l+tw*(.055+.89*p);
   const z=wide?1.10:1;
   c.save();c.scale(1,z);
   ruler(l,21,tw,50,'#a7bac7');
   for(let i=0;i<3;i++){
    let yy=[50,147,227][i],laneH=[84,67,67][i];
    let col=[amber,mint,violet][i];
    rr(l,yy,tw,laneH,11,'#09121e','#2d4056',1.6);
    if(i===0){rr(29,80,30,22,5,null,amber,3);poly([[41,85],[41,97],[51,91]],amber)}
    else if(i===1)speaker(45,yy+laneH*.5,col);
    else {spark(43,yy+laneH*.5+2,17,col);spark(56,yy+laneH*.5-11,7,col)}
    if(i===0){
     clip(l,yy,tw,laneH,10,()=>{
      for(let j=0;j<media.strip.length;j++){
       let a=tw/media.strip.length;cover(media.strip[j],l+a*j,yy,a+.4,laneH,1.01,.47);
       line(l+a*j,yy,l+a*j,yy+laneH,'#060d18bf',2.6)
      }
      rr(l,yy,tw,laneH,0,grad(l,yy,l,yy+laneH,'#070d1712','#070d1700','#070d1755'))
     });rr(l,yy,tw,laneH,10,null,amber,2.4)
    }else if(i===1){
     rr(l,yy,tw,laneH,10,'#113a3988');
     let count=d.wave.length, step=(tw-16)/count;
     for(let j=0;j<count;j++){
       const origin=(xx-l-8)/(tw-16);
       let dist=Math.abs((j+.5)/count-origin);
       let height=2.6+49*d.wave[j]*ease((appear*1.14-dist)/.17);
       rr(l+8+j*step,yy+laneH*.5-height/2,step*.64,height,2,appear>.01?mint:'#377579')
     }
     alpha(1-ease(sound/.12),()=>text(d.labels[soundIndex>=0?soundIndex:0],l+16,yy+laneH/2,23,mint,700,'left',122));
     if(appear>0)alpha(.6*(1-sm((sound-.20)/.4)),()=>rr(l,yy,tw,laneH,10,null,mint,3));
    }else{
     rr(l,yy,tw,laneH,10,'#33265570');
     let f=Math.min(r-89,l+tw*(.055+.89*at(fxIndex>=0?fxIndex:1,.8)/duration));
     let point=cl((visual+.24)/.22);
     const left=f-94*ease(point),right=Math.min(r,f+94*ease(point));
     if(right-left>3)glow('#a380ff77',16,()=>rr(left,yy,right-left,laneH,10,grad(left,yy,right,yy+laneH,'#7956bf','#5140a0'),violet,2));
     for(let j=0;j<8;j++)dot(l+18+j*(tw-36)/7,yy+laneH*.5,2.2,'#e2d8ff5d');
     if(point>.4){text('推近',f,yy+laneH*.5,24,ink,700,'center',88);for(let s of [-1,1]){let u=f+s*54;poly([[u,yy+26],[u+7,yy+33],[u,yy+40],[u-7,yy+33]],ink)}}
     text(d.labels[fxIndex>=0?fxIndex:1],l+16,yy+laneH/2,23,violet,700,'left',122)
    }
   }
   glow('#ffba4699',11,()=>line(xx,27,xx,299,amber,3.5));
   poly([[xx-12,13],[xx+12,13],[xx+12,26],[xx,38],[xx-12,26]],amber);
   c.restore()
  })
 }
 function diagram(){
  // A tiny, closed scene language. Events refer to verified speech anchors.
  const g=d.diagram;
  if(!g||!Array.isArray(g.nodes)||g.nodes.length>10||!Array.isArray(g.links)||g.links.length>14||
     !Array.isArray(g.events)||g.events.length>25)throw Error('图解参数错误');
  const x0=wide?108:91,y0=wide?196:354,dx=uw-2*x0,dy=wide?264:486;
  const loc=new Map();
  const stamped=g.events.map(e=>({...e,time:at(e.anchor)}));
  let current=0;
  for(let i=0;i<d.actions.length;i++)if(at(i)<=t)current=i;
  let activeName=d.labels[current];
  // Kinetic chapter rail. Markers indicate events, never measured quantities.
  let tabWidth=(uw-2*(wide?76:41))/d.labels.length;
  fx(wide?76:41,wide?60:149,1,()=>{
   for(let i=0;i<d.labels.length;i++){
    let xx=tabWidth*i,col=i===current?mint:i<current?'#a9c7cb':'#637f94';
    const progress=cl((t-at(i))/(Math.max(.08,(i+1<d.actions.length?at(i+1):len)-at(i))));
    text(d.labels[i],xx+tabWidth*.5,0,wide?29:30,col,i===current?700:500,'center',tabWidth-18);
    rr(xx+6,wide?34:49,tabWidth-12,4,2,'#34475a');
    if(t>=at(i))glow(mint,10,()=>rr(xx+6,wide?34:49,(tabWidth-12)*progress,4,2,mint))
   }
  });
  function steps(id){return stamped.filter(e=>e.target===id)}
  for(let q of g.nodes){
   const list=steps(q.id);
   let vis=list.find(e=>e.op==='show'||e.op==='hide')?.op==='show'?0:1;
   let hit=0;
   for(let e of list)if(t>=e.time){
    let k=t-e.time;
    if(e.op==='show')vis=ease(k/.32);
    if(e.op==='hide')vis=1-sm(k/.32);
    if(e.op==='pulse'||e.op==='show')hit=Math.max(hit,Math.sin(PI*cl(k/.51)))
   }
   loc.set(q.id,{...q,u:x0+dx*q.x/100,v:y0+dy*q.y/100,vis,hit})
  }
  const kinds={cloud:'#67d3ff',hub:'#93aaff',gate:'#60efc8',server:'#e0c3ff',leaf:mint,coin:amber,bulb:amber,check:mint};
  const sizes=Array.from(loc.values());
  let minDist=Infinity;
  for(const a of sizes)for(const b of sizes)if(a!==b)minDist=Math.min(minDist,Math.hypot(a.u-b.u,a.v-b.v));
  const R=Math.max(.46,Math.min(wide?1.06:.91,minDist/124));
  function packet(x,y,angle,col,scale=1,box=false){
   fx(x,y,scale,()=>{
    c.rotate(angle);
    if(box){
     rr(-13,-9,26,18,5,col,'#ffefd688',1.4);line(-8,-5,0,1,'#744216',2);line(8,-5,0,1,'#744216',2)
    }else{
     rr(-32,-3.5,33,7,3.5,grad(-32,0,0,0,col+'00',col+'80'));
     glow(col,13,()=>dot(0,0,7,col));dot(1,-1.5,2.5,'#ffffffeb')
    }
   })
  }
  const warnings=new Set();
  for(const l of g.links){
   const a=loc.get(l.from),b=loc.get(l.to);
   if(!a||!b)throw Error('图解连线缺少节点');
   const on=Math.min(a.vis,b.vis);
   if(on<.01)continue;
   const ax=a.u,ay=a.v,bx=b.u,by=b.v,m=(ax+bx)/2;
   const len=Math.max(1,Math.hypot(ax-bx,ay-by));
   const pos=s=>[ax+(bx-ax)*(.5*s*(3-3*s+2*s*s)),ay+(by-ay)*(s*s*(3-2*s))];
   function heading(f){
    let p1=pos(f-.002),p2=pos(f+.002);return Math.atan2(p2[1]-p1[1],p2[0]-p1[0])
   }
   const history=steps(l.id).filter(e=>e.time<=t),event=history[history.length-1];
   const stage=event?event.op:'stop',dt=event?t-event.time:0;
   const col=stage==='queue'?amber:stage==='release'?mint:stage==='stop'?'#6685a0':kinds[a.icon]||mint;
   if(stage==='queue')warnings.add(b.id);
   alpha(on,()=>{
    c.beginPath();c.moveTo(ax,ay);c.bezierCurveTo(m,ay,m,by,bx,by);
    c.strokeStyle='#040b15';c.lineWidth=19;c.stroke();
    c.strokeStyle=col+'36';c.lineWidth=14;c.stroke();
    c.strokeStyle=col+'92';c.lineWidth=2.2;c.stroke();
    let [xx,yy]=pos(.66);
    fx(xx,yy,1,()=>{c.rotate(heading(.66));line(-8,-7,1,0,col,2.5);line(-8,7,1,0,col,2.5)});
    if(stage==='stop')return;
    let n=Math.max(3,Math.round(len/70));
    let speed=330/len;
    const slots=Math.max(2,Math.min(10,Math.floor((len-90)/(30*R))));
    const rest=i=>.91-i*.76/slots;
    if(stage==='queue'){
     for(let i=0;i<slots;i++){
      const q=dt*speed-i*.137;
      if(q<0)continue;
      const f=Math.min(rest(i),q);
      packet(...pos(f),heading(f),amber,R*.98,true)
     }
    }else{
     if(stage==='release'&&dt<1.5){
       for(let i=0;i<slots;i++){
        let f=rest(i)+ease((dt-i*.032)/1.4);
        if(f<.995)packet(...pos(f),heading(f),amber,R*.98,true)
       }
     }
     let span=stage==='release'?.64:1;
     for(let j=0;j<n;j++){
      let v=(dt*speed+1-j/n+100)%1;
      if(v>dt*speed+.001)continue;
      packet(...pos(v),heading(v),col,R*span)
     }
    }
   });
  }
  function glyph(type,color,hit){
   const e=ink;
   if(type==='cloud'){
    rr(-29,-3,59,21,10,e);dot(-15,0,13,e);dot(-3,-8,16,e);dot(14,-3,11,e);
    line(-14,6,12,6,'#387b97',3);line(6,0,12,6,'#387b97',3);line(6,12,12,6,'#387b97',3)
   }else if(type==='server'||type==='store'){
    for(let i=0;i<3;i++){
     rr(-25,-26+i*19,50,15,5,e);dot(-16,-18.5+i*19,2.6,'#754ab9');line(-5,-18+i*19,14,-18+i*19,'#855da9',3)
    }
   }else if(type==='gate'){
    for(let i of [-1,1]){
     rr(-26,i*23-6,52,12,4,grad(-26,0,26,0,'#8fa5ba','#e7f3fd','#8faec0'),ink,1);
     for(let j=0;j<3;j++)dot(-15+15*j,i*23,2.8,j===Math.floor(t*7)%3?color:'#173f42')
    }
    glow(color,10,()=>{line(-22,0,20,0,color,5);line(8,-9,20,0,color,5);line(8,9,20,0,color,5)})
   }else if(type==='hub'){
    for(let i=0;i<6;i++){
     let ang=i*PI/3+t*.50;
     let x=24*Math.cos(ang),y=24*Math.sin(ang);line(0,0,x,y,color,3);dot(x,y,5,e)
    }
    dot(0,0,11,color)
   }else if(type==='person'){dot(0,-12,12,e);rr(-23,5,46,21,11,e)}
   else if(type==='check'){line(-21,0,-6,16,mint,7);line(-6,16,24,-18,mint,7)}
   else if(type==='clock'||type==='coin'){
    dot(0,0,24,null,color,5);
    if(type==='clock'){line(0,0,0,-15,e,4);line(0,0,13,6,e,4)}
    else{line(-10,0,10,0,color,4);line(0,-10,0,10,color,4)}
   }else if(type==='screen'){
    rr(-26,-21,52,34,5,null,e,4);line(0,14,0,23,e,4);line(-16,23,16,23,e,4);line(-12,3,11,-9,color,4)
   }else if(type==='box'){
    poly([[-25,-10],[0,-24],[25,-10],[0,4]],e);
    poly([[-25,-6],[-2,8],[-2,30],[-25,15]],color);poly([[25,-6],[2,8],[2,30],[25,15]],'#7991ad')
   }else if(type==='file'){
    rr(-18,-25,36,50,4,e);for(let k=0;k<3;k++)line(-11,-9+k*9,9,-9+k*9,'#356487',3)
   }else if(type==='gear'){
    dot(0,0,16,null,e,8);for(let i=0;i<8;i++){let a=PI*i/4+t;line(18*Math.cos(a),18*Math.sin(a),26*Math.cos(a),26*Math.sin(a),e,7)}
   }else if(type==='leaf'){
    c.beginPath();c.moveTo(-19,17);c.quadraticCurveTo(-29,-23,24,-24);c.quadraticCurveTo(26,24,-19,17);c.fillStyle=mint;c.fill();line(-24,27,12,-12,e,4)
   }else if(type==='bulb'){
    glow(color,20,()=>dot(0,-7,19,color));line(-8,18,8,18,e,4);line(-5,25,5,25,e,3)
   }else{
    rr(-22,-18,44,38,10,null,e,4);rr(22,-6,6,12,2,e);rr(-16,-11,28,23,4,color)
   }
  }
  for(const q of sizes){
   const color=warnings.has(q.id)?amber:(kinds[q.icon]||'#87cde9');
   if(!q.vis)continue;
   alpha(q.vis,()=>fx(q.u,q.v,R*(.7+.3*q.vis+.08*q.hit),()=>{
     halo(0,0,116,color+'25');
     if(q.hit)alpha(q.hit,()=>dot(0,0,55+q.hit*18,null,color,2));
     rr(-43,-38,86,84,21,'#030813','#030813',5);
     rr(-43,-42,86,83,21,grad(-7,-42,17,41,'#2b4055','#101d2c'),color+'c0',2.4);
     rr(-38,-37,76,72,17,null,'#ffffff14',1.4);
     glyph(q.icon,color,q.hit);
     if(q.label)text(q.label,0,72,23,ink,600,'center',125)
   }))
  }
 }


 function infographic(){
  const names={compare:['两项对照','对照'],steps:['操作流程','步骤'],cause:['条件与结果','因果关系'],number:['关键数值','数据'],demo:[d.demo?'现场演示':'原片回看','操作']};
  const mode=d.kind,n=d.labels.length,palette=literalPalette(d.labels,[mint,amber,violet]);
  const key=names[mode]||names.demo;
  header(key[0],key[1],mint);
  const boxW=wide?1156:624,x=wide?62:48,top=wide?191:303,hh=wide?333:645;
  if(mode==='demo'){
    let mh=wide?325:505,mw=wide?670:606;
    monitor(wide?65:56,top+9,mw,mh,0);
    const dx=wide?955:360,dy=wide?365:top+595;
    fitted(d.labels[0],dx,dy,wide?38:42,mint,wide?400:580);
    let by=wide?top+mh-10:top+mh-10;
    rr(x+34,by,mw-54,5,3,'#00000077');rr(x+34,by,(mw-54)*p,5,3,mint);
    dot(x+34+(mw-54)*p,by+2,6,ink);
    return
  }
  if(mode==='number'){
    const maxN=Math.min(n,3);
    const quantities=d.labels.map(a=>a.match(/^(\d+(?:\.\d+)?)([^0-9.,]+)?$/u));
    const comparable=quantities.every(q=>q&&q[2]===quantities[0][2]);
    const high=comparable?Math.max(...quantities.map(q=>Number(q[1]))):0;
    const block=(hh-18*(maxN-1))/maxN;
    for(let i=0;i<maxN;i++){
      let dt=t-at(i,.3+i*.15),pulse=sm((dt+.19)/.24),col=palette[i],cy=top+i*(block+18)+block/2;
      board(x,cy-block/2,boxW,block,25);
      const R=Math.min((block-24)*.42,wide?115:125);
      let cx=x+(wide?156:115);
      fx(cx,cy,1,()=>{
        halo(0,0,R*1.26,col+'20');dot(0,0,R*.82,null,'#8496b439',2);
        for(let k=0;k<36;k++){
          const a=(k/18-.5)*PI;
          let r=R*(k%3===0?.72:.81);
          line(r*Math.cos(a),r*Math.sin(a),R*.95*Math.cos(a),R*.95*Math.sin(a),
               k/36<=pulse?col:'#718093',Math.max(1.2,R*.035))
        }
        dot(0,0,R*.21,col+'44',col,2);dot(0,0,R*.09,col)
      });
      let max=boxW-(wide?350:236);
      fx(x+boxW-max/2-12,cy,1+.045*Math.sin(PI*pulse),()=>{
       text(d.labels[i],0,7*(1-pulse),Math.min(115,block*.49),i===0||pulse>.15?ink:muted,700,'center',max-30);
       // Draw proportional bars only for quantities with matching literal units.
       let scale=1;
       if(high>0&&comparable&&maxN>1)scale=Number(quantities[i][1])/high;
       else if(high>0&&comparable&&/^[%％]$/.test(quantities[i][2])&&high<=100)scale=high/100;
       rr(-max*.39,block*.32,max*.78,8,4,'#53637766');
       rr(-max*.39,block*.32,max*.78*pulse*scale,8,4,col)
      })
    }
    return
  }
  const chain=mode==='cause'||mode==='steps',side=wide||mode==='compare';
  const pad=chain?(wide?64:54):20;
  const bw=side?(boxW-(n-1)*pad)/n:boxW;
  const bh=side?hh:(hh-(n-1)*pad)/n;
  for(let i=0;i<n;i++){
    const col=palette[i],delta=t-at(i,(i+.3)/n),u=sm((delta+.18)/.31);
    let px=x+(side?i*(bw+pad):0),py=top+(side?0:i*(bh+pad));
    fx(px,py+(1-u)*7,1,()=>{
     board(0,0,bw,bh,23);
     alpha(.27+.73*u,()=>rr(0,0,bw,bh,23,null,col,2));
     let cx=side?bw/2:89,cy=side?bh*.31:bh/2;
     let r=Math.min(62,side?bh*.178:bh*.29);
     fx(cx,cy,r/54,()=>{
      halo(0,0,103,col==='#161a21'?'#ffffff88':col+'23');
      if(mode==='compare'){
       for(let k=2;k>=0;k--){
        let y=12*k-10+u*5*k+3*Math.cos(3*t+k);
        poly([[-50,y],[0,y-27],[50,y],[0,y+27]],k?col+'55':col);
        line(-50,y,0,y+27,'#efffff87',1.6);line(0,y+27,50,y,'#efffff87',1.6)
       }
      }else if(mode==='cause'){
       if(i===0){
        for(let k=0;k<3;k++)dot(0,0,20+k*16+8*((p*4)%1),null,col+'aa',3);
        dot(0,0,12,col)
       }else {
        for(let j=0;j<7;j++){
         let a=j*2*PI/7+u*.23,dx=Math.cos(a)*57,dy=Math.sin(a)*57;
         line(0,0,dx,dy,col+'a0',3);dot(dx,dy,6+u*3,col)
        }
        dot(0,0,19,col)
       }
      }else{
       dot(0,0,46,col+'16',col,3);
       text((i+1).toString().padStart(2,'0'),0,0,39,col==='#161a21'?ink:col,700,'center',82,mono)
      }
     });
     if(side)fitted(d.labels[i],bw/2,bh*.706,wide?44:43,ink,bw-44,3);
     else fitted(d.labels[i],(bw+142)/2,bh/2,40,ink,bw-191,2);
     rr(24,bh-18,(bw-48)*u,4,2,col)
    });
    if(chain&&i>0){
     const ux=side?px-pad/2:px+bw/2,uy=side?py+bh/2:py-pad/2;
     fx(ux,uy,1,()=>{
      if(!side)c.rotate(PI/2);
      line(-pad/2+5,0,pad/2-7,0,'#8096aa',3);
      glow(col,10,()=>dot(-pad/2+5+(pad-15)*u,0,5,col));
      poly([[pad/2-3,0],[pad/2-17,-10],[pad/2-17,10]],col)
     })
    }
  }
 }

 c.save();c.scale(W/uw,H/uh);c.lineJoin='round';c.lineCap='round';bg();
 if(d.kind==='cut')compareWave();else if(d.kind==='timeline')timeline();
 else if(d.kind==='diagram')diagram();else infographic();
 c.restore();
}
if(typeof module!=='undefined'){module.exports=drawScene;module.exports.literalPalette=literalPalette}
