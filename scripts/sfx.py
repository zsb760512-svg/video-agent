"""Render original interface sounds from an explicit, local list of timestamped cues."""
import json,sys,subprocess as sp
from pathlib import Path
import math,random,wave,array
R=48000
random.seed(222)
b=array.array('f',[0])*(2)
def fx(t,d,f,g,db,noise=0,shape=0,pan=0,warp=0):
 p=v=q=0;a=[]
 for i in range(int(R*d)):
  x=i/R;u=x/d
  p+=math.tau*(g+(f-g)*(1-u)**3+warp*math.sin(37*x))/R
  n=random.uniform(-1,1);v+=.21*(n-v);q+=.04*(n-q)
  env=[math.exp(-5*u),math.sin(math.pi*u)**2,math.sin(math.pi*u)**.45][shape]
  a.append((math.sin(p)+.18*math.sin(p*2.04)+noise*(v-q))*env*min(1,x/.002,(d-x)/.014))
 scale=10**(db/20)/max(map(abs,a))
 for i,v in enumerate(a):
  j=(round(t*R)+i)*2
  if j+1>=len(b):break
  b[j]+=scale*v*(1-max(pan,0));b[j+1]+=scale*v*(1+min(pan,0))
def thump(t,db=-11):
 fx(t,.31,209,54,db);fx(t,.085,500,140,db-4,3)
def air(t,d=.32,db=-17,pan=0):
 fx(t,d,180,55,db,16,1,pan)
def click(t,pan=0):
 fx(t,.046,1950,600,-14,4,0,pan);fx(t+.041,.063,1150,420,-18,3,0,pan)
def coin(t):
 for dt,h in [(0,1350),(.081,1940)]:
  fx(t+dt,.38,h,h,-16,0,0,.14)
  fx(t+dt,.16,h*1.61,h*1.61,-24)
def main():
 sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
 from video_agent import configure_path
 configure_path()
 global b
 import argparse,tempfile
 p=argparse.ArgumentParser(description="根据成片秒数添加原创短提示音，保留画面")
 p.add_argument("movie",type=Path)
 p.add_argument("cues",type=Path)
 p.add_argument("--out",required=True,type=Path)
 opts=p.parse_args()
 src=opts.movie.resolve()
 if not src.is_file() or opts.out.exists():p.error("请提供本地成片和新输出路径")
 duration=float(sp.check_output(["ffprobe","-v","error","-protocol_whitelist","file","-show_entries","format=duration","-of","csv=p=0",str(src)]))
 sounds=dict(click=click,coin=coin,air=air,thump=thump)
 cues=json.loads(opts.cues.read_text("utf8"))
 if not isinstance(cues,list) or not 1<=len(cues)<=2000:p.error("需要 1 至 2000 条提示音")
 samples=[]
 for cue in cues:
  t=cue["at"]
  if type(t) not in (int,float) or not 0<=t<duration or cue["sound"] not in sounds:p.error("时间或提示音名称错误")
  b=array.array('f',[0])*R
  sounds[cue["sound"]](0)
  samples.append((round(t*R)*2,array.array('h',(int(v*32767) for v in b))))
 with tempfile.TemporaryDirectory() as tmp:
  f=Path(tmp)/"fx.wav"
  with wave.open(str(f),"wb") as out:
   out.setparams((2,2,R,0,"NONE","NONE"))
   for start in range(0,round(duration*R)*2,R*2):
    block=array.array('h',[0])*min(R*2,round(duration*R)*2-start)
    for at,pcm in samples:
     for i in range(max(start,at),min(start+len(block),at+len(pcm))):
      block[i-start]=max(-32768,min(32767,block[i-start]+pcm[i-at]))
    out.writeframes(block.tobytes())
  sp.run(["ffmpeg","-v","error","-n","-protocol_whitelist","file","-i",str(src),"-i",str(f),"-filter_complex","[0:a:0]aformat=channel_layouts=stereo[v];[v][1:a]amix=inputs=2:normalize=0:duration=first,alimiter=limit=0.84:latency=1:level=false[a]","-map","0:v:0","-map","[a]","-c:v","copy","-c:a","aac","-b:a","224k","-movflags","+faststart",str(opts.out.resolve())],check=True)
if __name__=="__main__":main()
