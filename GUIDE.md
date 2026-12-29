# 从粗剪到定稿

1. [口播](references/talk.md)用声音判断停顿。运行 `python3 video.py talk input.mp4 --out outputs/take`，通过审片页检查删减。想恢复第 3 段可运行 `python3 video.py talk-render outputs/take/plan.json --restore 3 --out outputs/revised`。
2. [动画导演](references/director.md)可重用剪辑计划。先检查人名、数字和否定词，再从分镜表核对画面动作与原话。长片可分章检查。自定义场景参见[图形协议](references/planning.md)。
3. [动画示例](demo/diagram/README.md)导出后，运行 `python3 scripts/sfx.py outputs/diagram/broll.mp4 demo/diagram/sfx.json --out outputs/sound.mp4`。清单里的 at 是成片秒数。新视频请重新选点，可选 click、thump、air、coin。
4. 录屏走[录屏剪辑](references/screencut.md)。另有 [HyperFrames](references/hyperframes.md) 和 [MuseTalk](references/musetalk.md) 可选接入，口型同步只使用获得授权的真人视频和音频。
