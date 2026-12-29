'use strict';
const fs=require('node:fs'),path=require('node:path'),{once}=require('node:events');
const {createCanvas,loadImage,GlobalFonts}=require('@napi-rs/canvas');
const draw=require('./scene.js');
if(process.env.VIDEO_AGENT_FONT) GlobalFonts.registerFromPath(process.env.VIDEO_AGENT_FONT,'PingFang SC');
(async()=>{
 if(process.argv[2]==='--check'){
   const ctx=createCanvas(160,80).getContext('2d');ctx.font='bold 40px "PingFang SC", "Noto Sans CJK SC", sans-serif';
   const a=ctx.measureText('剪'); if(!a.width) throw Error('需要可用的简体中文字体');
   console.log('Canvas 2D ready');return;
 }
 const root=path.resolve(process.argv[2]), d=JSON.parse(fs.readFileSync(path.join(root,'scene.json'),'utf8'));
 const load=async file=>{if(!/^[a-z0-9_-]+\.jpg$/.test(file))throw Error('素材名错误');return loadImage(fs.readFileSync(path.join(root,file)))};
 const media={strip:await Promise.all(d.strip.map(load)),preview:null};
 const s=createCanvas(d.width,d.height),c=s.getContext('2d');
 for(let i=0;i<d.frames;i++){
   if(d.preview.length)media.preview=await load(d.preview[Math.min(i,d.preview.length-1)]);
   draw(c,d,i,media);
   if(!process.stdout.write(s.data()))await once(process.stdout,'drain');
 }
})().catch(e=>{console.error(e.message);process.exitCode=1});
