"""Local-only planning regression tests. No media, credentials or network required."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import director_plan as dp


def transcript(n=20):
    """Two-second caption cells from a fictional botany lecture with a cut in the lead-in."""
    cues=[]
    tokens=[]
    for i in range(n):
        lines=("温室里多了新的品种", f"第{i+1}组的湿度为68%", "我记得那天很开心", "冷空气会沿坡面流动",
               "先把花盆洗净再把种子放入", "根系在向下生长", "因为缺水所以叶片卷曲", "这片叶子刚展开",
               "之前很稀疏，现在很茂密", "等到秋天再来观察")
        text=lines[i%len(lines)]
        cues.append(dict(start=i*2,end=i*2+2,text=text,highlight=""))
        for j,c in enumerate(dp.norm(text)):
            src=2+i*2+.1+1.7*j/len(dp.norm(text))
            tokens.append(dict(anchor=round(src,5),start=src-.1,text=c,granular=True))
    return dict(fps=25,ranges=[[50,50+n*50]],captions=cues,tokens=tokens,output_duration=n*2,
                input="private-example.mp4",sha256="omitted",proofread=True)


def fake(config,system,payload):
    if payload["task"]=="outline":
        return dict(chapters=[dict(id=c["id"],title="栽培记录",summary="观察本阶段湿度")
                              for c in payload["chapters"]])
    return dict(shots=[dict(first_id=c["id"],last_id=c["id"],kind="number",quote=c["text"],
                            anchors=["68%"],labels=["68%"],reason="量化湿度",priority=90)
                       for c in payload["captions"] if "68%" in c["text"]])


class PlannerTest(unittest.TestCase):
    def test_cut_ranges_and_proofread(self):
        plan=transcript()
        plan["ranges"]=[[0,50],[120,1070]]
        plan["tokens"]=[dict(start=2,text="盐",anchor=2),dict(start=5,text="水",anchor=5),
                        dict(start=5.5,text="量",anchor=5.5),dict(start=5.8,text="大",anchor=5.8)]
        plan["captions"][1]["text"]="水的量大"
        tl=dp.Timeline(plan)
        a=tl.actions(1,1,["水","的","量"])
        self.assertEqual([w["at"] for w in a],[2.2,2.45,2.7])
        self.assertEqual(a[1]["basis"],"caption")
        self.assertEqual(a[2]["source_at"],5.5)
        self.assertIsNone(tl.to_output(2))
        self.assertEqual(tl.to_output(4.8),2)

    def test_fractional_frame_and_number_identity(self):
        timeline=dp.Timeline(dict(fps=30,output_duration=2,ranges=[[0,31],[90,119]],
                                   captions=[dict(start=0,end=2,text="示范")]))
        self.assertAlmostEqual(timeline.to_source(1.033333),3.0)
        p=transcript(4)
        p["captions"][1]["text"]="湿度变为6.8%"
        b=dp.build(p)
        shot=next(s for s in b["shots"] if s["kind"]=="number")
        shot["quote"]=shot["quote"].replace("6.8%","68%")
        with self.assertRaises(ValueError):
            dp.build(p,storyboard=b)

    def test_context(self):
        p=transcript(12)
        p["tokens"]=[]
        texts=["准备课堂示范","先把标题放上去","完整示范一次","这里的正确，那里错误","再来看看",
               "先观察下一轮","记录下变化","小组轮换","观察结果","这时再看","总结今天的实验","下课"]
        for row,t in zip(p["captions"],texts):
            row["text"]=t
        self.assertIn("compare",[s["kind"] for s in dp.build(p)["shots"]])
        p["captions"][2]["text"]="移动镜头找准切点"
        p["captions"][7]["text"]="导入剪辑素材"
        p["captions"][8]["text"]="选择配乐、旁白"
        board=dp.build(p)
        self.assertEqual([s["kind"] for s in board["shots"]],["cut","timeline"])
        self.assertEqual(board["shots"][1]["labels"],["配乐","旁白"])

    def test_long(self):
        for count in (900,1800):
            p=transcript(count)
            board=dp.build(p)
            chapters=board["chapters"]
            shots=board["shots"]
            self.assertEqual(chapters[0]["start"],0)
            self.assertEqual(chapters[-1]["end"],count*2)
            self.assertGreater(len(chapters),10)
            self.assertTrue(all(a["end"]==b["start"] for a,b in zip(chapters,chapters[1:])))
            self.assertTrue(all(b["start"]-a["end"]>=1.25 for a,b in zip(shots,shots[1:])))
            self.assertLessEqual(len(shots),count*2/15)
            self.assertGreater(shots[-1]["start"],count*2-70)
            self.assertFalse(any("开心" in s["quote"] for s in shots))
            self.assertTrue(all(a["basis"]=="token" for s in shots for a in s["actions"]))
            self.assertEqual(dp.build(p,storyboard=board)["shots"],shots)
            spans=list(dp.windows(dp.Timeline(p)))
            self.assertLessEqual(max(b-a for a,b in spans),52)
            self.assertTrue(all(0<a[1]-b[0]<=4 for a,b in zip(spans,spans[1:])))

    def test_relink(self):
        p=transcript(60)
        board=dp.build(p)
        first=board["shots"][0]
        first["labels"][0]="修改的标题"
        first["enabled"]=False
        first["start"]-=.16
        p["ranges"]=[[0,3050]]
        p["output_duration"]+=2
        for c in p["captions"]:
            c["start"]+=2
            c["end"]+=2
        p["captions"].insert(0,dict(start=0,end=2,text="重新保留开场"))
        new=dp.build(p,storyboard=board)
        self.assertTrue(new["relocated"])
        moved=new["shots"][0]
        self.assertEqual(moved["labels"],first["labels"])
        self.assertFalse(moved["enabled"])
        self.assertAlmostEqual(moved["start"],first["start"]+2)
        self.assertAlmostEqual(moved["actions"][0]["at"],first["actions"][0]["at"]+2)

    def test_reject_invalid_import(self):
        p=transcript()
        original=dp.build(p)
        for change in (dict(quote="凭空杜撰"),dict(start=-1),dict(end=float("nan")),
                       dict(enabled="false"),dict(kind="other"),dict(actions=[]),
                       dict(labels=[]),dict(chapter="missing")):
            bad=copy.deepcopy(original)
            bad["shots"][0].update(change)
            with self.assertRaises(ValueError):
                dp.build(p,storyboard=bad)
        bad=copy.deepcopy(original)
        bad["shots"].append(dict(bad["shots"][0],id="extra"))
        with self.assertRaises(ValueError):
            dp.build(p,storyboard=bad)

    def test_provider_resume_and_cache(self):
        p=transcript(100)
        provider={"model":"local-mock","key_env":"PRIVATE_ENV_NAME"}
        seen=[]
        def fail_once(c,s,d):
            self.assertNotIn("private",str(d))
            self.assertNotIn("tokens",str(d))
            seen.append(d["task"])
            if len(seen)==3:
                raise ValueError("mock interrupted")
            return fake(c,s,d)
        with tempfile.TemporaryDirectory() as tmp,patch("director_api.generate",side_effect=fail_once):
            folder=Path(tmp)
            with self.assertRaisesRegex(ValueError,"mock interrupted"):
                dp.build(p,provider=provider,cache=folder)
            self.assertEqual(len(list(folder.glob("*.json"))),2)
            board=dp.build(p,provider=provider,cache=folder)
            self.assertEqual(seen.count("outline"),1)
            self.assertEqual(len(seen),len(list(dp.windows(dp.Timeline(p))))+2)
            self.assertTrue(board["shots"])
            n=len(seen)
            self.assertEqual(dp.build(p,provider=provider,cache=folder),board)
            self.assertEqual(len(seen),n)
            next(folder.glob("select*.json")).write_text("{",encoding="utf8")
            self.assertEqual(dp.build(p,provider=provider,cache=folder),board)
            self.assertEqual(len(seen),n+1)
            self.assertFalse(any("PRIVATE_ENV_NAME" in f.read_text() for f in folder.glob("*.json")))

    def test_provider_rejects_invented_text(self):
        def broken(c,s,d):
            result=fake(c,s,d)
            if d["task"]=="select":
                result["shots"][0]["anchors"]=["新增的无关词"]
            return result
        with patch("director_api.generate",side_effect=broken):
            with self.assertRaisesRegex(ValueError,"原话"):
                dp.build(transcript(),provider={"model":"mock"})


    def test_parallel_predicates_without_punctuation(self):
        for phrase,left,right in [("谁更快谁更慢","快","慢"),("哪边算对哪边算错","对","错"),
                                  ("哪类是成功哪类是失败","成功","失败")]:
            self.assertEqual(dp.comparison(phrase),(left,right))
        for phrase in ("面积有多少","测过多少，少了几棵","对不起，我弄错了","这组的测量对象有错误",
                       "多肉植物每天减少浇水","这两组错开了对应的时间"):
            self.assertIsNone(dp.comparison(phrase))
        self.assertEqual(dp.link_phrases("首先拌土然后播种最后浇水")[2],["拌土","播种","浇水"])
        self.assertEqual(dp.link_phrases("由于缺少光照因此叶片变黄")[2],["缺少光照","叶片变黄"])


    def test_cause_preserves_the_condition_modality_and_negatives(self):
        examples=[
            ("因此，只要完成复核，就一定可以归档。",["完成复核","一定可以归档"]),
            ("如果没有通行证就不能进站",["没有通行证","不能进站"]),
            ("如果不是工作日，就不要发货。",["不是工作日","不要发货"]),
            ("一旦阀门关闭就不会供水",["阀门关闭","不会供水"]),
            ("因为没有下雨，所以仍需灌溉。",["没有下雨","仍需灌溉"]),
            ("只要电池不断电就不需要重置",["电池不断电","不需要重置"])]
        for line,labels in examples:
            with self.subTest(line=line):
                self.assertEqual(dp.link_phrases(line)[2],labels)
        left="如果温度过高，"
        result=dp.link_phrases(left+"就停止加热。",len(left))
        self.assertEqual(result[2],["温度过高","停止加热"])

    def test_cause_refuses_crossed_or_incomplete_claims(self):
        for text in ("并不是因为降温所以停产", "如果先到就登记所以提前出门",
                     "因为测试结束。所以，另一个团队留下。", "因为路滑；所以开灯",
                     "如果停水只要接上电源就启动", "如果有空，就一定。", "如果超限就可以跳过复核吗",
                     "如果电量足够就继续工作如果电量不足就停止", "不是因为水位低而是因为水泵坏了"):
            with self.subTest(text=text):
                self.assertIsNone(dp.link_phrases(text))
        for punctuation in (True,False):
            p=transcript(7)
            p["tokens"]=[]
            lines=["记录保养计划","讲解设备维护","如果机器过热，就停机检查。",
                   "所以，只要完成检修，就一定能恢复生产。","记录维护人员","介绍操作环境","完成工作"]
            for c,t in zip(p["captions"],lines):
                c["text"]=t if punctuation else t.replace("，","").replace("。","")
            candidates=[s for s in dp.offline(dp.Timeline(p),0,len(lines)) if s["kind"]=="cause"]
            self.assertEqual([s["labels"] for s in candidates],
                             [["机器过热","停机检查"],["完成检修","一定能恢复生产"]])
            self.assertTrue(all(s["locator"]["first_id"]==s["locator"]["last_id"] for s in candidates))
            self.assertEqual(dp.build(p)["shots"][0]["labels"],["完成检修","一定能恢复生产"])

    def test_label_evidence(self):
        def helper(c,s,d):
            data=fake(c,s,d)
            if d["task"]=="select":
                data["shots"][0]["labels"]=[wrong]
            return data
        for wrong in ("88%","8%","68","水稻预期产量"):
            with patch("director_api.generate",side_effect=helper):
                with self.assertRaises(ValueError):
                    dp.build(transcript(),provider={"model":"mock"})
        with self.assertRaises(ValueError):
            dp.evidence("今年增长3.8%",["38%"],True)
        with self.assertRaises(ValueError):
            dp.evidence("不能浇水",["浇水"],True)

    def test_brief_and_bounded_outline(self):
        seen=[]
        def answer(c,s,d):
            seen.append(d)
            self.assertLessEqual(len(d["overview"]),18)
            if d["task"]=="outline":
                self.assertLessEqual(len(d["chapters"]),8)
            return fake(c,s,d)
        with tempfile.TemporaryDirectory() as tmp,patch("director_api.generate",side_effect=answer):
            config={"model":"local-mock"}
            for invalid in ("",123,"树"*601):
                with self.assertRaises(ValueError):
                    dp.build(transcript(),provider=config,brief=invalid)
            with self.assertRaises(ValueError):
                dp.build(transcript(),brief="强调步骤")
            self.assertEqual(len(seen),0)
            kwargs=dict(provider=config,cache=Path(tmp))
            dp.build(transcript(),brief="强调步骤",**kwargs)
            dp.build(transcript(),brief="强调步骤",**kwargs)
            dp.build(transcript(),brief="强调图表",**kwargs)
            self.assertEqual([x["brief"] for x in seen],["强调步骤"]*2+["强调图表"]*2)
            seen.clear()
            p=transcript(3600)
            answer_board=dp.build(p,provider=config,brief="先讲背景")
            groups=[x for x in seen if x["task"]=="outline"]
            self.assertGreater(len(groups),2)
            self.assertEqual(sum(len(x["chapters"]) for x in groups),len(answer_board["chapters"]))
            self.assertTrue(all(x["brief"]=="先讲背景" for x in seen))
            self.assertTrue(all(x["overview"][-1]["id"]==answer_board["chapters"][-1]["id"] for x in seen))


def diagram_example():
    p=transcript(6)
    p["tokens"]=[]
    text="水泵把25%的水送到水箱再回流"
    p["captions"][1]["text"]=text
    diagram=dict(nodes=[
        dict(id="n1",x=0,y=40,icon="gear",label="水泵"),
        dict(id="n2",x=50,y=50,icon="gate",label="25%"),
        dict(id="n99",x=100,y=45,icon="box",label="水箱")],
        links=[{"id":"l1","from":"n1","to":"n2"},{"id":"l99","from":"n2","to":"n99"}],
        events=[dict(anchor=0,op="show",target="n1"),dict(anchor=0,op="pulse",target="n1"),
                dict(anchor=1,op="flow",target="l1"),dict(anchor=2,op="queue",target="l99"),
                dict(anchor=3,op="release",target="l99"),dict(anchor=4,op="stop",target="l1"),
                dict(anchor=4,op="hide",target="n2")])
    terms=["水泵","25%","送到","水箱","回流"]
    item=dict(first_id=2,last_id=2,kind="diagram",quote=text,anchors=terms,labels=terms.copy(),
              reason="水路流向逐步出现",priority=96,diagram=diagram)
    return p,item


def generated(plan,item):
    def fake_diagram(c,s,d):
        if d["task"]=="outline":
            return fake(c,s,d)
        return {"shots":[item]}
    with patch("director_api.generate",side_effect=fake_diagram):
        return dp.build(plan,provider={"model":"mock"})


class DiagramTest(unittest.TestCase):
    def test_round_trip_and_source_relocation(self):
        p,item=diagram_example()
        board=generated(p,item)
        shot=board["shots"][0]
        self.assertEqual(shot["diagram"],item["diagram"])
        self.assertEqual(len(shot["actions"]),5)
        self.assertEqual(dp.build(p,storyboard=board)["shots"],[shot])
        p["ranges"]=[[0,350]]
        p["output_duration"]+=2
        for cue in p["captions"]:
            cue["start"]+=2
            cue["end"]+=2
        shifted=dp.build(p,storyboard=board)["shots"][0]
        self.assertEqual(shifted["diagram"],shot["diagram"])
        for a,b in zip(shot["actions"],shifted["actions"]):
            self.assertAlmostEqual(b["at"],a["at"]+2)
            self.assertAlmostEqual(b["source_at"],a["source_at"])

    def test_empty_or_omitted_node_labels(self):
        p,item=diagram_example()
        item["anchors"]=item["labels"]=["水泵"]
        item["diagram"]["events"]=item["diagram"]["events"][:1]
        item["diagram"]["nodes"][0].pop("label")
        item["diagram"]["nodes"][1]["label"]=""
        self.assertEqual(generated(p,item)["shots"][0]["diagram"],item["diagram"])

    def test_reject_invalid_scene_in_both_entry_points(self):
        p,item=diagram_example()
        base=generated(p,item)
        def bad_shot(transform):
            proposed=copy.deepcopy(item)
            board=copy.deepcopy(base)
            for shot in [proposed,board["shots"][0]]:
                transform(shot)
            with self.assertRaises(ValueError):
                generated(p,proposed)
            with self.assertRaises(ValueError):
                dp.build(p,storyboard=board)
        for collection,row,bad in [
            ("nodes",1,dict(id="n1")),("nodes",1,dict(id="n0")),("nodes",1,dict(id="n001")),
            ("nodes",1,dict(icon="image")),("nodes",1,dict(label="5%")),
            ("nodes",1,dict(label="24%")),("nodes",1,dict(label="水泵把25%的水送到水箱")),
            ("nodes",1,dict(label=None)),("nodes",0,dict(x=True)),("nodes",0,dict(x=-1)),
            ("nodes",0,dict(y=101)),("nodes",0,dict(y=2.5)),("nodes",0,dict(url="external")),
            ("links",1,dict(id="l1")),("links",0,dict(to="n1")),("links",0,dict(to="n95")),
            ("links",0,dict(id="l100")),("links",1,dict(path="file:///x")),
            ("events",2,dict(anchor=5)),("events",3,dict(anchor=0)),("events",0,dict(anchor=-1)),
            ("events",1,dict(anchor=False)),("events",1,dict(target="l1")),
            ("events",2,dict(target="n2")),("events",0,dict(target="n5")),
            ("events",5,dict(op="code")),("events",0,dict(script="ignored")),
        ]:
            with self.subTest(collection=collection,row=row,change=bad):
                bad_shot(lambda x:x["diagram"][collection][row].update(bad))
        for mutation in [
            lambda x:x["diagram"].update(nodes=[]),lambda x:x["diagram"].update(events=[]),
            lambda x:x["diagram"].update(links=[]),lambda x:x["diagram"].update(extra="unused"),
            lambda x:x["diagram"].update(events=x["diagram"]["events"]*5),
            lambda x:x["diagram"].update(nodes=x["diagram"]["nodes"]*4),
            lambda x:x["diagram"].update(links=x["diagram"]["links"]*8),
            lambda x:x.update(reason="https://example.invalid"),
            lambda x:x.update(reason="载入 ../private"),
            lambda x:x.update(reason="/opt/clip"),
            lambda x:x.update(reason="assets/subfolder"),
            lambda x:x.update(reason="file%2Fclip"),
            lambda x:x.update(reason="<script>bad()</script>"),
            lambda x:x.update(callback="alert(0)"),
            lambda x:x["labels"].__setitem__(1,"5%"),
            lambda x:x["labels"].reverse(),
            lambda x:x.pop("diagram"),lambda x:x.pop("labels"),
        ]:
            with self.subTest(case=mutation):
                bad_shot(mutation)


if __name__=="__main__":
    unittest.main()
