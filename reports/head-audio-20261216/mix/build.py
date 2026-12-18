"""Build the offline comparison exclusively from the local headphone extracts."""

from pathlib import Path
import base64
import json
import csv

here = Path(__file__).resolve().parent
src = here / "sources"
root = here.parents[2]
web = root / "projects/webui"


def read(key):
    return json.loads((src / (key + ".json")).read_text(encoding="utf-8"))


with (here.parent / "head-audio.csv").open(encoding="utf-8-sig") as stream:
    ids = {
        row["物品ID"]: row for row in csv.DictReader(stream) if row["distanceModifier"]
    }
car, wtt, old = map(read, ("carls", "wtt", "spt416"))
sel = {**wtt, **car}
assert len(sel) == 28 and sel.keys() == ids.keys()
assert len(car.keys() & wtt.keys()) == 2 and all(
    car[k] == wtt[k] for k in car.keys() & wtt.keys()
)
sources = {
    "原始库": "https://github.com/carlsmei/tarkovdata/blob/7a22d34f240b1bec15050d0e5a79986870a48b3b/items.json",
    "WTT 1": "https://github.com/WelcomeToThursday/WTT-Backport/blob/117d03475364f61fc5cb52872a7ad6eb505bd767/WTT-ContentBackport/Resources/db/CustomItems/Headphones_config_2.json",
    "WTT 2": "https://github.com/WelcomeToThursday/WTT-Backport/blob/117d03475364f61fc5cb52872a7ad6eb505bd767/WTT-ContentBackport/Resources/db/CustomItems/update4/Headphones_config.json",
    "WTT 3": "https://github.com/WelcomeToThursday/WTT-Backport/blob/117d03475364f61fc5cb52872a7ad6eb505bd767/WTT-ContentBackport/Resources/db/CustomItems/update9-20-26/headphones_config.json",
}
wttsrc = {
    "69413241b1ce1e5fbb09ed0a": "WTT 1",
    "693bb59250fafa102607aeb7": "WTT 1",
    "69c139c022093da1c50a8808": "WTT 2",
    "69c1632ca078dbb51e0e31b5": "WTT 2",
    "69d3c156cdeff2f448010e2e": "WTT 2",
    "69c264c00f660b3f0d058fcf": "WTT 2",
    "69c26593ea474c30ad069f8f": "WTT 2",
    "69c163b17c7040819b086502": "WTT 2",
    "69c14efe66c213ea750e1960": "WTT 2",
    "69c14fa8b33aad3beb036878": "WTT 2",
    "6a56665a3b664c6b2c0d784a": "WTT 3",
    "6a5615d8a166c11ce900e1a6": "WTT 3",
    "6a566628d1d0c640e6034ebb": "WTT 3",
}
groups = {
    "听距与背景声": [
        (
            "RolloffMultiplier",
            "听距系数",
            "对应 distanceModifier。影响部分声音的距离衰减，实际可辨距离还受背景与移动方式影响。",
        ),
        (
            "ObservedPlayerCompressorSendLevel",
            "其他玩家",
            "其他玩家声音送入压缩路径的电平。所有耳机均为 0，不能据此认定直接增益不同。",
        ),
        (
            "ClientPlayerCompressorSendLevel",
            "自身动作",
            "自己发出的动作声进入压缩路径的电平。较低时，自己的脚步可能较少遮住外部细节。",
        ),
        ("NpcCompressorSendLevel", "NPC", "非玩家角色声音的压缩发送量。此批全部为 0。"),
        (
            "AmbientCompressorSendLevel",
            "环境底声",
            "整体环境声送入压缩路径的电平，区别于 AmbientVolume。",
        ),
        (
            "EnvCommonCompressorSendLevel",
            "通用环境",
            "通用场景声音的压缩发送量。具体事件归属取决于客户端。",
        ),
        (
            "EnvNatureCompressorSendLevel",
            "自然环境",
            "自然类声音的压缩发送量，不能直接代替降水音量。",
        ),
        (
            "EnvTechnicalCompressorSendLevel",
            "机械环境",
            "技术与机械类环境声的压缩发送量，数值越负通常送入越少。",
        ),
        (
            "PrecipitationVolume",
            "降水音量",
            "降水相关的独立参数。旧版代码未确认该字段的实际处理路径。",
        ),
    ],
    "滤波与主混音": [
        ("HighpassFreq", "高通频率", "高通截止位置越高，通常会削去更多低频。"),
        ("HighpassResonance", "高通共振", "影响高通截止点附近的峰值和音色。"),
        ("LowpassFreq", "低通频率", "低通抑制高频，28 件的设定均为 22000。"),
        ("HeadphonesMixerVolume", "耳机混音", "耳机混音组电平，影响整体响度。"),
        ("AmbientVolume", "环境音量", "环境声通道参数，所有耳机均为 −50。"),
        (
            "DryVolume",
            "原声混入",
            "未经相关处理的声音混入量。数值较大通常意味着保留更多原声。",
        ),
        (
            "EffectsReturnsCompressorSendLevel",
            "效果返回发送",
            "效果返回声送入压缩路径的量，不等同于全部混响强度。",
        ),
        (
            "EffectsReturnsGroupVolume",
            "效果返回音量",
            "效果返回组的电平。需结合发送量分析。",
        ),
        (
            "Distortion",
            "失真参数",
            "影响非线性音色。没有证据将其直接换算成总谐波失真百分比。",
        ),
    ],
    "三段均衡器": [
        (f"EQBand{i}" + key, f"第{i}段" + title, note)
        for i in range(1, 4)
        for key, title, note in [
            ("Frequency", "中心频率", "均衡作用集中的频率位置。三个频段可相互重叠。"),
            (
                "Gain",
                "增益",
                "按一般参数均衡器解释，1 为中性，超过 1 偏提升，小于 1 偏衰减。不能直接按分贝读数。",
            ),
            ("Q", "Q 值", "影响频段形状。具体带宽和频响需要实际滤波器定义。"),
        ]
    ],
    "动态压缩": [
        ("CompressorThreshold", "主阈值", "常规下压式压缩中，越负越容易触发。"),
        ("CompressorAttack", "主起效", "超过门槛后压缩开始起作用的时间参数。"),
        ("CompressorRelease", "主释放", "电平回落后恢复增益的时间参数。"),
        ("CompressorGain", "主增益", "压缩处理后的增益补偿，可能同时影响背景和细节。"),
        ("GunsCompressorSendLevel", "脉冲声发送", "独立声源的压缩发送量。"),
        (
            "GunsCompressorThreshold",
            "独立阈值",
            "独立压缩器门槛。旧版实现读取了主参数，现版本待证。",
        ),
        (
            "GunsCompressorAttack",
            "独立起效",
            "独立压缩器起效参数。现版本调用路径待证。",
        ),
        (
            "GunsCompressorRelease",
            "独立释放",
            "独立压缩器释放参数。现版本调用路径待证。",
        ),
        ("GunsCompressorGain", "独立增益", "独立压缩器增益。不能直接推算听感响度。"),
    ],
}
fields = [x[0] for group in groups.values() for x in group]
assert len(set(fields)) == len(fields) == 36
assert all(
    set(v) == set(fields) and all(type(x) in (int, float) for x in v.values())
    for v in sel.values()
)
keymap = {
    "distanceModifier": "RolloffMultiplier",
    **{
        k[0].lower() + k[1:]: k
        for k in fields
        if k[0].lower() + k[1:] in next(iter(ids.values()))
    },
}
assert len(keymap) == 8
assert all(
    float(ids[k][f]) == v[prop] for k, v in sel.items() for f, prop in keymap.items()
)
assert all(any(v == car[i] for i in car) for k, v in wtt.items() if k not in car)
records = []
profiles = {}
with (here / "headset-mix.csv").open("w", encoding="utf-8-sig", newline="") as file:
    writer = csv.writer(file)
    writer.writerow(
        [
            "物品ID",
            "中文名称",
            "英文名称",
            "位置",
            "同参组",
            "来源",
            "原始库链接",
            "移植配置链接",
            *fields,
        ]
    )
    for k, r in ids.items():
        v = sel[k]
        sig = tuple(v[f] for f in fields)
        tag = profiles.setdefault(sig, f"M{len(profiles) + 1:02}")
        source = (
            "双源" if k in wtt and k in car else ("原始库" if k in car else wttsrc[k])
        )
        cn, en = r["中文名称"], r["英文名称"]
        writer.writerow(
            [
                k,
                cn,
                en,
                r["位置"],
                tag,
                source,
                sources["原始库"] if k in car else "",
                sources.get(wttsrc.get(k), ""),
                *sig,
            ]
        )
        icon = base64.b64encode(
            (web / "var/item-icons" / (k + ".webp")).read_bytes()
        ).decode()
        records.append(
            dict(
                id=k,
                cn=cn,
                en=en,
                position=r["位置"],
                tag=tag,
                source=source,
                values=v,
                icon=icon,
            )
        )
assert len(profiles) == 15
with (here / "spt-version-diff.csv").open(
    "w", encoding="utf-8-sig", newline=""
) as file:
    writer = csv.writer(file)
    writer.writerow(["物品ID", "中文名称", "字段", "SPT 4.1.6 旧库", "本次汇总"])
    for k, v in old.items():
        for f in fields:
            if v.get(f) != sel[k][f]:
                writer.writerow([k, ids[k]["中文名称"], f, v.get(f, ""), sel[k][f]])
base = (here.parent / "头部装备听力报告.html").read_text(encoding="utf-8")
header = base.split('<div class="actions">')[0].replace(
    "头部装备听力报告", "耳机混音参数对照"
)
template = (here / "mix.in.html").read_text(encoding="utf-8")
data = json.dumps(
    [records, groups, sources], separators=(",", ":"), ensure_ascii=False
).replace("<", r"\u003c")
report = header.replace(
    "</style>", template.split("<!--BODY-->")[0] + "</style>"
) + template.split("<!--BODY-->")[1].replace("/*data*/", data)
(here / "耳机混音参数对照.html").write_text(report, encoding="utf-8")
print(
    len(records),
    "items,",
    len(fields),
    "parameters,",
    len(profiles),
    "profiles, 224 matching values",
)
